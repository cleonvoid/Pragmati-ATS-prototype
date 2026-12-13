"""C-10-002: the approver DB roles (SPEC-10 FR-10-15, Hoang's Q1 + the side review).

pragmati_approver is a NOLOGIN group role holding the grants; pragmati_branch_approver and pragmati_risk_approver are its
login members, one per approver persona. They read and write requisitions and their decisions, and only requisition
events. Candidates, CV text, contacts, submittals, hires and every other table are refused by the database (a permission
error, not an empty answer). AC-10-15, AC-10-16.

Name keywords for `pytest -k`: approver_role.
"""

import re

import psycopg
import pytest
from psycopg import errors

from conftest import PERSONAS, approver_dsn, set_persona

GROUP = "pragmati_approver"
LOGINS = {"cb_branch_manager": "pragmati_branch_approver", "cb_risk_approver": "pragmati_risk_approver"}
ALLOWED_TABLES = {"requisitions", "requisition_decisions", "approval_steps", "events",
                  "offer_templates", "offers", "offer_versions", "offer_decisions"}
FORBIDDEN = ["candidates", "candidate_sources", "hires", "submittals", "pod_notes", "import_jobs", "import_rows",
             "shortlists", "shortlist_items", "shortlist_decisions", "guest_links", "outbox", "branches",
             "job_postings", "sim_board_postings", "sim_board_faults",
             "sim_peoplecore_workers", "sim_bench_engineers", "sim_webhook_log", "sim_settings"]
RAW_COLUMNS = [("candidates", "full_name"), ("candidates", "email"), ("candidates", "phone"), ("candidates", "cv_text"),
               ("candidates", "email_norm"), ("candidates", "phone_norm"), ("candidate_sources", "email"),
               ("candidate_sources", "phone"), ("hires", "national_id"), ("import_rows", "raw")]
RAW_NAME = re.compile(r"email|phone|national_id|cv_text|full_name|address|url|^raw$|^edited$|^comment$|^body$")


def connect(persona: str):
    conn = psycopg.connect(approver_dsn(persona))
    set_persona(conn, *PERSONAS[persona])
    return conn


def denied(conn, sql: str) -> bool:
    """A permission error ("permission denied for ..."), not an RLS refusal and not an empty answer."""
    try:
        conn.execute(sql)
    except errors.InsufficientPrivilege as exc:
        conn.rollback()
        return (exc.diag.message_primary or "").startswith("permission denied for")
    return False


# AC-10-15 -------------------------------------------------------------------------------------------------------------


def test_approver_role_group_and_logins(admin_conn):
    roles = dict(admin_conn.execute(
        "select rolname, (rolcanlogin, rolsuper, rolbypassrls, rolinherit) from pg_roles where rolname = any(%s)",
        ([GROUP, *LOGINS.values()],)).fetchall())
    assert roles.get(GROUP) == ("f", "f", "f", "t"), roles  # no login, not super, no bypassrls, inherit
    for login in LOGINS.values():
        assert roles.get(login) == ("t", "f", "f", "t"), (login, roles)
        assert admin_conn.execute("select pg_has_role(%s, %s, 'USAGE')", (login, GROUP)).fetchone()[0], login


def test_approver_role_grants_are_exactly_these(admin_conn):
    tables = admin_conn.execute(
        "select table_name, privilege_type from information_schema.role_table_grants where grantee = %s order by 1, 2",
        (GROUP,)).fetchall()
    assert tables == [("approval_steps", "SELECT"), ("events", "INSERT"), ("events", "SELECT"),
                      ("offer_decisions", "INSERT"), ("offer_decisions", "SELECT"),
                      ("offer_templates", "SELECT"), ("offer_versions", "SELECT"), ("offers", "SELECT"),
                      ("requisition_decisions", "INSERT"), ("requisition_decisions", "SELECT"),
                      ("requisitions", "SELECT")]
    columns = admin_conn.execute(
        "select table_name, column_name, privilege_type from information_schema.column_privileges where grantee = %s "
        "and (table_name, privilege_type) not in (select table_name, privilege_type from "
        "information_schema.role_table_grants where grantee = %s) order by 1, 2, 3", (GROUP, GROUP)).fetchall()
    assert columns == [("offers", "closed_at", "UPDATE"), ("offers", "status", "UPDATE"), ("offers", "updated_at", "UPDATE"),
                       ("requisitions", "closed_at", "UPDATE"), ("requisitions", "opened_at", "UPDATE"),
                       ("requisitions", "status", "UPDATE")]
    for login in LOGINS.values():
        assert admin_conn.execute("select count(*) from information_schema.role_table_grants where grantee = %s",
                                  (login,)).fetchone()[0] == 0, f"{login} holds grants of its own"


@pytest.mark.parametrize("persona", list(LOGINS))
@pytest.mark.parametrize("table", FORBIDDEN)
def test_approver_role_cannot_select_from(seeded_db, persona, table):
    with connect(persona) as conn:
        assert denied(conn, f"select 1 from {table} limit 1"), f"{persona} may read {table}"


@pytest.mark.parametrize("table, column", RAW_COLUMNS, ids=[f"{t}.{c}" for t, c in RAW_COLUMNS])
def test_approver_role_cannot_select_raw_column(seeded_db, table, column):
    with connect("cb_branch_manager") as conn:
        assert denied(conn, f"select {column} from {table} limit 1")


def test_approver_role_reads_only_its_tables_in_the_catalog(admin_conn):
    """Every table and column the group can select, read from the catalog: a new table or column is caught."""
    readable = admin_conn.execute(
        "select c.relname, a.attname from pg_attribute a join pg_class c on c.oid = a.attrelid "
        "where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'v', 'm', 'p', 'f') and a.attnum > 0 "
        "and not a.attisdropped and has_column_privilege(%s, c.oid, a.attnum, 'SELECT')", (GROUP,)).fetchall()
    assert {t for t, _ in readable} == ALLOWED_TABLES
    assert [f"{t}.{c}" for t, c in readable if RAW_NAME.search(c)] == []


def test_approver_role_sees_only_requisition_events(fresh_db, admin_conn):
    admin_conn.execute("insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) values "
                       "('carbon_bank', 'pool_search', 'pytest', '{}', '{}'), "
                       "('carbon_bank', 'requisition_created', 'pytest', '{}', '{}'), "
                       "('carbon_bank', 'offer_created', 'pytest', '{}', '{}')")
    with connect("cb_branch_manager") as conn:
        names = {n for (n,) in conn.execute("select event_name from events")}
    assert names == {"requisition_created", "offer_created"}, names


# AC-10-16 -------------------------------------------------------------------------------------------------------------


def test_approver_role_another_tenants_requisition_is_invisible_and_cannot_be_decided(fresh_db, admin_conn):
    silico = str(admin_conn.execute(
        "insert into requisitions (tenant_id, pod_id, title, headcount, source, external_ref, status)"
        " values ('silico', 'pod-a', 'Other tenant', 1, 'erp', 'ERP-SEAT-9901', 'pending_approval') returning id"
    ).fetchone()[0])
    with connect("cb_branch_manager") as conn:
        assert conn.execute("select count(*) from requisitions where id = %s", (silico,)).fetchone()[0] == 0
        for tenant, pod in (("carbon_bank", "cb-ta"), ("silico", "pod-a")):
            set_persona(conn, tenant, pod, "branch_manager")
            try:
                conn.execute("insert into requisition_decisions (tenant_id, pod_id, requisition_id, step, decision)"
                             " values (%s, %s, %s, 'branch', 'approve')", (tenant, pod, silico))
            except psycopg.Error:
                conn.rollback()
            else:
                pytest.fail(f"a decision on another tenant's requisition was accepted (tenant setting {tenant})")
    assert admin_conn.execute("select count(*) from requisition_decisions where requisition_id = %s", (silico,)).fetchone()[0] == 0


@pytest.mark.parametrize("persona", list(LOGINS))
def test_approver_role_reads_are_bound_to_its_tenant_whatever_the_setting(fresh_db, admin_conn, persona):
    """Hoang, after PROOF-10's note: an approver login role is tenant-bound (approval_steps on current_user), so its reads
    are too. With app.tenant_id switched by hand to silico, it reads 0 Silico requisitions, decisions and events."""
    rid = str(admin_conn.execute(
        "insert into requisitions (tenant_id, pod_id, title, headcount, source, status)"
        " values ('silico', 'pod-a', 'Tenant-bound probe', 1, 'app', 'pending_approval') returning id").fetchone()[0])
    with admin_conn.transaction():  # a decision as the owner (the superuser made the requisition, so not its requester)
        admin_conn.execute("set local role pragmati_owner")
        set_persona(admin_conn, "silico", "pod-a", "system")
        admin_conn.execute("insert into requisition_decisions (tenant_id, pod_id, requisition_id, step, decision)"
                           " values ('silico', 'pod-a', %s, 'branch', 'approve')", (rid,))
    admin_conn.execute("insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) values "
                       "('silico', 'requisition_created', 'pytest', '{}', jsonb_build_object('requisition_id', %s::text))", (rid,))
    queries = {  # the Silico rows exist (checked as the superuser), so 0 below is the policy, not an empty table
        "requisitions": "select count(*) from requisitions where tenant_id = 'silico'",
        "requisition_decisions": "select count(*) from requisition_decisions where tenant_id = 'silico'",
        "events": "select count(*) from events where tenant_id = 'silico' and event_name like 'requisition%'",
    }
    assert {t: admin_conn.execute(q).fetchone()[0] for t, q in queries.items()} == dict.fromkeys(queries, 1)
    with psycopg.connect(approver_dsn(persona)) as conn:
        set_persona(conn, "silico", "pod-a", PERSONAS[persona][2])
        assert {t: conn.execute(q).fetchone()[0] for t, q in queries.items()} == dict.fromkeys(queries, 0)
        conn.rollback()
        set_persona(conn, *PERSONAS[persona])  # its own tenant still reads (a control: the policy doesn't hide everything)
        assert conn.execute("select count(*) from requisitions where tenant_id = 'carbon_bank'").fetchone()[0] >= 1


def test_approver_role_cannot_create_a_requisition(seeded_db):
    with connect("cb_branch_manager") as conn:
        assert denied(conn, "insert into requisitions (tenant_id, pod_id, title, headcount, source, status)"
                            " values ('carbon_bank', 'cb-ta', 'x', 1, 'app', 'open')")


# approval_steps: only the owner writes it (Hoang, C-10-003 approval) -------------------------------------------------

def _writer_dsns() -> dict:
    import os

    from conftest import _dsn, app_dsn, guest_dsn, masker_dsn, sim_dsn, worker_dsn

    return {
        "pragmati_app": app_dsn(),
        "pragmati_branch_approver": approver_dsn("cb_branch_manager"),
        "pragmati_risk_approver": approver_dsn("cb_risk_approver"),
        "pragmati_guest": guest_dsn(),
        "pragmati_masker": masker_dsn(),
        "pragmati_integration": _dsn("pragmati_integration", os.environ["INTEGRATION_DB_PASSWORD"]),
        "pragmati_worker": worker_dsn(),
        "sim_role": sim_dsn(),
    }


APPROVAL_STEPS_WRITES = [
    "insert into approval_steps (tenant_id, step, db_role) values ('carbon_bank', 'hq_risk', 'pragmati_branch_approver')",
    "update approval_steps set db_role = 'pragmati_branch_approver'",
    "delete from approval_steps",
    "truncate approval_steps",
]


@pytest.mark.parametrize("sql", APPROVAL_STEPS_WRITES, ids=["insert", "update", "delete", "truncate"])
@pytest.mark.parametrize("role", sorted(_writer_dsns()))
def test_approver_role_only_the_owner_writes_approval_steps(seeded_db, admin_conn, role, sql):
    before = admin_conn.execute("select * from approval_steps order by 1, 2, 3").fetchall()
    with psycopg.connect(_writer_dsns()[role]) as conn:
        set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
        assert denied(conn, sql), f"{role} may run: {sql}"
    assert admin_conn.execute("select * from approval_steps order by 1, 2, 3").fetchall() == before


def test_approver_role_approval_steps_writers_in_the_catalog(admin_conn):
    """Every role but the owner (and superusers) lacks insert, update, delete and truncate on approval_steps."""
    writers = admin_conn.execute(
        "select r.rolname from pg_roles r where not r.rolsuper and r.rolname <> 'pragmati_owner' and r.rolname not like 'pg\\_%' "
        "and (has_table_privilege(r.oid, 'approval_steps', 'INSERT') or has_table_privilege(r.oid, 'approval_steps', 'UPDATE') "
        "  or has_table_privilege(r.oid, 'approval_steps', 'DELETE') or has_table_privilege(r.oid, 'approval_steps', 'TRUNCATE'))"
    ).fetchall()
    assert writers == []
    assert admin_conn.execute("select tableowner from pg_tables where tablename = 'approval_steps'").fetchone() == (
        "pragmati_owner",)
