"""C-16-001 (built by C-16-002 and C-16-004): the AI switch, per tenant, enforced in the database (SPEC-16 FR-16-06…09;
AC-16-05, 06, 07, 08).

Two races (AC-16-06, 07). One holds a Carbon Bank call in flight with the fault `timeout` (the fake waits 5 s, SimScorer
gives up at 3 s), so the call fails and its retry is paused, while a Silico run goes on beside it. The other holds it with
the fault `slow` (the ok answer after 1.5 s), so the call succeeds and keeps its result. Both show the wait by the fake's
request count before flipping the switch.
Name keywords for `pytest -k`: switch (`-k db` for the database checks).
"""

import re
import threading
import time
from collections import Counter

import psycopg
import pytest

from conftest import (DEFAULT_CV_LINES, PAUSED_HALT, PAUSED_REFUSAL, PAUSED_TEXT, PERSONAS, SWITCHERS, add_candidates, admin_dsn,
                      ai_enabled, app_dsn, attempt, events_named, login, need, new_requisition, run_page, run_results, run_row,
                      run_with, run_worker, screen, set_fault, set_persona, start_run, switch_ai, worker_dsn)

FINAL_SCORED = {"scored", "insufficient_evidence"}
CB_MARK = "Team marker: carbon pause check"
SI_MARK = "Team marker: silico parallel check"


def admin():
    return psycopg.connect(admin_dsn(), autocommit=True)


def poll_fragment(client, rid: str, run_id: str) -> str:
    return client.get(f"/requisitions/{rid}/screenings/{run_id}", headers={"HX-Request": "true"}).text


# AC-16-05: the data and the database's own refusal --------------------------------------------------------------------


def test_switch_db_seeded_on_with_the_configured_roles(fresh_db):
    tenants = need("app.config.tenants", "C-16-002")
    with admin() as a:
        if a.execute("select to_regclass('tenant_ai_settings')").fetchone()[0] is None:
            pytest.fail("tenant_ai_settings does not exist yet (migration 021, C-16-002)", pytrace=False)
        rows = {t: (on, role) for t, on, role in a.execute("select tenant_id, screening_enabled, switch_role from tenant_ai_settings")}
        forced = a.execute("select relforcerowsecurity from pg_class where relname = 'tenant_ai_settings'").fetchone()[0]
    assert rows == {"carbon_bank": (True, "hr_exec"), "silico": (True, "delivery_lead")}
    assert {t: tenants.ai_switch_role(t) for t in rows} == {t: role for t, (_, role) in rows.items()}, "tenants.py = the seed"
    assert forced is True


@pytest.mark.parametrize("settings, target, moved", [
    (("carbon_bank", "cb-ta", "recruiter"), "carbon_bank", 0),
    (("carbon_bank", "cb-ta", "branch_manager"), "carbon_bank", 0),
    (("carbon_bank", "cb-ta", "hr_exec"), "silico", 0),
    (("silico", "pod-a", "recruiter"), "silico", 0),
    (("silico", "", "delivery_lead"), "carbon_bank", 0),
    (("silico", "pod-a", "hr_exec"), "silico", 0),  # another tenant's switch role is no role here
    (("", "", "hr_exec"), "carbon_bank", 0),  # no tenant: zero rows
    (("carbon_bank", "cb-ta", "hr_exec"), "carbon_bank", 1),
    (("silico", "", "delivery_lead"), "silico", 1),
])
def test_switch_db_app_role_updates_only_as_its_switch_role(fresh_db, settings, target, moved):
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction(force_rollback=True):
            set_persona(conn, *settings)
            n = conn.execute("update tenant_ai_settings set screening_enabled = false, changed_at = clock_timestamp() "
                             "where tenant_id = %s", (target,)).rowcount
    assert n == moved


def test_switch_db_app_role_cannot_change_the_switch_role(fresh_db):
    assert ai_enabled("carbon_bank") is True  # the table exists (else "refused" below would mean nothing)
    with psycopg.connect(app_dsn()) as conn:
        def run():
            set_persona(conn, "carbon_bank", "cb-ta", "hr_exec")
            conn.execute("update tenant_ai_settings set switch_role = 'recruiter' where tenant_id = 'carbon_bank'")
        assert attempt(conn, run) == "refused", "no app grant on switch_role"


def test_switch_db_each_role_reads_only_its_tenant(fresh_db):
    with psycopg.connect(app_dsn()) as conn, conn.transaction(force_rollback=True):
        set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
        assert [r[0] for r in conn.execute("select tenant_id from tenant_ai_settings")] == ["carbon_bank"]
        set_persona(conn, "", "", "hr_exec")
        assert conn.execute("select count(*) from tenant_ai_settings").fetchone()[0] == 0
    with psycopg.connect(worker_dsn()) as conn:
        with conn.transaction(force_rollback=True):
            set_persona(conn, "silico", "", "system")
            assert [r[0] for r in conn.execute("select tenant_id from tenant_ai_settings")] == ["silico"]

    def privileges(role: str) -> set[str]:
        with admin() as a:
            table = {p for (p,) in a.execute("select privilege_type from information_schema.table_privileges "
                                              "where grantee = %s and table_name = 'tenant_ai_settings'", (role,))}
            columns = {f"{p}({c})" for p, c in a.execute(
                "select privilege_type, column_name from information_schema.column_privileges "
                "where grantee = %s and table_name = 'tenant_ai_settings' and privilege_type <> 'SELECT'", (role,))}
        return table | columns

    assert privileges("pragmati_worker") == {"SELECT"}, "the worker may read the switch, never flip it"
    assert privileges("pragmati_app") == {"SELECT", "UPDATE(screening_enabled)", "UPDATE(changed_at)"}


# AC-16-05: HTTP, per persona ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("persona", sorted(PERSONAS))
def test_switch_http_only_the_switch_role_of_its_own_tenant(fresh_db, client, persona):
    r = switch_ai(client, persona, False)
    if persona in SWITCHERS:
        assert r.status_code == 303, r.text[:200]
        own = SWITCHERS[persona]
        other = next(t for t in ("carbon_bank", "silico") if t != own)
        assert (ai_enabled(own), ai_enabled(other)) == (False, True)
    else:
        assert r.status_code == 403
        assert (ai_enabled("carbon_bank"), ai_enabled("silico")) == (True, True)


def test_switch_http_one_event_per_real_change(fresh_db, client):
    for enabled in (False, False, True, True):
        assert switch_ai(client, "cb_hr_exec", enabled).status_code == 303
    with admin() as a:
        events = events_named(a, "ai_screening_switched")
    assert events == [{"enabled": False}, {"enabled": True}], "repeating the same value is a no-op, no event"


def test_switch_requisitions_line(fresh_db, client):
    login(client, "cb_hr_exec")
    page = client.get("/requisitions").text
    assert 'data-ai-screening="on"' in page and 'data-form="ai-switch"' in page
    assert "AI screening: On" in page and "Pause AI screening" in page
    login(client, "cb_recruiter")
    page = client.get("/requisitions").text
    assert 'data-ai-screening="on"' in page and 'data-form="ai-switch"' not in page, "others see the state, no control"
    switch_ai(client, "cb_hr_exec", False)
    page = client.get("/requisitions").text
    assert 'data-ai-screening="paused"' in page and "AI screening: Paused" in page and "Resume" in page


def test_switch_approvers_see_no_line_and_hold_no_grant(fresh_db, client):
    """Decided at C-16-002 (Hoang, Dec 10): approver personas don't see the AI switch at all, and their DB roles have no
    grant on tenant_ai_settings (least privilege)."""
    with admin() as a:
        for role in ("pragmati_approver", "pragmati_branch_approver", "pragmati_risk_approver"):
            held = a.execute("select has_table_privilege(%s, 'tenant_ai_settings', 'SELECT, INSERT, UPDATE, DELETE'), "
                             "has_any_column_privilege(%s, 'tenant_ai_settings', 'SELECT, INSERT, UPDATE')", (role, role)).fetchone()
            assert held == (False, False), role
    for persona in ("cb_branch_manager", "cb_risk_approver"):
        login(client, persona)
        page = client.get("/requisitions")
        assert page.status_code == 200 and "data-ai-screening" not in page.text and "AI screening:" not in page.text, persona


# AC-16-08: off refuses new runs ---------------------------------------------------------------------------------------


def test_switch_off_refuses_preview_and_start(fresh_db, client):
    rid = new_requisition(client, "cb_recruiter")
    with admin() as a:
        add_candidates(a, "carbon_bank", 2)
    assert switch_ai(client, "cb_hr_exec", False).status_code == 303
    login(client, "cb_recruiter")
    for preview in (True, False):
        r = screen(client, rid, preview=preview)
        assert r.status_code == 422 and 'data-refused="ai_paused"' in r.text, (preview, r.status_code)
        assert PAUSED_REFUSAL in r.text and "to resume it." in r.text
    with admin() as a:
        runs = a.execute("select count(*) from screening_runs where requisition_id = %s", (rid,)).fetchone()[0]
        refused = events_named(a, "screening_refused", requisition_id=rid, code="ai_paused")
    assert runs == 0 and len(refused) == 2
    silico = new_requisition(client, "silico_pod_a")
    with admin() as a:
        add_candidates(a, "silico", 1)
    assert screen(client, silico, preview=True).status_code == 200, "the other tenant is not paused"


# FR-16-09: off pauses a running run at the claim ----------------------------------------------------------------------


def test_switch_off_pauses_pending_rows_and_on_does_not_resume(client, sim):
    rid, run_id, ids = run_with(client, 3, persona="cb_recruiter")
    assert switch_ai(client, "cb_hr_exec", False).status_code == 303
    run_worker()
    assert sim.count() == 0, "no mask, no call"
    with admin() as a:
        results = run_results(a, run_id)
        halted = events_named(a, "scoring_run_halted", run_id=run_id)
        masked = a.execute("select count(*) from events where event_name in ('cv_masked', 'cv_mask_withheld') "
                           "and properties->>'candidate_id' = any(%s)", (ids,)).fetchone()[0]
    assert {(r["status"], r["reason_code"]) for r in results.values()} == {("not_screened", "ai_paused")}
    assert run_row(run_id)["halted_reason"] == "ai_paused" and halted == [{"run_id": run_id, "reason": "ai_paused"}]
    assert masked == 0
    login(client, "cb_recruiter")
    page = run_page(client, rid, run_id).text
    assert 'data-halted="ai_paused"' in page and PAUSED_HALT in page and PAUSED_TEXT in page
    assert "hx-trigger" not in poll_fragment(client, rid, run_id)
    assert switch_ai(client, "cb_hr_exec", True).status_code == 303
    run_worker()
    with admin() as a:
        assert {r["status"] for r in run_results(a, run_id).values()} == {"not_screened"}, "switching on doesn't resume"
    assert sim.count() == 0


# AC-16-06, AC-16-07: the race, with a Silico run beside it ------------------------------------------------------------


def test_switch_race_pause_mid_run_keeps_the_other_tenant_going(client, sim):
    from app import worker

    def step(tenant_id: str) -> int:
        with psycopg.connect(worker_dsn()) as conn:
            return worker.process_one(conn, tenant_id, worker.HANDLERS)

    cb_rid = new_requisition(client, "cb_recruiter")
    with admin() as a:
        add_candidates(a, "carbon_bank", 20, lines=DEFAULT_CV_LINES + [CB_MARK])
    cb_run = start_run(client, cb_rid)
    si_rid = new_requisition(client, "silico_pod_a")
    with admin() as a:
        add_candidates(a, "silico", 10, lines=DEFAULT_CV_LINES + [SI_MARK])
    si_run = start_run(client, si_rid)

    for _ in range(3):  # k = 3 results in each tenant before the switch
        assert step("carbon_bank") == 1 and step("silico") == 1
    with admin() as a:
        assert sum(r["status"] in FINAL_SCORED for r in run_results(a, cb_run).values()) == 3

    set_fault("timeout", 1)  # the next call is held: the fake answers after 5 s, SimScorer gives up at 3 s
    before = sim.count()
    held = threading.Thread(target=step, args=("carbon_bank",))
    held.start()
    deadline = time.monotonic() + 2.5
    while sim.count() == before and time.monotonic() < deadline:
        time.sleep(0.05)
    # The wait, shown: the fake has received the 4th Carbon Bank call and the worker is still inside it.
    assert sim.count() == before + 1 and held.is_alive(), "a Carbon Bank call is in flight"
    assert CB_MARK in sim.raw()[-1]

    assert switch_ai(client, "cb_hr_exec", False).status_code == 303
    at_switch = sim.count()
    held.join(timeout=15)
    assert not held.is_alive()
    run_worker(skip_backoff=True)

    after = sim.raw()[at_switch:]
    assert sum(CB_MARK in b for b in after) == 0, "0 requests for Carbon Bank after the in-flight one"
    assert sum(SI_MARK in b for b in after) == 7, "Silico's requests continue after Carbon Bank's pause"
    with admin() as a:
        cb = run_results(a, cb_run)
        si = run_results(a, si_run)
        halted = events_named(a, "scoring_run_halted", run_id=cb_run)
        open_reservations = a.execute("select count(*) from scoring_reservations where status = 'open'").fetchone()[0]
    counts = Counter("scored" if r["status"] in FINAL_SCORED else (r["status"], r["reason_code"]) for r in cb.values())
    assert counts == {"scored": 3, ("not_screened", "ai_paused"): 17}, counts
    assert run_row(cb_run)["halted_reason"] == "ai_paused" and len(halted) == 1 and halted[0]["reason"] == "ai_paused"
    assert open_reservations == 0
    assert all(r["status"] in FINAL_SCORED for r in si.values()) and len(si) == 10
    assert run_row(si_run)["halted_reason"] is None and run_row(si_run)["finished_at"] is not None
    login(client, "cb_recruiter")
    fragment = poll_fragment(client, cb_rid, cb_run)
    assert 'data-halted="ai_paused"' in fragment and "hx-trigger" not in fragment, "the page stops polling"


def test_switch_race_in_flight_call_that_succeeds_keeps_its_result(client, sim):
    """FR-16-09 / D5: a call already running when the switch goes off finishes and keeps its result. The fault `slow`
    holds it in flight (the ok answer after 1.5 s, inside SimScorer's 3 s); the wait is shown by the fake's request count
    and by the row still `running` in the database while the switch commits."""
    from app import worker

    def step(tenant_id: str) -> int:
        with psycopg.connect(worker_dsn()) as conn:
            return worker.process_one(conn, tenant_id, worker.HANDLERS)

    rid, run_id, ids = run_with(client, 5, persona="cb_recruiter")
    assert step("carbon_bank") == 1  # k = 1 scored before the switch
    set_fault("slow", 1)
    before = sim.count()
    held = threading.Thread(target=step, args=("carbon_bank",))
    held.start()
    deadline = time.monotonic() + 1.0  # the fake records the body before it waits, so this is fast
    while sim.count() == before and time.monotonic() < deadline:
        time.sleep(0.05)
    with admin() as a:
        running = [c for (c,) in a.execute("select candidate_id::text from screening_results "
                                           "where run_id = %s and status = 'running'", (run_id,))]
    assert sim.count() == before + 1 and held.is_alive() and len(running) == 1, "one call in flight, its row running"
    in_flight = running[0]

    assert switch_ai(client, "cb_hr_exec", False).status_code == 303
    at_switch = sim.count()
    held.join(timeout=10)
    assert not held.is_alive()
    with admin() as a:
        kept = run_results(a, run_id)[in_flight]
    assert kept["status"] in FINAL_SCORED and kept["model_code"] == "sim-v1", "the in-flight call finished and kept its result"

    run_worker(skip_backoff=True)
    assert sim.count() == at_switch, "nothing else is sent after the switch"
    with admin() as a:
        results = run_results(a, run_id)
        halted = events_named(a, "scoring_run_halted", run_id=run_id)
    assert results[in_flight] == kept, "the kept result isn't overwritten by the pause"
    finals = sorted(c for c, r in results.items() if r["status"] in FINAL_SCORED)
    paused = sorted(c for c, r in results.items() if (r["status"], r["reason_code"]) == ("not_screened", "ai_paused"))
    assert len(finals) == 2 and in_flight in finals, "the one scored before + the in-flight one"
    assert len(paused) == 3 and in_flight not in paused, "every CV not yet claimed is paused"
    assert run_row(run_id)["halted_reason"] == "ai_paused" and len(halted) == 1
    login(client, "cb_recruiter")
    page = run_page(client, rid, run_id).text
    row = page.split(f'data-result="{in_flight}"', 1)[1].split("</li>", 1)[0]
    assert re.match(r'\s+data-status="(scored|insufficient_evidence)"', row), "the kept result is shown"
    assert page.count(PAUSED_TEXT) == 3 and 'data-halted="ai_paused"' in page
