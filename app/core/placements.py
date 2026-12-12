"""The placement lock (SPEC-03 FR-03-06, 07, 14; CLAUDE.md "The placement lock follows availability"). Client-neutral.

When a tenant's hires place the candidate (the web layer passes `locks_candidate=True`; this module never reads config),
confirming a hire also, in the same transaction:
  - withdraws every OTHER pod's active submittal for the candidate (one `submittal_withdrawn` event each),
  - turns this pod's active submittal into the `placed` one (or adds one), keeping the hire's id and the candidate's
    availability from before, so a Cancel can put it back,
  - sets the candidate's availability to `placed`.
While a candidate is `placed`, no pod can submit (Log contact) or place them. A roll-off (availability.run_release) or a
Cancel of the placement lifts it.

Lock order, everywhere (CLAUDE.md Rules): outbox row → candidate row → hire row → submittals. The candidate and hire
locks are taken only by `app.core.locks.lock_for_update` (candidate first, always); every function here runs after the
caller has called it, so the submittals come last. Inserting a NEW outbox row (Confirm queuing a hand-off) locks no
existing row.

"This pod" is the connection's own `app.pod_id`, set by the inbound adapter, so a caller can't act for another pod.
"""

from dataclasses import dataclass

from app.core.events import emit
from app.core.locks import note_locks

PLACED = "placed"
MY_POD = "nullif(current_setting('app.pod_id', true), '')"
WITHDRAWN_LIST_LIMIT = 200  # /pool/withdrawn shows at most this many rows, newest first (SPEC-06 AC-06-11)
ACK_REASON_MIN, ACK_REASON_MAX = 20, 500  # SPEC-18 FR-18-04


class NeedsAcknowledgement(Exception):
    """Row 18 (SPEC-18 FR-18-01..04): another pod holds an active submittal and this pod has not acknowledged it."""

    def __init__(self, problem: str, age_days: int):
        super().__init__(problem)
        self.problem = problem
        self.age_days = age_days


def age_phrase(age_days: int) -> str:
    """Whole days since the newest other-pod active submittal's created_at (SPEC-18 FR-18-07, Q4)."""
    if age_days <= 0:
        return "today"
    if age_days == 1:
        return "1 day ago"
    return f"{age_days} days ago"


def collision_info(conn, candidate_id: str) -> tuple[int, int | None, bool]:
    """Cross-pod active submittal status for the caller's pod: (other_pods, age_days, needs_acknowledgement).

    Returns (0, None, False) for pod-less personas, when no other pod holds an active submittal, or before migration 036.
    When this pod already holds its own active submittal (AC-18-13) or already acknowledged a submittal at least as new
    as the newest other-pod active submittal (Q2), `needs_acknowledgement` is False while other_pods and age_days stay set
    so pages can show the warning as information only."""
    (pod_id,) = conn.execute(f"select {MY_POD}").fetchone()
    if not pod_id:
        return 0, None, False
    if conn.execute("select to_regclass('submittal_acknowledgements')").fetchone()[0] is None:  # CEILING-SHORTCUT-18
        return 0, None, False
    other_pods, newest_other, age_days, has_own = conn.execute(
        f"""
        select count(distinct pod_id),
               max(created_at),
               greatest(0, floor(extract(epoch from now() - max(created_at)) / 86400)::int),
               exists (
                   select 1 from submittals
                    where candidate_id = %(c)s and status = 'active' and pod_id = {MY_POD}
               )
          from submittals
         where candidate_id = %(c)s and status = 'active' and pod_id <> {MY_POD}
        """,
        {"c": candidate_id},
    ).fetchone()
    if not other_pods:
        return 0, None, False
    if has_own:
        return int(other_pods), int(age_days), False
    (covered,) = conn.execute(
        "select exists (select 1 from submittal_acknowledgements where candidate_id = %s and created_at >= %s)",
        (candidate_id, newest_other),
    ).fetchone()
    return int(other_pods), int(age_days), not covered


def soft_lock(conn, candidate_id: str, action: str, *, acknowledge: str | None = None,
              reason: str | None = None, ui_trigger: str = "") -> None:
    """Row 18 (SPEC-18 FR-18-01..05): server-side cross-pod double-pitch check, called under the candidate lock after
    the placed check. Returns at once if no acknowledgement is needed; otherwise validates acknowledge=='yes' and trimmed
    reason 20..500, raising NeedsAcknowledgement on failure (caller rolls back), or inserts one pod-private
    submittal_acknowledgements row and emits submittal_collision_acknowledged (never the reason)."""
    other_pods, age_days, needs_ack = collision_info(conn, candidate_id)
    if not needs_ack:
        return
    trimmed = (reason or "").strip()
    if acknowledge != "yes":
        if len(trimmed) < ACK_REASON_MIN:
            raise NeedsAcknowledgement("Tick the box to confirm and give a reason of at least 20 characters.", age_days)
        raise NeedsAcknowledgement("Tick the box to confirm.", age_days)
    if len(trimmed) < ACK_REASON_MIN:
        raise NeedsAcknowledgement("Give a reason of at least 20 characters.", age_days)
    if len(trimmed) > ACK_REASON_MAX:
        raise NeedsAcknowledgement("Give a reason of at most 500 characters.", age_days)
    (pod_id,) = conn.execute(f"select {MY_POD}").fetchone()
    conn.execute(
        f"""
        insert into submittal_acknowledgements (tenant_id, pod_id, candidate_id, action, reason, other_pods, created_at)
        values (nullif(current_setting('app.tenant_id', true), ''), {MY_POD}, %s, %s, %s, %s, clock_timestamp())
        """,
        (candidate_id, action, trimmed, other_pods),
    )
    trigger = ui_trigger or ("log_contact_button" if action == "log_contact" else "shortlist_add_item")
    emit(
        conn,
        "submittal_collision_acknowledged",
        trigger,
        {"candidate_id": candidate_id, "pod_id": pod_id, "action": action, "other_pods": other_pods},
    )


def is_placed(availability: str | None) -> bool:
    return availability == PLACED


def block(conn, candidate_id: str, ui_trigger: str) -> None:
    """A submit or placement was refused because the candidate is taken. The event names the pod that tried (stored
    only; the console shows other pods as "another-pod")."""
    (pod_id,) = conn.execute(f"select {MY_POD}").fetchone()
    emit(conn, "submittal_collision_blocked", ui_trigger, {"candidate_id": candidate_id, "pod_id": pod_id})


def place(conn, candidate_id: str, hire_id: str, availability_before: str | None, available_from_before,
          ui_trigger: str) -> None:
    """Steps (3) to (5) of FR-03-06. The caller holds the candidate's row lock (lock_for_update) and has checked it
    isn't placed."""
    note_locks(conn, ("submittals", candidate_id))
    withdrawn = conn.execute(
        f"""
        update submittals set status = 'withdrawn', updated_at = now()
         where candidate_id = %s and status = 'active' and pod_id <> {MY_POD}
        returning id::text, pod_id
        """,
        (candidate_id,),
    ).fetchall()
    for submittal_id, pod_id in withdrawn:
        emit(conn, "submittal_withdrawn", ui_trigger,
             {"submittal_id": submittal_id, "candidate_id": candidate_id, "pod_id": pod_id})

    values = (hire_id, availability_before, available_from_before)
    mine = conn.execute(
        f"""
        update submittals set status = 'placed', hire_id = %s, availability_before = %s, available_from_before = %s,
               updated_at = now()
         where candidate_id = %s and status = 'active' and pod_id = {MY_POD}
        returning id
        """,
        (*values, candidate_id),
    ).fetchone()
    if mine is None:  # this pod never submitted the candidate: the placement still gets its submittal
        conn.execute(
            f"""
            insert into submittals (tenant_id, candidate_id, pod_id, status, hire_id, availability_before, available_from_before)
            values (nullif(current_setting('app.tenant_id', true), ''), %s, {MY_POD}, 'placed', %s, %s, %s)
            """,
            (candidate_id, *values),
        )

    conn.execute(
        "update candidates set availability = 'placed', available_from = null, updated_at = now() where id = %s",
        (candidate_id,),
    )


def release(conn, hire_id: str) -> None:
    """Cancel lifts the lock (FR-03-14): the hire's `placed` submittal is withdrawn and the candidate's availability and
    date go back to what the submittal kept. A hire without a placed submittal (any hire of a tenant whose hires never place) changes nothing.
    Other pods' withdrawn submittals stay withdrawn. The caller holds the candidate's row lock."""
    note_locks(conn, ("submittals", hire_id))
    row = conn.execute(
        """
        update submittals set status = 'withdrawn', updated_at = now()
         where hire_id = %s and status = 'placed'
        returning candidate_id, availability_before, available_from_before
        """,
        (hire_id,),
    ).fetchone()
    if row is None:
        return
    candidate_id, availability, available_from = row
    conn.execute(
        "update candidates set availability = %s, available_from = %s, updated_at = now() where id = %s",
        (availability, available_from, candidate_id),
    )


# Row 06 (SPEC-06): a pod's withdrawn submittals --------------------------------------------------------------------


@dataclass
class WithdrawnRow:
    candidate_id: str
    full_name: str
    withdrawn_at: str  # Vietnam time, "YYYY-MM-DD HH:MM": for display only, never sorted or compared


# One pass over `events`: the latest `submittal_withdrawn` event of every submittal, then a join to this pod's own
# withdrawn submittals. (The first version asked for each submittal's latest event in a lateral subquery, which scanned
# `events` once per withdrawn submittal: 285 ms at 201 submittals and 50,205 events. This one takes 1.65 ms. PLAN-06
# PROOF notes.) The window and the order use the raw timestamptz; the formatted string is a display column. The window
# counts run before `limit`, so the count and `capped` see every row, past the cap too.
WITHDRAWN_SQL = f"""
    with latest as (
        select distinct on (e.properties->>'submittal_id') e.properties->>'submittal_id' as submittal_id, e.ts
          from events e
         where e.event_name = 'submittal_withdrawn'
         order by e.properties->>'submittal_id', e.ts desc, e.id desc)
    select c.id::text, c.full_name,
           to_char(w.ts at time zone 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD HH24:MI'),
           count(*) filter (where w.ts >= now() - make_interval(days => %(since)s)) over (),
           count(*) over ()
      from submittals s
      join candidates c on c.id = s.candidate_id
      join latest w on w.submittal_id = s.id::text
     where s.status = 'withdrawn'
       and s.pod_id = {MY_POD}
     order by w.ts desc, s.id
     limit %(limit)s
"""


def withdrawn_for_my_pod(conn, since_days: int) -> tuple[int, list[WithdrawnRow], bool]:
    """This pod's withdrawn submittals (FR-06-03): (how many were withdrawn in the last `since_days` days, the rows
    newest first, whether more exist than WITHDRAWN_LIST_LIMIT). The caller passes the days from tenant config.

    What counts: a submittal of THIS pod (`submittals.pod_id`, from the session's `app.pod_id`) whose current status
    is `withdrawn` and that has a `submittal_withdrawn` event; its time is its latest such event's. Only `place()`
    emits that event, for other pods' submittals, so an own Cancel never counts. The pod is never read from the event.
    The tenant comes from RLS on all three tables, so an empty tenant or pod setting gives (0, [], False).
    """
    rows = conn.execute(WITHDRAWN_SQL, {"since": int(since_days), "limit": WITHDRAWN_LIST_LIMIT}).fetchall()
    if not rows:
        return 0, [], False
    recent_count, total = rows[0][3], rows[0][4]
    return recent_count, [WithdrawnRow(cid, name, at) for cid, name, at, _, _ in rows], total > len(rows)
