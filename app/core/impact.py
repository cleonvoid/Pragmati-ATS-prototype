"""The impact panel's figures (row 07, SPEC-07), read from stored `events`. Client-neutral and read-only.

Every function runs in the caller's transaction, which the inbound adapter opened with the viewer's tenant, pod and
role (`tenant_tx`). So RLS decides what is counted: `events` is tenant-scoped, `hires` is pod-scoped, and a
candidate's contacts follow the tier rule. Nothing here filters by tenant itself, and nothing here writes.

Event names that differ per tenant (the hand-off's "sent" event) come in as arguments from `app/config/tenants.py`,
so this module never names a client.

"Nothing to show" is `None`, never 0: the page says "no events yet" (FR-07-06).
"""

# Percentiles use percentile_disc: the nearest-rank value, the same rule as the proof scripts' summaries
# (scripts/proof_03.sh: xs[ceil(0.95 n) - 1]). It always returns a value that was really measured.


def header(conn) -> dict:
    """How many events the viewer's tenant has, and the oldest one's time (None when there are none)."""
    n, oldest = conn.execute("select count(*), min(ts) from events").fetchone()
    return {"events_n": n, "oldest": oldest}


def import_figures(conn) -> dict | None:
    """Totals over every `import_completed`: jobs, rows, merged, needs_review. None if no import has completed.
    The merge rate is merged / rows; the page formats it."""
    jobs, rows, merged, needs_review = conn.execute(
        """
        select count(*),
               coalesce(sum((properties->>'rows')::int), 0),
               coalesce(sum((properties->>'merged')::int), 0),
               coalesce(sum((properties->>'needs_review')::int), 0)
          from events
         where event_name = 'import_completed'
        """
    ).fetchone()
    if jobs == 0:
        return None
    return {"jobs": jobs, "rows": rows, "merged": merged, "needs_review": needs_review}


def handoff_figures(conn, sent_event: str) -> dict | None:
    """Held hand-offs, with no time figure (SPEC-07 FR-03: a hold lasts as long as the client's lock, so its length
    says nothing about the product). None if no hand-off was ever held.

      held             distinct hires with a `handoff_held`
      released         distinct hires with a `handoff_released`
      still_held       hires whose status is `held` now (hires are pod-private: the viewer's pod)
      duplicate_sends  hires with more than one `sent_event` (must be 0)
      tries            [(attempts, hires)] from the `sent_event` of each hire that was held, lowest attempts first
                       (expect [(1, n)]: a hold never counts as a try)
    """
    held, released = conn.execute(
        """
        select count(distinct properties->>'hire_id') filter (where event_name = 'handoff_held'),
               count(distinct properties->>'hire_id') filter (where event_name = 'handoff_released')
          from events
        """
    ).fetchone()
    if held == 0:
        return None
    (still_held,) = conn.execute("select count(*) from hires where status = 'held'").fetchone()
    (duplicate_sends,) = conn.execute(
        """
        select count(*)
          from (select properties->>'hire_id'
                  from events
                 where event_name = %s
                 group by 1
                having count(*) > 1) as sent_twice
        """,
        (sent_event,),
    ).fetchone()
    tries = conn.execute(
        """
        select (sent.properties->>'attempts')::int as attempts, count(*)
          from events sent
         where sent.event_name = %s
           and exists (select 1 from events held
                        where held.event_name = 'handoff_held'
                          and held.properties->>'hire_id' = sent.properties->>'hire_id')
         group by 1
         order by 1
        """,
        (sent_event,),
    ).fetchall()
    return {"held": held, "released": released, "still_held": still_held,
            "duplicate_sends": duplicate_sends, "tries": [(a, n) for a, n in tries]}


def latency_stats(conn, event_name: str) -> dict | None:
    """n, nearest-rank p95 and median, and max of `latency_ms` over this event's rows that carry one, each rounded to a
    whole ms in SQL. None if there are none. Which of them the page shows depends on n (the web layer's rule)."""
    n, p95, median, max_ms = conn.execute(
        """
        select count(*),
               round(percentile_disc(0.95) within group (order by (properties->>'latency_ms')::numeric))::int,
               round(percentile_disc(0.5) within group (order by (properties->>'latency_ms')::numeric))::int,
               round(max((properties->>'latency_ms')::numeric))::int
          from events
         where event_name = %s
           and properties ? 'latency_ms'
        """,
        (event_name,),
    ).fetchone()
    if n == 0:
        return None
    return {"n": n, "p95_ms": p95, "median_ms": median, "max_ms": max_ms}


# The values the PII scan looks for: every email and phone the viewer can read, as entered and normalized, a VN phone
# also in its local 0… form, and every national ID. Shorter than 6 characters can't be one of these and would only
# make false hits. Each value is counted once.
# The events' text is read once (`materialized`), not once per value: 65-73 ms instead of about 330 ms at 20,060
# events (SPEC-07, Measured).
PII_SQL = """
with contact(v) as (
        select x.v
          from candidates c,
               lateral (values (c.email), (c.phone), (c.email_norm), (c.phone_norm),
                               (case when c.phone_norm like '+84%' then '0' || substr(c.phone_norm, 4) end)) as x(v)
    union all
        select x.v
          from candidate_sources s,
               lateral (values (s.email), (s.phone), (s.email_norm), (s.phone_norm),
                               (case when s.phone_norm like '+84%' then '0' || substr(s.phone_norm, 4) end)) as x(v)
    union all
        select national_id from hires
),
ev as materialized (
    select properties::text as t from events
),
value as (
    select distinct v from contact where v is not null and length(v) >= 6
)
select count(*) as scanned,
       count(*) filter (where exists (select 1 from ev where strpos(ev.t, value.v) > 0)) as found
  from value
"""


def pii_in_events(conn) -> tuple[int, int] | None:
    """(values scanned, values found in the text of `events.properties`). Counts only: the matched values never leave
    this query. None if the tenant has no events. Found must be 0 (SPEC-07 FR-05)."""
    (any_event,) = conn.execute("select exists (select 1 from events)").fetchone()
    if not any_event:
        return None
    scanned, found = conn.execute(PII_SQL).fetchone()
    return int(scanned), int(found)


def pitch_figures(conn) -> dict | None:
    """Double-pitch warnings acknowledged and placement-lock blocks since the latest demo_reset (row 18, SPEC-18 FR-18-10).
    None when neither event has occurred in that window ("no events yet")."""
    acknowledged, blocked = conn.execute(
        """
        select count(*) filter (where event_name = 'submittal_collision_acknowledged'),
               count(*) filter (where event_name = 'submittal_collision_blocked')
          from events
         where id > coalesce((select max(id) from events where event_name = 'demo_reset'), 0)
        """
    ).fetchone()
    if acknowledged == 0 and blocked == 0:
        return None
    return {"acknowledged": int(acknowledged), "blocked": int(blocked)}
