"""C-10-002: Carbon Bank requisitions through the core and the web (SPEC-10 FR-10-04…06, 12…14).

The contract these tests pin (SPEC-10 API contract, PLAN-10 Files):
- app.core.requisitions.create(conn, approval, directory, *, title, headcount, branch_code) -> requisition id (str);
  requisitions.Refused(code) for title_invalid, headcount_invalid, branch_code_missing, branch_code_unknown.
- requisitions.decide(conn, approval, requisition_id, *, role, decision, reason=None) -> the new status;
  Refused(code) for not_an_approver, already_decided, not_pending, reason_required, not_found. A refusal emits
  requisition_decision_refused on the caller's connection, which commits it.
- app.db.session.approver_tx(persona): the persona's own login role. lock_for_update(conn, requisition_id=...) is rank 0.
- Web: POST /requisitions (title, headcount, branch_code) -> 303 /requisitions/{id}; POST /requisitions/{id}/decisions
  (decision, reason) -> 303; markers data-requisition-status, data-nav.

AC-10-02, 03, 08, 09, 10, 11, 21 (and 04's DB clock through the timeline).
Name keywords for `pytest -k`: requisitions.
"""

import re
import threading
import time

import psycopg
import pytest

from conftest import PERSONAS, events_named, login

LOCK_TIMEOUT = "3s"


def persona(key: str):
    from app.web.auth import Persona

    return Persona(key, *PERSONAS[key])


def create(title="Teller, Hai Phong branch", headcount=2, branch_code="CB-HN-01") -> str:
    from app.config import tenants
    from app.core import requisitions
    from app.db.session import tenant_tx

    with tenant_tx(persona("cb_recruiter")) as conn:
        return requisitions.create(conn, tenants.adapter("carbon_bank", "approval"),
                                   tenants.adapter("carbon_bank", "hcm_directory"),
                                   title=title, headcount=headcount, branch_code=branch_code)


def decide(key: str, rid: str, decision="approve", reason=None):
    """Decide as persona `key` through the path the web uses. Returns the status, or the refusal code."""
    from app.config import tenants
    from app.core import requisitions
    from app.db.session import approver_tx, tenant_tx

    p = persona(key)
    tx = approver_tx if key in ("cb_branch_manager", "cb_risk_approver") else tenant_tx
    with tx(p) as conn:
        try:  # caught inside the transaction, as the web does, so the refusal's event commits
            return requisitions.decide(conn, tenants.adapter("carbon_bank", "approval"), rid, role=p.role,
                                       decision=decision, reason=reason)
        except requisitions.Refused as exc:
            return exc.code


def status_of(admin, rid):
    return admin.execute("select status from requisitions where id = %s", (rid,)).fetchone()[0]


# AC-10-02, 03 -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("order", [("cb_branch_manager", "cb_risk_approver"), ("cb_risk_approver", "cb_branch_manager")],
                         ids=["branch_first", "risk_first"])
def test_requisitions_either_order_opens_once(fresh_db, sims_server, admin_conn, order):
    rid = create()
    assert status_of(admin_conn, rid) == "pending_approval"
    assert decide(order[0], rid) == "pending_approval"
    assert decide(order[1], rid) == "open"
    opened = admin_conn.execute("select opened_at is not null from requisitions where id = %s", (rid,)).fetchone()[0]
    assert opened
    assert len(events_named(admin_conn, "requisition_opened", requisition_id=rid)) == 1
    assert len(events_named(admin_conn, "requisition_decision_recorded", requisition_id=rid)) == 2


def test_requisitions_reject_closes_and_nothing_more_is_accepted(fresh_db, sims_server, admin_conn):
    rid = create()
    assert decide("cb_branch_manager", rid) == "pending_approval", "one approval only: still pending"
    assert decide("cb_risk_approver", rid, "reject") == "reason_required"
    assert decide("cb_risk_approver", rid, "reject", "headcount_freeze") == "rejected"
    assert decide("cb_risk_approver", rid, "approve") == "not_pending"
    assert status_of(admin_conn, rid) == "rejected"
    assert len(events_named(admin_conn, "requisition_rejected", requisition_id=rid)) == 1


def test_requisitions_refusals_are_codes_and_events(fresh_db, sims_server, admin_conn):
    rid = create()
    assert decide("cb_recruiter", rid) == "not_an_approver"
    assert decide("cb_hr_exec", rid) == "not_an_approver"
    assert decide("cb_branch_manager", rid) == "pending_approval"
    assert decide("cb_branch_manager", rid) == "already_decided"
    codes = [e["code"] for e in events_named(admin_conn, "requisition_decision_refused", requisition_id=rid)]
    assert codes == ["not_an_approver", "not_an_approver", "already_decided"]


def test_requisitions_create_checks_its_fields_and_the_branch(fresh_db, sims_server, admin_conn):
    from app.core import requisitions

    for kwargs, code in [({"title": ""}, "title_invalid"), ({"title": "x" * 121}, "title_invalid"),
                         ({"title": "a\x00b"}, "title_invalid"), ({"headcount": 0}, "headcount_invalid"),
                         ({"headcount": 51}, "headcount_invalid"), ({"branch_code": ""}, "branch_code_missing"),
                         ({"branch_code": "CB-XX-99"}, "branch_code_unknown")]:
        with pytest.raises(requisitions.Refused) as exc:
            create(**kwargs)
        assert exc.value.code == code, kwargs
    assert admin_conn.execute("select count(*) from requisitions where source = 'app' and title = ''").fetchone()[0] == 0


def test_requisitions_events_carry_no_title(fresh_db, sims_server, admin_conn):
    """AC-10-10: the allowlist refuses a title; the stored events hold ids and codes only."""
    from app.core.events import emit

    title = "Teller, Probe Title 4417"
    rid = create(title=title)
    decide("cb_branch_manager", rid)
    decide("cb_risk_approver", rid)
    rows = admin_conn.execute("select properties::text from events where event_name like 'requisition%'").fetchall()
    assert rows and not any(title in r[0] or "Probe Title" in r[0] for r in rows)
    with psycopg.connect(__import__("conftest").app_dsn()) as conn:
        __import__("conftest").set_persona(conn, *PERSONAS["cb_recruiter"])
        with pytest.raises(Exception):
            emit(conn, "requisition_created", "pytest", {"requisition_id": rid, "source": "app", "steps": 2, "title": title})


# Refusals the database raises (Hoang, C-10-004 approval): the event is stored with its code; the decision isn't. ----------


class StepFor:
    """A test-only ApprovalPort: Carbon Bank's steps, but `role` decides `step` (to reach the database's own checks)."""

    def __init__(self, role, step):
        self.role, self.step = role, step

    def steps(self):
        return ("branch", "hq_risk")

    def step_for(self, role):
        return self.step if role == self.role else None


def decide_with(approval, key, rid):
    from app.core import requisitions
    from app.db.session import approver_tx

    with approver_tx(persona(key)) as conn:
        try:
            return requisitions.decide(conn, approval, rid, role=persona(key).role, decision="approve")
        except requisitions.Refused as exc:
            return exc.code


def decisions_of(admin, rid):
    return admin.execute("select step, decided_by from requisition_decisions where requisition_id = %s order by step",
                         (rid,)).fetchall()


def refusal_codes(admin, rid):
    return [e["code"] for e in events_named(admin, "requisition_decision_refused", requisition_id=rid)]


def test_requisitions_db_refusal_requester_cannot_decide_is_an_event(fresh_db, sims_server, admin_conn):
    rid = create()
    admin_conn.execute("update requisitions set requested_by = 'pragmati_branch_approver:branch_manager' where id = %s",
                       (rid,))  # planted (KL-10-03): today the requester is always pragmati_app
    assert decide("cb_branch_manager", rid) == "requester_cannot_decide"
    assert refusal_codes(admin_conn, rid) == ["requester_cannot_decide"]
    assert decisions_of(admin_conn, rid) == []
    assert status_of(admin_conn, rid) == "pending_approval"


def test_requisitions_db_refusal_same_actor_twice_is_an_event(fresh_db, sims_server, admin_conn):
    admin_conn.execute("insert into approval_steps (tenant_id, step, db_role) values ('carbon_bank', 'hq_risk', "
                       "'pragmati_branch_approver')")  # test-only: the branch role may reach the risk step in the DB
    rid = create()
    assert decide("cb_branch_manager", rid) == "pending_approval"
    assert decide_with(StepFor("branch_manager", "hq_risk"), "cb_branch_manager", rid) == "same_actor_twice"
    assert refusal_codes(admin_conn, rid) == ["same_actor_twice"]
    assert decisions_of(admin_conn, rid) == [("branch", "pragmati_branch_approver")]
    assert status_of(admin_conn, rid) == "pending_approval"


def test_requisitions_db_refusal_step_not_the_login_roles_is_an_event(fresh_db, sims_server, admin_conn):
    rid = create()
    assert decide_with(StepFor("branch_manager", "hq_risk"), "cb_branch_manager", rid) == "step_not_allowed"
    assert refusal_codes(admin_conn, rid) == ["step_not_allowed"]
    assert decisions_of(admin_conn, rid) == []


# AC-10-11: two approvers at the same moment ------------------------------------------------------------------------------


def test_requisitions_race_two_approvers_one_waits_one_open(fresh_db, sims_server, admin_conn, monkeypatch):
    from app.config import tenants
    from app.core import requisitions
    from app.db.session import approver_tx

    rid = create()
    approval = tenants.adapter("carbon_bank", "approval")
    first_in = threading.Event()
    release = threading.Event()
    out = {}

    def holder():
        with approver_tx(persona("cb_risk_approver")) as conn:
            out["first"] = requisitions.decide(conn, approval, rid, role="risk_approver", decision="approve")
            out["pid"] = conn.info.backend_pid
            first_in.set()
            release.wait(10)

    def second():
        monkeypatch.setenv("PGOPTIONS", f"-c lock_timeout={LOCK_TIMEOUT}")
        try:
            with approver_tx(persona("cb_branch_manager")) as conn:
                out["second"] = requisitions.decide(conn, approval, rid, role="branch_manager", decision="approve")
        except Exception as exc:  # noqa: BLE001: the class name is the evidence
            out["error"] = type(exc).__name__

    t1 = threading.Thread(target=holder)
    t1.start()
    assert first_in.wait(10)
    t2 = threading.Thread(target=second)
    t2.start()
    deadline, waited = time.monotonic() + 2, False
    while time.monotonic() < deadline and not waited:
        waited = bool(admin_conn.execute(
            "select 1 from pg_stat_activity a where a.wait_event_type = 'Lock' and %s = any(pg_blocking_pids(a.pid))",
            (out["pid"],)).fetchone())
        time.sleep(0.05)
    release.set()
    t1.join(10)
    t2.join(10)
    assert waited, "the second approver did not wait on the requisition row"
    assert "error" not in out, out.get("error")
    assert (out["first"], out["second"]) == ("pending_approval", "open")
    assert len(events_named(admin_conn, "requisition_opened", requisition_id=rid)) == 1


def test_requisitions_requisition_row_is_rank_zero(fresh_db, admin_conn):
    """Lock order: requisition row → shortlist row → …; asking for it after a shortlist row is a violation."""
    from app.core.locks import LockOrderViolation, lock_for_update

    rid = str(admin_conn.execute(
        "insert into requisitions (tenant_id, pod_id, title, headcount, branch_code, source, status)"
        " values ('carbon_bank', 'cb-ta', 'Lock test', 1, 'CB-HN-01', 'app', 'pending_approval') returning id").fetchone()[0])
    sl = admin_conn.execute("insert into shortlists (tenant_id, pod_id, title) values ('carbon_bank', 'cb-ta', 'Lock test')"
                            " returning id::text").fetchone()  # the seed has no shortlists
    with psycopg.connect(__import__("conftest").admin_dsn()) as conn:
        __import__("conftest").set_persona(conn, *PERSONAS["cb_recruiter"])
        lock_for_update(conn, requisition_id=rid, shortlist_id=sl[0])  # in order, one call
        conn.rollback()
        __import__("conftest").set_persona(conn, *PERSONAS["cb_recruiter"])
        lock_for_update(conn, shortlist_id=sl[0])
        with pytest.raises(LockOrderViolation):
            lock_for_update(conn, requisition_id=rid)


# Web: AC-10-08, 09, 21 -----------------------------------------------------------------------------------------------------


def post_requisition(client, **form):
    data = {"title": "Teller, Hai Phong branch", "headcount": "2", "branch_code": "CB-HN-01", **form}
    return client.post("/requisitions", data=data, follow_redirects=False)


def test_requisitions_web_flow_both_approvers(fresh_db, sims_server, client, admin_conn):
    login(client, "cb_recruiter")
    r = post_requisition(client)
    assert r.status_code == 303, r.text
    rid = re.fullmatch(r"/requisitions/([0-9a-f-]{36})", r.headers["location"]).group(1)
    assert 'data-requisition-status="pending_approval"' in client.get(f"/requisitions/{rid}").text
    for key in ("cb_risk_approver", "cb_branch_manager"):
        login(client, key)
        r = client.post(f"/requisitions/{rid}/decisions", data={"decision": "approve"}, follow_redirects=False)
        assert r.status_code == 303, (key, r.status_code)
    page = client.get(f"/requisitions/{rid}").text
    assert 'data-requisition-status="open"' in page
    assert status_of(admin_conn, rid) == "open"


def test_requisitions_web_recruiter_decision_is_403_and_an_event(fresh_db, sims_server, client, admin_conn):
    rid = create()
    login(client, "cb_recruiter")
    r = client.post(f"/requisitions/{rid}/decisions", data={"decision": "approve"}, follow_redirects=False)
    assert r.status_code == 403
    assert [e["code"] for e in events_named(admin_conn, "requisition_decision_refused", requisition_id=rid)] == [
        "not_an_approver"]


@pytest.mark.parametrize("key", ["cb_branch_manager", "cb_risk_approver"])
def test_requisitions_web_approvers_reach_only_requisition_pages(fresh_db, client, admin_conn, key):
    cid = admin_conn.execute("select id::text from candidates where tenant_id = 'carbon_bank' limit 1").fetchone()[0]
    login(client, key)
    for path in ["/pool", "/pool/withdrawn", "/hires", "/imports", "/shortlists", "/impact", f"/candidates/{cid}"]:
        assert client.get(path, follow_redirects=False).status_code == 403, path
    assert client.post("/requisitions", data={"title": "x", "headcount": "1", "branch_code": "CB-HN-01"},
                       follow_redirects=False).status_code == 403, "an approver can't create"
    page = client.get("/requisitions")
    assert page.status_code == 200
    assert set(re.findall(r'data-nav="([a-z_-]+)"', page.text)) == {"requisitions", "offers"}


def test_requisitions_web_other_pod_or_tenant_gets_404(fresh_db, sims_server, client):
    rid = create()
    for key in ("silico_pod_a", "silico_pod_b"):
        login(client, key)
        assert client.get(f"/requisitions/{rid}").status_code == 404, key
        assert rid not in client.get("/requisitions").text


def test_requisitions_web_approver_console_shows_only_requisition_events_and_runs_no_lookups(
        fresh_db, sims_server, client, admin_conn, monkeypatch):
    """AC-10-21: as an approver, /events/recent reads only requisition events, and no statement touches candidates,
    hires or import rows (the approver roles would get a permission error anyway; this pins that the code doesn't try)."""
    rid = create()
    cid = admin_conn.execute("select id::text from candidates where tenant_id = 'carbon_bank' limit 1").fetchone()[0]
    admin_conn.execute("insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) values "
                       "('carbon_bank', 'contact_logged', 'pytest', '{}', jsonb_build_object('candidate_id', %s::text))",
                       (cid,))
    login(client, "cb_branch_manager")
    seen: list[str] = []
    real = psycopg.Connection.execute

    def spy(self, query, *args, **kwargs):
        seen.append(str(query))
        return real(self, query, *args, **kwargs)

    monkeypatch.setattr(psycopg.Connection, "execute", spy)
    r = client.get("/events/recent?all=1")
    monkeypatch.setattr(psycopg.Connection, "execute", real)
    assert r.status_code == 200, r.text
    shown = set(re.findall(r"requisition_[a-z_]+|contact_logged", r.text))
    assert "contact_logged" not in shown and any(s.startswith("requisition_") for s in shown), shown
    touched = [q for q in seen if re.search(r"\b(candidates|hires|import_rows)\b", q)]
    assert touched == [], touched
