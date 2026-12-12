"""C-07-001: acceptance tests for row 07, the impact panel at GET /impact (SPEC-07).

AC-07-01 to 09, 12 and 13. AC-07-10 (proof scripts), 11 (browser), 14 (proof_07's two states) and 15
(demo_activity.sh) are checked at PROOF.

The page's markup contract (the template must follow it; the tests and proof_07.sh read only these markers):
- the header: an element with `data-impact-header`, holding `data-value="header.events_n"` and `data-value="header.oldest"`;
- one `<section data-tile="<name>">` per tile the tenant's config lists; a tile with no events at all has `data-empty`
  on its section and says "no events yet";
- each figure is an element with `data-value="<tile>.<figure>"` and its exact value in `data-raw="..."` (the text shown
  may be formatted). A figure with nothing to show has `data-empty` instead of `data-raw` and says "no events yet";
- `header.oldest` raw is UTC, `YYYY-MM-DDTHH:MM:SSZ`; percentages have one decimal; latencies are whole ms;
  `handoff.tries` raw is "<attempts>x<hires>" pairs, comma-separated, lowest attempts first (e.g. "1x3").

Figures are checked against SQL run here as admin, filtered by tenant (the page computes them under the viewer's RLS).

The core (`app.core.impact`) and the route are imported or called inside each test, so this file is collected before
they exist and each test fails on its own.

Name keywords for `pytest -k`: auth, tiles, empty, header, import, handoff, rolloff, pii, isolation, readonly.
"""

import html
import logging
import re

from conftest import (admin_dsn, confirm, engineer_id, hire, hire_fields, import_fixtures, login, make_due, place,
                      roll_off, run_worker, seeded_hire_id, set_lock, set_persona)

ACCESS_LOGGER = "app.access"
HEADER_TEXT = "On the demo database these come from scripted or demo activity, not real usage."
ROLLOFF_LABEL = "roll-off received → worker makes the engineer searchable (the commit adds a few ms)"
ROLLOFF_STATIC = "ATS reply to the ERP (the 202): p95 19 ms, n = 23 — measured in proof_03."
HANDOFF_STATIC = "After the lock lifts, sent within 5 s — measured in proof_02 (AC-02-21)."
EMPTY = "no events yet"
SILICO_IMPORT_NOTE = "No Silico board import in this data (the fixtures are Carbon Bank board exports)."
TILES = {"carbon_bank": {"import", "handoff", "pii"}, "silico": {"import", "rolloff", "pitch", "pii"}}
TENANT_OF = {"cb_recruiter": "carbon_bank", "cb_hr_exec": "carbon_bank",
             "silico_pod_a": "silico", "silico_pod_b": "silico", "silico_pod_c": "silico"}
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
POD_IDS = re.compile(r"\b(pod-[abc]|cb-ta)\b")
POD_WORDS = re.compile(r"\bpod [abc]\b|Talent Acquisition", re.IGNORECASE)


# Helpers --------------------------------------------------------------------------------------------------------


def main_of(page: str) -> str:
    """The page inside <main>: no header (its persona picker lists every pod) and no event console."""
    match = re.search(r"<main>(.*?)</main>", page, re.DOTALL)
    assert match, "page has no <main>"
    return match.group(1)


def impact(client, persona: str, **params) -> dict:
    """GET /impact as `persona`: {"main", "text", "tiles": {name: empty?}, "values": {key: raw or None}}."""
    login(client, persona)
    r = client.get("/impact", params=params)
    assert r.status_code == 200, f"/impact answered {r.status_code}"
    main = main_of(r.text)
    tiles = {m.group(1): "data-empty" in m.group(0)
             for m in re.finditer(r'<section\b[^>]*\bdata-tile="([^"]+)"[^>]*>', main)}
    values = {}
    for m in re.finditer(r'<\w+\b([^>]*\bdata-value="([^"]+)"[^>]*)>', main):
        attrs, key = m.group(1), m.group(2)
        raw = re.search(r'data-raw="([^"]*)"', attrs)
        values[key] = None if "data-empty" in attrs else html.unescape(raw.group(1)) if raw else "MISSING data-raw"
    inline_gone = re.sub(r"</?(span|strong|code)\b[^>]*>", "", main)  # inline tags add no space, as in a browser
    text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", inline_gone)).split())
    return {"main": main, "text": text, "tiles": tiles, "values": values, "full": r.text}


def one(conn, sql: str, *args):
    return conn.execute(sql, args).fetchone()


def header_sql(conn, tenant: str) -> dict:
    n, oldest = one(conn, "select count(*), to_char(min(ts) at time zone 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') "
                          "from events where tenant_id = %s", tenant)
    return {"header.events_n": str(n), "header.oldest": oldest}


def import_sql(conn, tenant: str) -> dict:
    jobs, rows, merged, review = one(conn, """
        select count(*), sum((properties->>'rows')::int), sum((properties->>'merged')::int),
               sum((properties->>'needs_review')::int)
          from events where tenant_id = %s and event_name = 'import_completed'""", tenant)
    return {"import.jobs": str(jobs), "import.rows": str(rows), "import.merged": str(merged),
            "import.needs_review": str(review), "import.merge_pct": f"{100 * merged / rows:.1f}"}


def handoff_sql(conn, tenant: str, sent_event: str) -> dict:
    held, released = one(conn, """
        select count(distinct properties->>'hire_id') filter (where event_name = 'handoff_held'),
               count(distinct properties->>'hire_id') filter (where event_name = 'handoff_released')
          from events where tenant_id = %s""", tenant)
    (still,) = one(conn, "select count(*) from hires where tenant_id = %s and status = 'held'", tenant)
    (dupes,) = one(conn, """
        select count(*) from (select properties->>'hire_id' from events
                               where tenant_id = %s and event_name = %s group by 1 having count(*) > 1) d""",
                   tenant, sent_event)
    pairs = conn.execute("""
        select (s.properties->>'attempts')::int, count(*) from events s
         where s.tenant_id = %s and s.event_name = %s
           and exists (select 1 from events h where h.tenant_id = s.tenant_id and h.event_name = 'handoff_held'
                         and h.properties->>'hire_id' = s.properties->>'hire_id')
         group by 1 order by 1""", (tenant, sent_event)).fetchall()
    return {"handoff.held": str(held), "handoff.released": str(released), "handoff.still_held": str(still),
            "handoff.duplicate_sends": str(dupes),
            "handoff.tries": ",".join(f"{a}x{n}" for a, n in pairs) or None}


def latency_sql(conn, tenant: str, event_name: str) -> dict:
    """What the page must show for one latency figure (SPEC-07 FR-07-04), by n, as {marker suffix: raw}.
    Nearest rank (percentile_disc), rounded in SQL as the core does."""
    n, p95, median, max_ms = one(conn, """
        select count(*),
               round(percentile_disc(0.95) within group (order by (properties->>'latency_ms')::numeric))::int,
               round(percentile_disc(0.5) within group (order by (properties->>'latency_ms')::numeric))::int,
               round(max((properties->>'latency_ms')::numeric))::int
          from events where tenant_id = %s and event_name = %s and properties ? 'latency_ms'""", tenant, event_name)
    if n == 0:
        return {"_n": None}
    if n >= 20:
        return {"_n": str(n), "_p95": str(p95)}
    if n == 1:
        return {"_n": "1", "_ms": str(max_ms)}
    return {"_n": str(n), "_median": str(median), "_max": str(max_ms)}


def latency_page(page: dict, key: str) -> dict:
    """The markers of one latency figure on the page, as {suffix: raw} (None for data-empty)."""
    return {k[len(key):]: v for k, v in page["values"].items() if k.startswith(key + "_")}


def plant_latencies(conn, tenant: str, event_name: str, values: list[int]) -> None:
    """Test DB only: events with latency_ms and nothing else (no ids, no personal data), past emit()."""
    for v in values:
        conn.execute("insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) "
                     "values (%s, %s, 'test_plant', '{}', jsonb_build_object('latency_ms', %s::int))", (tenant, event_name, v))


def counts(conn) -> tuple:
    return one(conn, "select (select count(*) from events), (select count(*) from outbox), "
                     "(select count(*) from hires), (select count(*) from candidates)")


def held_then_released(client, admin_conn) -> str:
    """Carbon Bank: the seeded payroll_lock_demo hire is confirmed while the lock is on (held), then the lock lifts
    and the worker sends it. Real routes for the recruiter's step; the worker runs in-process. Returns the hire id."""
    set_lock("on")
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "payroll_lock_demo")
    r = confirm(client, hid, **hire_fields(admin_conn, hid))
    assert r.status_code in (200, 303), f"confirm answered {r.status_code}"
    run_worker()
    make_due(include_held=True)
    run_worker()
    assert hire(admin_conn, hid)["status"] == "held"
    set_lock("off")
    make_due(include_held=True)
    run_worker()
    assert hire(admin_conn, hid)["status"] == "sent"
    return hid


def silico_activity(client, admin_conn) -> None:
    """Silico: a roll-off from the Bench ERP simulator (ERP-ENG-137, not task 3's 111) and Pod A's placement of the
    collision engineer ERP-ENG-136, both delivered by the in-process worker."""
    r = roll_off("ERP-ENG-137")
    assert r.status_code in (200, 303)
    run_worker()
    login(client, "silico_pod_a")
    assert place(client, engineer_id(admin_conn, "ERP-ENG-136")).status_code == 303
    run_worker()


# AC-07-01: fail closed ------------------------------------------------------------------------------------------


def test_impact_auth_no_cookie_or_bad_jwt_gets_401(client):
    from conftest import COOKIE

    client.cookies.clear()
    assert client.get("/impact").status_code == 401
    client.cookies.set(COOKIE, "not-a-jwt")
    assert client.get("/impact").status_code == 401


# AC-07-02: tiles from config, per tenant ------------------------------------------------------------------------


def test_impact_tiles_per_tenant_come_from_config(client, seeded_db):
    from app.config.tenants import impact_tiles

    for tenant, expected in TILES.items():
        assert set(impact_tiles(tenant)) == expected
    for persona, tenant in TENANT_OF.items():
        assert set(impact(client, persona)["tiles"]) == TILES[tenant], persona


def test_impact_nav_link_on_every_page(client, seeded_db):
    login(client, "cb_recruiter")
    page = client.get("/pool").text
    assert re.search(r'<a href="/impact"[^>]*data-nav="impact"', page), "base.html has no Impact nav link"


# AC-07-07, 13: empty state and header ---------------------------------------------------------------------------


def test_impact_empty_fresh_carbon_bank_says_no_events_yet(client, fresh_db, admin_conn):
    """A fresh seed writes no Carbon Bank event, so every Carbon Bank tile says "no events yet" and shows no 0."""
    page = impact(client, "cb_recruiter")
    assert header_sql(admin_conn, "carbon_bank")["header.events_n"] == "0", "the fresh seed now writes CB events"
    assert page["tiles"] == {"import": True, "handoff": True, "pii": True}, page["tiles"]
    assert page["text"].count(EMPTY) >= 3
    tile_values = {k: v for k, v in page["values"].items() if not k.startswith("header.")}
    assert all(v is None for v in tile_values.values()), f"a figure shows a value on an empty tile: {tile_values}"
    assert page["values"]["header.events_n"] == "0"
    assert page["values"]["header.oldest"] is None


def test_impact_header_matches_sql_and_says_where_figures_come_from(client, fresh_db, admin_conn):
    import_fixtures_as(client, "cb_recruiter")
    for persona in ("cb_recruiter", "silico_pod_a"):
        page = impact(client, persona)
        expected = header_sql(admin_conn, TENANT_OF[persona])
        assert {k: page["values"][k] for k in expected} == expected, persona
        assert "Figures from this database's events since" in page["text"]
        assert HEADER_TEXT in page["text"]


def import_fixtures_as(client, persona: str) -> None:
    login(client, persona)
    import_fixtures(client)


# AC-07-03: import tile ------------------------------------------------------------------------------------------


def test_impact_import_tile_equals_sql(client, fresh_db, admin_conn):
    import_fixtures_as(client, "cb_recruiter")
    page = impact(client, "cb_recruiter")
    expected = import_sql(admin_conn, "carbon_bank")
    assert expected["import.jobs"] == "3"
    assert page["tiles"]["import"] is False
    assert {k: page["values"].get(k) for k in expected} == expected
    assert "measured from events" in page["text"]
    review = int(expected["import.needs_review"])
    assert f"{review} {'row needs' if review == 1 else 'rows need'} review" in page["text"]  # the import page's word
    tile = re.search(r'<section[^>]*data-tile="import".*?</section>', page["main"], re.DOTALL).group(0)
    assert "held" not in tile.lower(), "'held' is for HR holds and the payroll lock"
    # Silico imported nothing: its import tile is empty, never 0 %, with a note on why (AC-07-15).
    silico = impact(client, "silico_pod_a")
    assert silico["tiles"]["import"] is True
    assert SILICO_IMPORT_NOTE in silico["text"]
    assert 'data-empty-note="import"' in silico["main"]
    assert SILICO_IMPORT_NOTE not in page["text"], "a tile with events shows no empty note"


# AC-07-04: hand-off tile, no hold time --------------------------------------------------------------------------


def test_impact_handoff_tile_after_a_held_hire_is_released(client, fresh_db, sims_server, admin_conn):
    held_then_released(client, admin_conn)
    page = impact(client, "cb_recruiter")
    expected = handoff_sql(admin_conn, "carbon_bank", "handoff_sent")
    assert expected == {"handoff.held": "1", "handoff.released": "1", "handoff.still_held": "0",
                        "handoff.duplicate_sends": "0", "handoff.tries": "1x1"}
    assert {k: page["values"].get(k) for k in expected} == expected
    assert HANDOFF_STATIC in page["text"]
    # No hold time: the tile's figures are exactly these five, and its text has no duration.
    assert {k for k in page["values"] if k.startswith("handoff.")} == set(expected)
    tile = re.search(r'<section[^>]*data-tile="handoff".*?</section>', page["main"], re.DOTALL).group(0)
    words = html.unescape(re.sub(r"<[^>]+>", " ", tile)).replace(HANDOFF_STATIC, "")
    assert not re.search(r"median|\bmax\b|\bms\b|\d+(\.\d+)? ?(s|sec|seconds|min)\b", words), "the hand-off tile shows a time"


def test_impact_handoff_tile_while_still_held(client, fresh_db, sims_server, admin_conn):
    set_lock("on")
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "payroll_lock_demo")
    confirm(client, hid, **hire_fields(admin_conn, hid))
    run_worker()
    page = impact(client, "cb_recruiter")
    set_lock("off")
    assert page["values"]["handoff.held"] == "1"
    assert page["values"]["handoff.still_held"] == "1"
    assert page["values"]["handoff.duplicate_sends"] == "0"
    assert page["values"]["handoff.tries"] is None, "no send yet, so tries has nothing to show"


# AC-07-05: roll-off tile ----------------------------------------------------------------------------------------


def test_impact_rolloff_tile_n1_shows_the_value_not_a_p95(client, bench, admin_conn):
    """One roll-off and one placement: each figure is "n = 1: X ms (too few for a p95)", never a p95."""
    silico_activity(client, admin_conn)
    for persona in ("silico_pod_a", "silico_pod_b"):  # KL-07-01: the same tenant-wide figures for every pod
        page = impact(client, persona)
        for key, event in (("rolloff.searchable", "bench_rolloff_received"), ("rolloff.webhook", "webhook_delivered")):
            expected = latency_sql(admin_conn, "silico", event)
            assert set(expected) == {"_n", "_ms"} and expected["_n"] == "1"
            assert latency_page(page, key) == expected, (persona, key)
            assert f"n = 1: {expected['_ms']} ms (too few for a p95)" in page["text"]
        assert not re.search(r"p95 \d", page["text"].replace(ROLLOFF_STATIC, "")), "a p95 figure shown for n = 1"
        assert ROLLOFF_LABEL in page["text"]
        assert ROLLOFF_STATIC in page["text"]


def test_impact_rolloff_tile_n5_shows_median_and_max(client, fresh_db, admin_conn):
    plant_latencies(admin_conn, "silico", "webhook_delivered", [50, 10, 40, 20, 30])
    page = impact(client, "silico_pod_a")
    assert latency_page(page, "rolloff.webhook") == latency_sql(admin_conn, "silico", "webhook_delivered") \
        == {"_n": "5", "_median": "30", "_max": "50"}
    assert "n = 5: median 30 ms, max 50 ms (too few for a p95)" in page["text"]
    assert latency_page(page, "rolloff.searchable") == {"_n": None}, "no roll-off yet: no events yet"


def test_impact_rolloff_tile_n20_and_more_shows_a_p95(client, fresh_db, admin_conn):
    plant_latencies(admin_conn, "silico", "webhook_delivered", list(range(1, 21)))           # n = 20
    plant_latencies(admin_conn, "silico", "bench_rolloff_received", list(range(10, 260, 10)))  # n = 25
    page = impact(client, "silico_pod_a")
    assert latency_page(page, "rolloff.webhook") == latency_sql(admin_conn, "silico", "webhook_delivered") \
        == {"_n": "20", "_p95": "19"}  # nearest rank: the 19th of 20
    assert latency_page(page, "rolloff.searchable") == latency_sql(admin_conn, "silico", "bench_rolloff_received") \
        == {"_n": "25", "_p95": "240"}  # the 24th of 25
    assert "p95 19 ms, n = 20" in page["text"] and "p95 240 ms, n = 25" in page["text"]
    assert "too few for a p95" not in page["text"]


# AC-07-06, 12: PII tile -----------------------------------------------------------------------------------------


def test_impact_pii_zero_then_a_planted_email_counts_one_and_shows_nowhere(client, fresh_db, admin_conn, caplog):
    import_fixtures_as(client, "cb_recruiter")
    page = impact(client, "cb_recruiter")
    assert page["values"]["pii.found"] == "0"
    assert int(page["values"]["pii.scanned"]) > 0
    assert "logs and the outbox are scanned by the proof scripts" in page["text"]

    (email,) = one(admin_conn, "select email from candidates where tenant_id = 'carbon_bank' "
                               "and confidentiality_tier = 'standard' and email is not null order by email limit 1")
    planted = one(admin_conn, "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) "
                              "values ('carbon_bank', 'pool_search', 'test_plant', '{}', jsonb_build_object('x', %s::text)) "
                              "returning id", email)[0]
    caplog.set_level(logging.DEBUG)
    try:
        page = impact(client, "cb_recruiter")
        assert page["values"]["pii.found"] == "1", "the scan did not catch a planted email"
        assert email not in page["full"] and html.escape(email) not in page["full"]
        r = client.get("/impact", params={"x": email})
        assert r.status_code == 200 and email not in r.text
        logged = "\n".join(rec.getMessage() for rec in caplog.records)
        assert email not in logged, "the planted value reached a log"
        access = [rec.getMessage() for rec in caplog.records if rec.name == ACCESS_LOGGER]
        assert any("route=/impact " in line for line in access)
        assert not any("?" in line or "x=" in line for line in access), access
        assert impact(client, "silico_pod_a")["values"].get("pii.found") in (None, "0"), "a CB event counted for Silico"
    finally:
        admin_conn.execute("delete from events where id = %s", (planted,))  # test DB only, before fresh_db's PII scan


def test_impact_pii_scope_follows_rls_hr_exec_scans_more(client, fresh_db):
    import_fixtures_as(client, "cb_recruiter")
    recruiter = int(impact(client, "cb_recruiter")["values"]["pii.scanned"])
    hr_exec = int(impact(client, "cb_hr_exec")["values"]["pii.scanned"])
    assert hr_exec > recruiter, "the HR exec reads the exec_band_L9 candidate's contacts, so scans more"
    assert "values you can read" in impact(client, "cb_recruiter")["text"]


def test_impact_pii_core_returns_counts_only(app_conn, seeded_db):
    from app.core import impact as core

    set_persona(app_conn, "carbon_bank", "cb-ta", "recruiter")
    result = core.pii_in_events(app_conn)
    assert result is None or (len(result) == 2 and all(type(v) is int for v in result)), result


# AC-07-08: isolation, no ids or pod names -----------------------------------------------------------------------


def test_impact_isolation_and_no_ids_or_pod_names(client, bench, admin_conn):
    import_fixtures_as(client, "cb_recruiter")
    cb_before = impact(client, "cb_recruiter")["values"]
    silico_activity(client, admin_conn)
    cb_after = impact(client, "cb_recruiter")["values"]
    assert cb_after == cb_before, "Silico activity changed Carbon Bank's figures"
    for persona in TENANT_OF:
        page = impact(client, persona)
        assert not UUID.search(page["main"]), f"{persona}: an id on the page"
        assert not POD_IDS.search(page["main"]), f"{persona}: a pod id on the page"
        assert not POD_WORDS.search(page["text"]), f"{persona}: a pod name on the page"
    # A tenant or pod in the query string changes nothing: the context is the session's.
    assert impact(client, "silico_pod_b", tenant="carbon_bank", pod="pod-a")["values"] == impact(client, "silico_pod_b")["values"]


# AC-07-09: read-only --------------------------------------------------------------------------------------------


def test_impact_readonly_get_changes_no_rows(client, fresh_db, admin_conn):
    import_fixtures_as(client, "cb_recruiter")
    before = counts(admin_conn)
    for persona in TENANT_OF:
        impact(client, persona)
    assert counts(admin_conn) == before
    r = client.post("/impact")
    assert r.status_code == 405, "the page has no write route"
