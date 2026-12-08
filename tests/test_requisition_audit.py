"""C-10-002: requisition decisions are an append-only audit trail, checked by the database (SPEC-10 FR-10-07, 08, 16).

AC-10-04 (no update or delete, for every role, the owner included; the DB sets decided_at), AC-10-05 / AC-10-18 (the step
is checked against the login role, current_user, never app.role), AC-10-19 (one actor can't approve two steps),
AC-10-20 (the requester can't approve; the DB sets decided_by and requested_by), AC-10-17 (the trigger is there and on).

AC-10-19 and AC-10-20 hold today through the role mapping (KL-10-03): one step per approver role, and the requester is
always pragmati_app. So their refusals are reached here through planted rows: a test-only approval_steps row, and an
owner-set requested_by.

Name keywords for `pytest -k`: requisition_audit.
"""

import uuid

import psycopg
import pytest
from psycopg import errors

from conftest import PERSONAS, approver_dsn, set_persona

BRANCH_ROLE, RISK_ROLE = "pragmati_branch_approver", "pragmati_risk_approver"


def plant_requisition(admin, tenant="carbon_bank", pod="cb-ta", status="pending_approval") -> str:
    """A requisition inserted directly (as the superuser, past RLS), as the seed would."""
    return str(admin.execute(
        "insert into requisitions (tenant_id, pod_id, title, headcount, branch_code, source, status)"
        " values (%s, %s, 'Audit test requisition', 1, %s, 'app', %s) returning id",
        (tenant, pod, "CB-HN-01" if tenant == "carbon_bank" else None, status),
    ).fetchone()[0])


def as_approver(persona: str, role_setting: str | None = None):
    """A connection as the persona's login role, in a transaction with its tenant, pod and role set (as approver_tx).
    role_setting overrides app.role (to show the database doesn't read it)."""
    conn = psycopg.connect(approver_dsn(persona))
    tenant, pod, role = PERSONAS[persona]
    set_persona(conn, tenant, pod, role_setting or role)
    return conn


def decide(conn, requisition_id: str, step: str, decision: str = "approve", reason=None, **extra):
    cols = {"tenant_id": "carbon_bank", "pod_id": "cb-ta", "requisition_id": requisition_id, "step": step,
            "decision": decision, "reason": reason, **extra}
    names = ", ".join(cols)
    marks = ", ".join(["%s"] * len(cols))
    return conn.execute(f"insert into requisition_decisions ({names}) values ({marks}) returning id",
                        list(cols.values())).fetchone()[0]


def refused(fn) -> str | None:
    """Run fn; return the error class name if the database refused it, else None."""
    try:
        fn()
    except psycopg.Error as exc:
        return type(exc).__name__
    return None


# AC-10-04: append-only -------------------------------------------------------------------------------------------------


def test_requisition_audit_decisions_cannot_be_updated_or_deleted_by_any_role(fresh_db, admin_conn):
    rid = plant_requisition(admin_conn)
    with as_approver("cb_branch_manager") as conn:
        decision_id = decide(conn, rid, "branch")
        conn.commit()

    for persona in ("cb_branch_manager", "cb_risk_approver"):
        with as_approver(persona) as conn:
            assert refused(lambda: conn.execute("update requisition_decisions set decision = 'reject'")), persona
            conn.rollback()
            set_persona(conn, *PERSONAS[persona])
            assert refused(lambda: conn.execute("delete from requisition_decisions")), persona
    with psycopg.connect(__import__("conftest").app_dsn()) as conn:
        set_persona(conn, *PERSONAS["cb_recruiter"])
        assert refused(lambda: conn.execute("update requisition_decisions set decision = 'reject'"))
    with psycopg.connect(__import__("conftest").app_dsn()) as conn:
        assert refused(lambda: conn.execute("truncate requisition_decisions")), "app truncate"
    # The owner and the superuser: the trigger still refuses (only disabling or dropping it would not: KL-10-02).
    # The owner is under FORCE RLS, so it gets the tenant set; otherwise its update would match 0 rows and prove nothing.
    for who in ("set role pragmati_owner", "reset role"):
        for sql in ("update requisition_decisions set decision = 'reject' where id = %s",
                    "delete from requisition_decisions where id = %s"):
            with psycopg.connect(__import__("conftest").admin_dsn()) as conn:
                conn.execute(who)
                set_persona(conn, *PERSONAS["cb_recruiter"])
                assert refused(lambda: conn.execute(sql, (decision_id,))), (who, sql)
        with psycopg.connect(__import__("conftest").admin_dsn()) as conn:
            conn.execute(who)
            assert refused(lambda: conn.execute("truncate requisition_decisions cascade")), (who, "truncate")
    assert admin_conn.execute("select decision from requisition_decisions where id = %s", (decision_id,)).fetchone() == (
        "approve",)


def test_requisition_audit_decided_at_and_actor_are_set_by_the_database(fresh_db, admin_conn):
    rid = plant_requisition(admin_conn)
    with as_approver("cb_branch_manager") as conn:
        decision_id = decide(conn, rid, "branch", decided_at="2000-01-01T00:00:00Z", decided_by="someone_else")
        conn.commit()
    decided_at, decided_by, recent = admin_conn.execute(
        "select decided_at, decided_by, decided_at > now() - interval '1 minute' from requisition_decisions where id = %s",
        (decision_id,)).fetchone()
    assert recent, f"decided_at came from the insert ({decided_at}), not the database clock"
    assert decided_by == BRANCH_ROLE


def test_requisition_audit_trigger_exists_and_is_enabled(admin_conn):
    """AC-10-17, the KL-10-02 guard: the owner could disable the trigger; the suite would see it."""
    triggers = admin_conn.execute(
        "select tgname, tgenabled from pg_trigger where tgrelid = 'requisition_decisions'::regclass and not tgisinternal"
    ).fetchall()
    assert triggers, "no trigger on requisition_decisions"
    assert all(enabled == "O" for _, enabled in triggers), triggers


# AC-10-05, AC-10-18: the step is the login role's ---------------------------------------------------------------------


def test_requisition_audit_branch_role_records_the_branch_step(fresh_db, admin_conn):
    rid = plant_requisition(admin_conn)
    with as_approver("cb_branch_manager") as conn:
        decide(conn, rid, "branch")
        conn.commit()
    assert admin_conn.execute("select count(*) from requisition_decisions where requisition_id = %s", (rid,)).fetchone()[0] == 1


def test_requisition_audit_branch_role_cannot_record_the_risk_step_even_as_app_role_risk(fresh_db, admin_conn):
    rid = plant_requisition(admin_conn)
    with as_approver("cb_branch_manager", role_setting="risk_approver") as conn:
        assert refused(lambda: decide(conn, rid, "hq_risk")) == "InsufficientPrivilege"
    with as_approver("cb_risk_approver", role_setting="branch_manager") as conn:
        assert refused(lambda: decide(conn, rid, "branch")) == "InsufficientPrivilege"
    assert admin_conn.execute("select count(*) from requisition_decisions where requisition_id = %s", (rid,)).fetchone()[0] == 0


# AC-10-19, AC-10-20: separation of duties (planted: KL-10-03) ----------------------------------------------------------


def test_requisition_audit_one_actor_cannot_approve_both_steps_two_actors_can(fresh_db, admin_conn):
    admin_conn.execute("insert into approval_steps (tenant_id, step, db_role) values ('carbon_bank', 'hq_risk', %s)",
                       (BRANCH_ROLE,))  # test-only: lets the branch role reach both steps
    rid, control = plant_requisition(admin_conn), plant_requisition(admin_conn)
    with as_approver("cb_branch_manager") as conn:
        decide(conn, rid, "branch")
        conn.commit()
        set_persona(conn, *PERSONAS["cb_branch_manager"])
        assert refused(lambda: decide(conn, rid, "hq_risk")) is not None, "the same actor approved both steps"
    with as_approver("cb_branch_manager") as conn:
        decide(conn, control, "branch")
        conn.commit()
    with as_approver("cb_risk_approver") as conn:
        decide(conn, control, "hq_risk")
        conn.commit()
    assert admin_conn.execute(
        "select count(*), count(distinct decided_by) from requisition_decisions where requisition_id = %s", (control,)
    ).fetchone() == (2, 2)


def test_requisition_audit_the_requester_cannot_approve(fresh_db, admin_conn):
    rid = plant_requisition(admin_conn)
    admin_conn.execute("update requisitions set requested_by = %s where id = %s", (f"{BRANCH_ROLE}:branch_manager", rid))
    with as_approver("cb_branch_manager") as conn:
        assert refused(lambda: decide(conn, rid, "branch")) is not None, "the requester approved their own requisition"
    with as_approver("cb_risk_approver") as conn:  # another actor still can
        decide(conn, rid, "hq_risk")
        conn.commit()


def test_requisition_audit_requested_by_is_set_by_the_database(fresh_db, admin_conn):
    from conftest import app_dsn

    with psycopg.connect(app_dsn()) as conn:
        set_persona(conn, *PERSONAS["cb_recruiter"])
        rid = conn.execute(
            "insert into requisitions (tenant_id, pod_id, title, headcount, branch_code, source, status, requested_by)"
            " values ('carbon_bank', 'cb-ta', 'Teller', 1, 'CB-HN-01', 'app', 'pending_approval', %s) returning id",
            (f"{BRANCH_ROLE}:branch_manager",)).fetchone()[0]
        conn.commit()
    assert admin_conn.execute("select requested_by from requisitions where id = %s", (rid,)).fetchone() == (
        "pragmati_app:recruiter",)


def test_requisition_audit_seed_reset_still_empties_the_decisions(fresh_db, admin_conn):
    """--reset drops the schema as the superuser (KL-10-02's deliberate bypass, in app/db/migrate.py reset_schema), so it
    works with decisions present; every other path is refused (the tests above)."""
    rid = plant_requisition(admin_conn)
    with as_approver("cb_branch_manager") as conn:
        decide(conn, rid, "branch")
        conn.commit()
    assert admin_conn.execute("select count(*) from requisition_decisions").fetchone()[0] >= 1
    fresh_db()  # seed.run(reset=True), as `python -m app.seed --reset`
    # the reset seed writes its own one decision (the branch approval on the second seeded requisition)
    assert admin_conn.execute("select count(*) from requisition_decisions where requisition_id = %s", (rid,)).fetchone()[0] == 0
    assert admin_conn.execute("select count(*) from requisition_decisions").fetchone()[0] == 1
    assert admin_conn.execute("select count(*) from requisitions where title = 'Audit test requisition'").fetchone()[0] == 0
