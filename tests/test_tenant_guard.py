"""FIX-01: an empty tenant setting is treated as no tenant; the database refuses rows without a valid tenant.

After a transaction that set app.tenant_id with set_config(..., true), the setting reads back as '' (not NULL) on
that connection. The worker reuses its connection, so a later transaction that forgets to set the tenant must not be
able to write a row, whatever the code does.
"""

import psycopg
import pytest
from psycopg import errors

from conftest import Undo, attempt, set_persona

REFUSED = (errors.ForeignKeyViolation, errors.NotNullViolation, errors.CheckViolation, errors.InsufficientPrivilege)

# One valid-looking INSERT per tenant table. %s is the tenant. Rows that need a parent select it from a row that exists.
INSERTS = {
    "branches": "insert into branches (tenant_id, code, name) values (%s, 'X-1', 'x')",
    "candidates": "insert into candidates (tenant_id, full_name) values (%s, 'Fix One')",
    "candidate_sources": "insert into candidate_sources (tenant_id, candidate_id, board) select %s, id, 'seed' from candidates limit 1",
    "pod_notes": "insert into pod_notes (tenant_id, pod_id, body) values (%s, 'pod-a', 'b')",
    "submittals": "insert into submittals (tenant_id, candidate_id, pod_id) select %s, id, 'pod-a' from candidates limit 1",
    "hires": "insert into hires (tenant_id, pod_id, candidate_id, national_id, branch_code, start_date) select %s, 'cb-ta', id, '1', 'b', current_date from candidates limit 1",
    "events": "insert into events (tenant_id, event_name, ui_trigger, tenant_context) values (%s, 'x', 'x', '{}')",
    "import_jobs": "insert into import_jobs (tenant_id, uploaded_by_pod, uploaded_by_role, idempotency_key, board, file_name, file_sha256) values (%s, 'pod-a', 'r', 'k', 'topdev', 'f', 's')",
    "import_rows": "insert into import_rows (tenant_id, job_id, row_no, raw, status) select %s, id, 1, '{}', 'imported' from import_jobs limit 1",
    "outbox": "insert into outbox (tenant_id, kind, idempotency_key) values (%s, 'k', 'fix-01')",
    # row 05 (011). Its parents (a valid Silico job and row) are made in the same statement, so the tenant is the only
    # thing that can be wrong.
    "import_row_status": (
        "with j as (insert into import_jobs (tenant_id, uploaded_by_pod, uploaded_by_role, idempotency_key, board, file_name, file_sha256) "
        "          values ('silico', 'pod-a', 'r', gen_random_uuid()::text, 'topdev', 'f', 's') returning id), "
        "     r as (insert into import_rows (tenant_id, job_id, row_no, raw, status) "
        "           select 'silico', id, 1, '{}', 'needs_review' from j returning id, job_id) "
        "insert into import_row_status (row_id, tenant_id, pod_id, job_id, status) "
        "select id, %s, 'pod-a', job_id, 'fix_queued' from r"
    ),
    # row 09 (012). Parents with a valid tenant are made in the same statement, so the tenant is the only thing wrong.
    "shortlists": "insert into shortlists (tenant_id, pod_id, title) values (%s, 'pod-a', 't')",
    "shortlist_items": (
        "with s as (insert into shortlists (tenant_id, pod_id, title) values ('silico', 'pod-a', 't') returning id) "
        "insert into shortlist_items (tenant_id, pod_id, shortlist_id, candidate_id, position) "
        "select %s, 'pod-a', s.id, c.id, 1 from s, (select id from candidates where tenant_id = 'silico' limit 1) c"
    ),
    "guest_links": (
        "with s as (insert into shortlists (tenant_id, pod_id, title) values ('silico', 'pod-a', 't') returning id) "
        "insert into guest_links (tenant_id, pod_id, shortlist_id, token_sha256, reviewer_label, created_at, expires_at) "
        "select %s, 'pod-a', s.id, sha256(gen_random_uuid()::text::bytea), 'r', now(), now() + interval '72 hours' from s"
    ),
    "shortlist_decisions": (
        "with s as (insert into shortlists (tenant_id, pod_id, title) values ('silico', 'pod-a', 't') returning id), "
        "     i as (insert into shortlist_items (tenant_id, pod_id, shortlist_id, candidate_id, position) "
        "           select 'silico', 'pod-a', s.id, c.id, 1 from s, (select id from candidates where tenant_id = 'silico' limit 1) c "
        "           returning id, shortlist_id), "
        "     l as (insert into guest_links (tenant_id, pod_id, shortlist_id, token_sha256, reviewer_label, created_at, expires_at) "
        "           select 'silico', 'pod-a', s.id, sha256(gen_random_uuid()::text::bytea), 'r', now(), now() + interval '72 hours' from s "
        "           returning id) "
        "insert into shortlist_decisions (tenant_id, pod_id, link_id, item_id, decision, reason) "
        "select %s, 'pod-a', l.id, i.id, 'approve', 'good_match' from l, i"
    ),
    # row 10 (013). A decision's parent requisition has a valid tenant; the composite FK also refuses a mismatch.
    "requisitions": "insert into requisitions (tenant_id, pod_id, title, headcount, source, status) values (%s, 'cb-ta', 't', 1, 'app', 'open')",
    "requisition_decisions": (  # the parent: a Carbon Bank requisition made by the app (fixture below)
        "insert into requisition_decisions (tenant_id, pod_id, requisition_id, step, decision) "
        "select %s, 'cb-ta', id, 'branch', 'approve' from requisitions where title = 'guard parent' and tenant_id = 'carbon_bank'"
    ),
    # row 15 (015). A result's parent run (valid tenant) is made in the same statement; reservations are tenant data too (A11).
    "screening_runs": (
        "insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, model_code, prompt_version, candidates, started_by_role) "
        "select %s, 'cb-ta', id, array[gen_random_uuid()], array['crit'], 's', 'm', 'p', 1, 'recruiter' "
        "from requisitions where title = 'guard parent' and tenant_id = 'carbon_bank'"
    ),
    "screening_results": (
        "with r as (insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, model_code, prompt_version, candidates, started_by_role) "
        "           select 'carbon_bank', 'cb-ta', id, array[gen_random_uuid()], array['crit'], 's', 'm', 'p', 1, 'recruiter' "
        "           from requisitions where title = 'guard parent' and tenant_id = 'carbon_bank' returning id) "
        "insert into screening_results (run_id, tenant_id, pod_id, candidate_id) "
        "select r.id, %s, 'cb-ta', c.id from r, (select id from candidates where tenant_id = 'carbon_bank' limit 1) c"
    ),
    "scoring_cache": "insert into scoring_cache (tenant_id, cache_key, result, model_code, prompt_version) values (%s, 'k', '{}', 'm', 'p')",
    "scoring_reservations": "insert into scoring_reservations (tenant_id, worst_usd) values (%s, 0.001)",
    # row 16 (021): one row per tenant; an invalid tenant is refused by the FK whatever else is right.
    "tenant_ai_settings": "insert into tenant_ai_settings (tenant_id, switch_role) values (%s, 'hr_exec')",
    # row 17 (024): parent run and result (valid tenant) are made in the same statement, so only the disagreement's tenant is tested.
    "screening_disagreements": (
        "with r as (insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, model_code, prompt_version, candidates, started_by_role) "
        "           select 'carbon_bank', 'cb-ta', id, array[gen_random_uuid()], array['crit'], 's', 'm', 'p', 1, 'recruiter' "
        "           from requisitions where title = 'guard parent' and tenant_id = 'carbon_bank' returning id), "
        "     sr as (insert into screening_results (run_id, tenant_id, pod_id, candidate_id) "
        "            select r.id, 'carbon_bank', 'cb-ta', c.id from r, (select id from candidates where tenant_id = 'carbon_bank' limit 1) c "
        "            returning id, run_id, candidate_id) "
        "insert into screening_disagreements (result_id, run_id, tenant_id, pod_id, candidate_id, reason, disagreed_by_role) "
        "select sr.id, sr.run_id, %s, 'cb-ta', sr.candidate_id, 'other', 'recruiter' from sr"
    ),
    # row 11 (024): interview scheduling, blind scorecards, client feedback.
    "interviews": (
        "insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "select %s, 'cb-ta', id, 't' from candidates where tenant_id = 'carbon_bank' limit 1"
    ),
    "interview_panelists": (
        "with iv as (insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "            select 'carbon_bank', 'cb-ta', id, 't' from candidates where tenant_id = 'carbon_bank' limit 1 returning id) "
        "insert into interview_panelists (tenant_id, pod_id, interview_id, panelist_key) "
        "select %s, 'cb-ta', iv.id, 'panelist_1' from iv"
    ),
    "interview_slots": (
        "with iv as (insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "            select 'carbon_bank', 'cb-ta', id, 't' from candidates where tenant_id = 'carbon_bank' limit 1 returning id) "
        "insert into interview_slots (tenant_id, pod_id, interview_id, starts_at, ends_at) "
        "select %s, 'cb-ta', iv.id, now(), now() + interval '1 hour' from iv"
    ),
    "panelist_bookings": (
        "with iv as (insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "            select 'carbon_bank', 'cb-ta', id, 't' from candidates where tenant_id = 'carbon_bank' limit 1 returning id), "
        "     sl as (insert into interview_slots (tenant_id, pod_id, interview_id, starts_at, ends_at) "
        "            select 'carbon_bank', 'cb-ta', iv.id, now(), now() + interval '1 hour' from iv returning id, interview_id) "
        "insert into panelist_bookings (tenant_id, pod_id, interview_id, slot_id, panelist_key, during) "
        "select %s, 'cb-ta', sl.interview_id, sl.id, 'panelist_1', tstzrange(now(), now() + interval '1 hour', '[)') from sl"
    ),
    "interview_scorecards": (
        "with iv as (insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "            select 'carbon_bank', 'cb-ta', id, 't' from candidates where tenant_id = 'carbon_bank' limit 1 returning id), "
        "     ip as (insert into interview_panelists (tenant_id, pod_id, interview_id, panelist_key) "
        "            select 'carbon_bank', 'cb-ta', iv.id, 'panelist_1' from iv returning interview_id, panelist_key) "
        "insert into interview_scorecards (tenant_id, pod_id, interview_id, panelist_key, role_fit, problem_solving, communication, recommendation) "
        "select %s, 'cb-ta', ip.interview_id, ip.panelist_key, 4, 4, 4, 'yes' from ip"
    ),
    "interview_client_feedback": (
        "with s as (insert into shortlists (tenant_id, pod_id, title) values ('silico', 'pod-a', 't') returning id), "
        "     l as (insert into guest_links (tenant_id, pod_id, shortlist_id, token_sha256, reviewer_label, created_at, expires_at) "
        "           select 'silico', 'pod-a', s.id, sha256(gen_random_uuid()::text::bytea), 'r', now(), now() + interval '72 hours' from s returning id), "
        "     iv as (insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "            select 'silico', 'pod-a', id, 't' from candidates where tenant_id = 'silico' limit 1 returning id) "
        "insert into interview_client_feedback (tenant_id, pod_id, interview_id, link_id, role_fit, problem_solving, communication, recommendation) "
        "select %s, 'pod-a', iv.id, l.id, 4, 4, 4, 'yes' from iv, l"
    ),
    # row 12 (024): offers, immutable versions, append-only decisions.
    "offers": (
        "insert into offers (tenant_id, pod_id, candidate_id, template_code) "
        "select %s, 'cb-ta', id, 'cb_g6_engineer' from candidates where tenant_id = 'carbon_bank' limit 1"
    ),
    "offer_versions": (
        "with o as (insert into offers (tenant_id, pod_id, candidate_id, template_code) "
        "           select 'carbon_bank', 'cb-ta', id, 'cb_g6_engineer' from candidates where tenant_id = 'carbon_bank' limit 1 returning id) "
        "insert into offer_versions (tenant_id, pod_id, offer_id, version_no, template_code, role_title, grade, currency, "
        "base_salary, allowance, band_min, band_max, in_band, start_date, probation_days, notice_days, clauses) "
        "select %s, 'cb-ta', o.id, 1, 'cb_g6_engineer', 'Guard', 'G6', 'VND', 45000000, 0, 35000000, 55000000, true, '2027-02-01', 60, 30, 'c' from o"
    ),
    "offer_decisions": (
        "insert into offer_decisions (tenant_id, pod_id, offer_id, version_id, step, decision) "
        "select %s, 'cb-ta', offer_id, id, 'branch', 'approve' from offer_versions where role_title = 'guard parent offer' and tenant_id = 'carbon_bank'"
    ),
    # row 13 (024): pod-private job postings; parent requisition is open in carbon_bank so only tenant_id is wrong.
    "job_postings": (
        "with r as (insert into requisitions (tenant_id, pod_id, title, headcount, source, status) "
        "           values ('carbon_bank', 'cb-ta', 'post guard', 1, 'app', 'open') returning id) "
        "insert into job_postings (tenant_id, pod_id, requisition_id, channel, source_tag) "
        "select %s, 'cb-ta', r.id, 'itviec', 'req-grd00001-itviec' from r"
    ),
    # row 18 (036): pod-private soft-lock acknowledgements.
    "submittal_acknowledgements": (
        "insert into submittal_acknowledgements (tenant_id, pod_id, candidate_id, action, reason, other_pods) "
        "select %s, 'pod-a', id, 'log_contact', 'Guard test acknowledgement reason of twenty plus chars.', 1 "
        "from candidates where tenant_id = 'silico' limit 1"
    ),
    # row 19 (037): pod-private Band C/D HITL advance justifications.
    "screening_advances": (
        "with r as (insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, model_code, prompt_version, candidates, started_by_role) "
        "           select 'carbon_bank', 'cb-ta', id, array[gen_random_uuid()], array['crit'], 's', 'm', 'p', 1, 'recruiter' "
        "           from requisitions where title = 'guard parent' and tenant_id = 'carbon_bank' returning id), "
        "     sl as (insert into shortlists (tenant_id, pod_id, title) values ('carbon_bank', 'cb-ta', 'guard sl') returning id) "
        "insert into screening_advances (tenant_id, pod_id, run_id, candidate_id, shortlist_id, band, reason, actor_role) "
        "select %s, 'cb-ta', r.id, c.id, sl.id, 'D', 'Guard test advance justification over twenty characters.', 'recruiter' "
        "from r, sl, (select id from candidates where tenant_id = 'carbon_bank' limit 1) c"
    ),
}


@pytest.fixture(autouse=True)
def _a_requisition_made_by_the_app(seeded_db):
    """requisition_decisions' line needs a parent requisition whose requester isn't the superuser running the insert
    (the database refuses a requester's own decision, row 10). One made by pragmati_app, created if missing."""
    from conftest import app_dsn

    with psycopg.connect(app_dsn()) as conn:
        set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
        if conn.execute("select count(*) from requisitions where title = 'guard parent'").fetchone()[0] == 0:
            conn.execute("insert into requisitions (tenant_id, pod_id, title, headcount, source, status) "
                         "values ('carbon_bank', 'cb-ta', 'guard parent', 1, 'app', 'pending_approval')")
        if conn.execute("select count(*) from offer_versions where role_title = 'guard parent offer'").fetchone()[0] == 0:
            oid = conn.execute(
                "insert into offers (tenant_id, pod_id, candidate_id, template_code, status) "
                "select 'carbon_bank', 'cb-ta', id, 'cb_g6_engineer', 'withdrawn' from candidates "
                "where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' limit 1 returning id"
            ).fetchone()[0]
            conn.execute(
                "insert into offer_versions (tenant_id, pod_id, offer_id, version_no, template_code, role_title, grade, "
                "currency, base_salary, allowance, band_min, band_max, in_band, start_date, probation_days, notice_days, clauses) "
                "values ('carbon_bank', 'cb-ta', %s, 1, 'cb_g6_engineer', 'guard parent offer', 'G6', 'VND', "
                "45000000, 0, 35000000, 55000000, true, '2027-02-01', 60, 30, 'c')", (oid,)
            )


# Reference tables: they name what is valid (tenants, pods) rather than hold a tenant's data. No grants for the app
# roles, so no RLS and no INSERTS line; their tenant_id still has to be a foreign key to tenants.
# approval_steps (row 10, 013): which login role may decide which step for which tenant; no tenant data, read only by
# the approver roles, and the decision check compares it with the requisition's tenant, never with app.tenant_id.
REFERENCE_TABLES = {"pods", "approval_steps", "panelists", "offer_templates"}


def tables_with_tenant_id(conn):
    """Tenant-owned data tables: the ones with RLS policies."""
    return {
        t for (t,) in conn.execute(
            "select table_name from information_schema.columns "
            "where table_schema = 'public' and column_name = 'tenant_id'"
        )
    } - REFERENCE_TABLES


def test_the_insert_list_covers_every_tenant_table(admin_conn):
    assert set(INSERTS) == tables_with_tenant_id(admin_conn), "a new tenant table needs a line in INSERTS"


def test_every_tenant_id_column_has_a_foreign_key_to_tenants(admin_conn):
    with_fk = {
        t for (t,) in admin_conn.execute(
            "select conrelid::regclass::text from pg_constraint where contype = 'f' and confrelid = to_regclass('public.tenants')"
        )
    }
    assert with_fk == tables_with_tenant_id(admin_conn) | REFERENCE_TABLES


def test_tenants_table_matches_the_config(admin_conn):
    from app.config.tenants import TENANTS

    assert {t for (t,) in admin_conn.execute("select id from tenants")} == set(TENANTS), (
        "a new client needs a migration row in tenants as well as its entry in app/config/tenants.py"
    )


def test_every_tenant_policy_treats_an_empty_setting_as_unset(admin_conn):
    tenant_tables = tables_with_tenant_id(admin_conn)
    policies = admin_conn.execute("select tablename, policyname, qual, with_check from pg_policies where schemaname = 'public'").fetchall()
    assert {t for t, *_ in policies} == tenant_tables
    for table, name, qual, with_check in policies:
        for expression in (qual, with_check):
            if expression is None:
                continue
            assert "nullif(current_setting('app.tenant_id'" in expression.lower(), f"{table}.{name}: {expression}"
            assert "tenant_id = current_setting" not in expression, f"{table}.{name} compares the raw setting"


@pytest.mark.parametrize("tenant", ["", "nobody", None], ids=["empty", "unknown", "null"])
@pytest.mark.parametrize("table", sorted(INSERTS))
def test_the_database_refuses_a_row_without_a_valid_tenant_even_for_the_superuser(admin_conn, table, tenant):
    """The superuser skips RLS, so only the schema (foreign key, NOT NULL) can stop this."""
    try:
        with admin_conn.transaction():
            if table == "import_rows":  # its parent job, with a valid tenant, so the tenant is the only thing wrong
                admin_conn.execute(INSERTS["import_jobs"], ("silico",))
            with pytest.raises(REFUSED):
                with admin_conn.transaction():  # a savepoint, so the failed statement doesn't end the outer one
                    admin_conn.execute(INSERTS[table], (tenant,))
            raise Undo
    except Undo:
        pass


def conn_with_an_earlier_tenant(app_conn):
    """An app connection whose last transaction set the tenant: the state a reused connection is in."""
    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-a", "recruiter")
        app_conn.execute("select count(*) from candidates")
    assert app_conn.execute("select current_setting('app.tenant_id', true)").fetchone()[0] == "", (
        "the premise: after the transaction the setting reads '' on this connection"
    )
    return app_conn


def test_a_new_transaction_without_set_local_cannot_insert_into_events_outbox_or_candidates(app_conn, admin_conn):
    from app.core import outbox
    from app.core.events import emit

    conn = conn_with_an_earlier_tenant(app_conn)
    raw = "current_setting('app.tenant_id', true)"  # exactly what buggy code and policies used
    tries = {
        "emit()": lambda: emit(conn, "pool_search", "pytest", {"results": 1}),
        "enqueue()": lambda: outbox.enqueue(conn, "import.parse", "import:fix-01", {"job_id": "x"}),
        "events (SQL)": lambda: conn.execute(f"insert into events (tenant_id, event_name, ui_trigger, tenant_context) values ({raw}, 'x', 'x', '{{}}')"),
        "outbox (SQL)": lambda: conn.execute(f"insert into outbox (tenant_id, kind, idempotency_key) values ({raw}, 'k', 'fix-01-sql')"),
        "candidates (SQL)": lambda: conn.execute(f"insert into candidates (tenant_id, full_name) values ({raw}, 'Fix One')"),
    }
    outcomes = {name: attempt(conn, run) for name, run in tries.items()}
    assert outcomes == {name: "refused" for name in tries}
    for table in ("events", "outbox", "candidates"):  # and nothing was written behind our back
        assert admin_conn.execute(f"select count(*) from {table} where tenant_id = ''").fetchone()[0] == 0


def test_an_unknown_tenant_in_the_session_cannot_insert_either(app_conn):
    from app.core import outbox
    from app.core.events import emit

    def as_nobody(run):
        def go():
            set_persona(app_conn, "nobody", "pod-a", "recruiter")
            run()
        return go

    assert attempt(app_conn, as_nobody(lambda: emit(app_conn, "pool_search", "pytest", {"results": 1}))) == "refused"
    assert attempt(app_conn, as_nobody(lambda: outbox.enqueue(app_conn, "import.parse", "import:fix-01-b", {}))) == "refused"


def test_every_tenant_table_keeps_force_row_level_security_after_all_migrations(admin_conn):
    """Hoang, Dec 4 (after C-03-002): a backfill lifts FORCE RLS around its one statement and must put it back. After every
    migration has run, every tenant table has RLS enabled AND forced (so even the owner is filtered)."""
    tables = tables_with_tenant_id(admin_conn)
    flags = {
        name: (enabled, forced)
        for name, enabled, forced in admin_conn.execute(
            "select relname, relrowsecurity, relforcerowsecurity from pg_class "
            "where relnamespace = 'public'::regnamespace and relkind = 'r' and relname = any(%s)", (sorted(tables),)
        )
    }
    assert set(flags) == tables
    assert {t for t, f in flags.items() if f != (True, True)} == set(), flags
