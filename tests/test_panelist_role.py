"""Row 11 (SPEC-11 AC-11-05, AC-11-06): the panelist DB roles and DB-enforced blind scorecards.

pragmati_panelist is a NOLOGIN group role holding the grants; pragmati_panelist_1 and pragmati_panelist_2 are its login
members. They are tenant-bound through `panelists` on current_user, see zero raw candidate PII columns, read only
assigned interviews and `interview_%` events, and PostgreSQL RLS refuses peer scorecards until the panelist submits
their own.

Name keywords for `pytest -k`: panelist_role.
"""

import re

import psycopg
import pytest
from psycopg import errors

from conftest import login, panelist_dsn, set_persona, standard_candidates

GROUP = "pragmati_panelist"
LOGINS = {"cb_panelist_1": "pragmati_panelist_1", "cb_panelist_2": "pragmati_panelist_2"}
PANELIST_PERSONAS = {
    "cb_panelist_1": ("carbon_bank", "cb-ta", "panelist_1"),
    "cb_panelist_2": ("carbon_bank", "cb-ta", "panelist_2"),
}
ALLOWED_TABLES = {"panelists", "interviews", "interview_panelists", "interview_slots",
                  "interview_scorecards", "candidates", "events"}
FORBIDDEN = [
    "candidate_sources", "hires", "submittals", "pod_notes", "import_jobs", "import_rows",
    "shortlists", "shortlist_items", "shortlist_decisions", "guest_links", "outbox", "branches",
    "requisitions", "requisition_decisions", "approval_steps", "panelist_bookings",
    "interview_client_feedback", "screening_runs", "screening_results", "scoring_cache",
]
RAW_COLUMNS = [
    ("candidates", "full_name"), ("candidates", "email"), ("candidates", "phone"), ("candidates", "cv_text"),
    ("candidates", "email_norm"), ("candidates", "phone_norm"), ("candidate_sources", "email"),
    ("candidate_sources", "phone"), ("hires", "national_id"), ("import_rows", "raw"),
    ("interview_client_feedback", "comment"),
]
RAW_NAME = re.compile(r"email|phone|national_id|cv_text|full_name|address|url|^raw$|^edited$|^body$")


def connect(persona: str):
    conn = psycopg.connect(panelist_dsn(persona))
    set_persona(conn, *PANELIST_PERSONAS[persona])
    return conn


def denied(conn, sql: str) -> bool:
    try:
        conn.execute(sql)
    except errors.InsufficientPrivilege as exc:
        conn.rollback()
        return (exc.diag.message_primary or "").startswith("permission denied for")
    return False


def _seed_interview(admin_conn, panelist_keys=("panelist_1", "panelist_2"), tenant="carbon_bank", pod="cb-ta"):
    cid = standard_candidates(admin_conn, tenant, 1)[0]
    iid = str(admin_conn.execute(
        "insert into interviews (tenant_id, pod_id, candidate_id, title) values (%s, %s, %s, 'Panel Round 1') returning id",
        (tenant, pod, cid),
    ).fetchone()[0])
    for pk in panelist_keys:
        admin_conn.execute(
            "insert into interview_panelists (tenant_id, pod_id, interview_id, panelist_key) values (%s, %s, %s, %s)",
            (tenant, pod, iid, pk),
        )
    return iid, cid


# AC-11-05 -------------------------------------------------------------------------------------------------------------


def test_panelist_role_group_and_logins(admin_conn):
    roles = dict(admin_conn.execute(
        "select rolname, (rolcanlogin, rolsuper, rolbypassrls, rolinherit) from pg_roles where rolname = any(%s)",
        ([GROUP, *LOGINS.values()],),
    ).fetchall())
    assert roles.get(GROUP) == ("f", "f", "f", "t"), roles
    for login_role in LOGINS.values():
        assert roles.get(login_role) == ("t", "f", "f", "t"), (login_role, roles)
        assert admin_conn.execute("select pg_has_role(%s, %s, 'USAGE')", (login_role, GROUP)).fetchone()[0], login_role


def test_panelist_role_grants_and_no_raw_pii_in_catalog(admin_conn):
    readable = admin_conn.execute(
        "select c.relname, a.attname from pg_attribute a join pg_class c on c.oid = a.attrelid "
        "where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'v', 'm', 'p', 'f') and a.attnum > 0 "
        "and not a.attisdropped and has_column_privilege(%s, c.oid, a.attnum, 'SELECT')", (GROUP,),
    ).fetchall()
    assert {t for t, _ in readable} == ALLOWED_TABLES
    cand_cols = {c for t, c in readable if t == "candidates"}
    assert cand_cols == {"id", "seniority", "skills"}, cand_cols
    assert [f"{t}.{c}" for t, c in readable if RAW_NAME.search(c)] == []
    for login_role in LOGINS.values():
        assert admin_conn.execute("select count(*) from information_schema.role_table_grants where grantee = %s",
                                  (login_role,)).fetchone()[0] == 0, f"{login_role} holds grants of its own"


@pytest.mark.parametrize("persona", list(LOGINS))
@pytest.mark.parametrize("table", FORBIDDEN)
def test_panelist_role_cannot_select_forbidden_tables(seeded_db, persona, table):
    with connect(persona) as conn:
        assert denied(conn, f"select 1 from {table} limit 1"), f"{persona} may read {table}"


@pytest.mark.parametrize("table, column", RAW_COLUMNS, ids=[f"{t}.{c}" for t, c in RAW_COLUMNS])
def test_panelist_role_cannot_select_raw_column(seeded_db, table, column):
    with connect("cb_panelist_1") as conn:
        assert denied(conn, f"select {column} from {table} limit 1")


@pytest.mark.parametrize("persona", list(LOGINS))
def test_panelist_role_is_tenant_bound_whatever_the_setting(fresh_db, admin_conn, persona):
    silico_cid = standard_candidates(admin_conn, "silico", 1)[0]
    admin_conn.execute(
        "insert into interviews (tenant_id, pod_id, candidate_id, title) values ('silico', 'pod-a', %s, 'Silico loop')",
        (silico_cid,),
    )
    admin_conn.execute(
        "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) values "
        "('silico', 'interview_created', 'pytest', '{}', '{}')"
    )
    with psycopg.connect(panelist_dsn(persona)) as conn:
        set_persona(conn, "silico", "pod-a", "panelist_1")
        assert conn.execute("select count(*) from interviews").fetchone()[0] == 0
        assert conn.execute("select count(*) from events").fetchone()[0] == 0


def test_panelist_sees_only_interview_events(fresh_db, admin_conn):
    admin_conn.execute(
        "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) values "
        "('carbon_bank', 'pool_search', 'pytest', '{}', '{}'), "
        "('carbon_bank', 'interview_created', 'pytest', '{}', '{}')"
    )
    with connect("cb_panelist_1") as conn:
        names = {n for (n,) in conn.execute("select event_name from events")}
    assert names == {"interview_created"}, names


def test_panelist_http_gate_refuses_non_interview_routes(seeded_db, client):
    login(client, "cb_panelist_1")
    for path in ("/", "/pool", "/hires", "/imports", "/shortlists", "/requisitions", "/impact"):
        r = client.get(path)
        assert r.status_code == 403, f"panelist got {r.status_code} on {path}"


# AC-11-06: DB-enforced blind scorecards -------------------------------------------------------------------------------


def test_db_refuses_peer_scorecard_until_own_submitted(fresh_db, admin_conn):
    iid, _ = _seed_interview(admin_conn, ("panelist_1", "panelist_2"))

    # Panelist 2 submits first
    with connect("cb_panelist_2") as c2:
        c2.execute(
            "insert into interview_scorecards "
            "(tenant_id, pod_id, interview_id, panelist_key, role_fit, problem_solving, communication, recommendation, comment) "
            "values ('carbon_bank', 'cb-ta', %s, 'panelist_2', 5, 4, 4, 'strong_yes', 'Panelist 2 private view')",
            (iid,),
        )
        c2.commit()

    # Before Panelist 1 submits: direct SQL returns 0 rows!
    with connect("cb_panelist_1") as c1:
        rows_before = c1.execute("select panelist_key, comment from interview_scorecards where interview_id = %s", (iid,)).fetchall()
        assert rows_before == [], f"blind gate broken: {rows_before}"

        # Panelist 1 also cannot forge panelist_2's scorecard
        with pytest.raises(errors.InsufficientPrivilege):
            c1.execute(
                "insert into interview_scorecards "
                "(tenant_id, pod_id, interview_id, panelist_key, role_fit, problem_solving, communication, recommendation) "
                "values ('carbon_bank', 'cb-ta', %s, 'panelist_2', 1, 1, 1, 'no')",
                (iid,),
            )
        c1.rollback()

    # Now Panelist 1 submits their own scorecard
    with connect("cb_panelist_1") as c1:
        c1.execute(
            "insert into interview_scorecards "
            "(tenant_id, pod_id, interview_id, panelist_key, role_fit, problem_solving, communication, recommendation, comment) "
            "values ('carbon_bank', 'cb-ta', %s, 'panelist_1', 4, 4, 5, 'yes', 'Panelist 1 independent view')",
            (iid,),
        )
        c1.commit()

    # After Panelist 1 submits: both scorecards are now readable!
    with connect("cb_panelist_1") as c1:
        rows_after = dict(c1.execute(
            "select panelist_key, recommendation from interview_scorecards where interview_id = %s", (iid,)
        ).fetchall())
        assert rows_after == {"panelist_1": "yes", "panelist_2": "strong_yes"}

    # Unassigned interview is invisible to Panelist 1
    iid2, _ = _seed_interview(admin_conn, ("panelist_2",))
    with connect("cb_panelist_1") as c1:
        assert c1.execute("select count(*) from interviews where id = %s", (iid2,)).fetchone()[0] == 0
