"""C-15-001 (built by C-15-002): who can see screening data, enforced in the database (SPEC-15 Data, Security;
AC-15-20 (planted row), 22).

screening_runs and screening_results: tenant + pod RLS, FORCE; results also need the candidate to be visible to the caller
(the candidates policy hides exec_band_L9 from all but hr_exec). scoring_cache: tenant RLS, FORCE, worker only.
scoring_ledger (no RLS) and scoring_reservations (tenant RLS): worker only; the app reads the budget through scoring_budget().
Approver, guest, masker and integration roles get nothing on the new tables.

Name keywords for `pytest -k`: isolation.
"""

import psycopg
import pytest

from conftest import (CRITERIA, add_candidates, admin_dsn, app_dsn, login, new_requisition, open_requisition, run_page,
                      set_persona, start_run)

NEW_TABLES = ("screening_runs", "screening_results", "scoring_cache", "scoring_ledger", "scoring_reservations")
OTHER_ROLES = ("pragmati_approver", "pragmati_branch_approver", "pragmati_risk_approver", "pragmati_guest",
               "pragmati_masker", "pragmati_integration")


@pytest.fixture
def pod_a_run(fresh_db, client):
    rid = new_requisition(client, "silico_pod_a")
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        add_candidates(admin, "silico", 2)
    return rid, start_run(client, rid)


def app_count(table: str, tenant: str, pod: str, role: str = "recruiter", where: str = "") -> int:
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, tenant, pod, role)
            return conn.execute(f"select count(*) from {table} {where}").fetchone()[0]


def test_isolation_another_pod_or_tenant_gets_404(pod_a_run, client):
    rid, run_id = pod_a_run
    assert run_page(client, rid, run_id).status_code == 200
    for persona in ("silico_pod_b", "silico_pod_c", "cb_recruiter", "cb_hr_exec"):
        login(client, persona)
        assert run_page(client, rid, run_id).status_code == 404, persona


def test_isolation_rows_by_tenant_and_pod_as_the_app_role(pod_a_run):
    assert app_count("screening_runs", "silico", "pod-a") == 1
    assert app_count("screening_results", "silico", "pod-a") == 2
    for tenant, pod in (("silico", "pod-b"), ("carbon_bank", "cb-ta"), ("", ""), ("silico", "")):
        assert app_count("screening_runs", tenant, pod) == 0, (tenant, pod)
        assert app_count("screening_results", tenant, pod) == 0, (tenant, pod)


@pytest.mark.parametrize("table", ["scoring_cache", "scoring_ledger", "scoring_reservations"])
def test_isolation_the_app_role_cannot_read_cache_or_ledger(fresh_db, table):
    with psycopg.connect(app_dsn()) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                set_persona(conn, "silico", "pod-a", "recruiter")
                conn.execute(f"select count(*) from {table}")


def test_isolation_the_app_reads_the_budget_through_the_function(fresh_db):
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "silico", "pod-a", "recruiter")
            spent, reserved = conn.execute("select spent_usd, reserved_usd from scoring_budget()").fetchone()
    assert (spent, reserved) == (0, 0)


def test_isolation_other_roles_have_no_grants(fresh_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        granted = [(role, table, priv) for role in OTHER_ROLES for table in NEW_TABLES
                   for priv in ("select", "insert", "update", "delete")
                   if admin.execute("select has_table_privilege(%s, %s, %s)", (role, table, priv)).fetchone()[0]]
    assert granted == []


def test_isolation_force_rls_on_the_tenant_tables(fresh_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        flags = dict(admin.execute("select relname, relforcerowsecurity from pg_class where relname = any(%s)",
                                   (["screening_runs", "screening_results", "scoring_cache"],)))
    assert flags == {"screening_runs": True, "screening_results": True, "scoring_cache": True}


def test_isolation_a_planted_l9_result_is_invisible_to_the_recruiter(fresh_db):
    """AC-15-20: even if a result row for the L9 candidate existed, only hr_exec could read it (candidate visibility)."""
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        rid = open_requisition(admin, "carbon_bank", "cb-ta")
        l9 = add_candidates(admin, "carbon_bank", 1, tier="exec_band_L9")[0]
        run_id = admin.execute(
            "insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, "
            "model_code, prompt_version, candidates, est_max_usd, started_by_role) values ('carbon_bank', 'cb-ta', %s, "
            "array[%s::uuid], %s, 'x', 'standin-v1', 'p', 1, 0, 'hr_exec') returning id", (rid, l9, CRITERIA)).fetchone()[0]
        admin.execute("insert into screening_results (run_id, tenant_id, pod_id, candidate_id, status) "
                      "values (%s, 'carbon_bank', 'cb-ta', %s, 'pending')", (run_id, l9))
    where = f"where run_id = '{run_id}'"
    assert app_count("screening_results", "carbon_bank", "cb-ta", "recruiter", where) == 0
    assert app_count("screening_results", "carbon_bank", "cb-ta", "hr_exec", where) == 1



# scoring_budget() is a security definer (the app has no grant on the ledger): locked down like guest_link_candidates()
# (row 09, C-09-002 STOP): fixed search_path with pg_temp last, every table schema-qualified, execute only as granted.


def test_isolation_scoring_budget_is_a_locked_down_definer_function(fresh_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        row = admin.execute(
            "select p.prosecdef, pg_get_userbyid(p.proowner), p.proconfig, p.prosrc, "
            "exists (select 1 from aclexplode(p.proacl) a where a.grantee = 0) "
            "from pg_proc p where p.proname = 'scoring_budget' and p.pronamespace = 'public'::regnamespace").fetchone()
        assert row is not None, "migration 015 creates scoring_budget()"
        definer, owner, config, body, public_execute = row
        may_execute = {name for (name,) in admin.execute(
            "select rolname from pg_roles where not rolsuper and rolname <> %s "
            "and has_function_privilege(oid, 'scoring_budget()', 'EXECUTE')", (owner,))}
    assert definer and owner == "pragmati_owner"
    assert config == ["search_path=public, pg_temp"], "a fixed search_path, pg_temp last"
    assert "public.scoring_ledger" in body, "the table is schema-qualified"
    assert public_execute is False
    assert may_execute == {"pragmati_app", "pragmati_worker"}


def test_isolation_scoring_budget_ignores_a_planted_temp_table(fresh_db):
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "silico", "pod-a", "recruiter")
            conn.execute("create temp table scoring_ledger (id int, spent_usd numeric, reserved_usd numeric)")
            conn.execute("insert into scoring_ledger values (1, 4.99, 0.01)")
            conn.execute("grant select on pg_temp.scoring_ledger to public")  # so a definer function resolving to it could read it
            assert conn.execute("select count(*) from pg_temp.scoring_ledger").fetchone()[0] == 1, "the app planted its row"
            assert conn.execute("select spent_usd, reserved_usd from scoring_budget()").fetchone() == (0, 0), \
                "the function read the temp table"
