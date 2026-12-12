"""FIX-01, pods: a blank, unknown or other-tenant pod can never be written; a blank pod setting is no pod.

Same quirk as the tenant: after a transaction that set app.pod_id with set_config(..., true), the setting reads back
as '' on that connection, and a policy comparing `pod_id = current_setting('app.pod_id', true)` accepted '' = ''.
Pod-private notes are the "notes don't leak" demo, so this hole matters.
"""

import psycopg
import pytest
from psycopg import errors

from conftest import Undo, attempt, set_persona

REFUSED = (errors.ForeignKeyViolation, errors.NotNullViolation, errors.CheckViolation, errors.InsufficientPrivilege)

# table -> (the pod column, an INSERT taking (tenant, pod))
POD_TABLES = {
    "pod_notes": ("pod_id", "insert into pod_notes (tenant_id, pod_id, body) values (%s, %s, 'b')"),
    "submittals": ("pod_id", "insert into submittals (tenant_id, candidate_id, pod_id) select %s, id, %s from candidates limit 1"),
    "hires": (
        "pod_id",  # row 03 (008): hires are pod-private
        "insert into hires (tenant_id, pod_id, candidate_id, start_date) select %s, %s, id, current_date from candidates limit 1",
    ),
    "import_jobs": (
        "uploaded_by_pod",
        "insert into import_jobs (tenant_id, uploaded_by_pod, uploaded_by_role, idempotency_key, board, file_name, file_sha256) "
        "values (%s, %s, 'r', 'k', 'topdev', 'f', 's')",
    ),
    "import_row_status": (
        "pod_id",  # row 05 (011): pod-private. Its parents (a valid Silico job and row) are made in the same statement.
        "with j as (insert into import_jobs (tenant_id, uploaded_by_pod, uploaded_by_role, idempotency_key, board, file_name, file_sha256) "
        "          values ('silico', 'pod-a', 'r', gen_random_uuid()::text, 'topdev', 'f', 's') returning id), "
        "     r as (insert into import_rows (tenant_id, job_id, row_no, raw, status) "
        "           select 'silico', id, 1, '{}', 'needs_review' from j returning id, job_id) "
        "insert into import_row_status (row_id, tenant_id, pod_id, job_id, status) "
        "select id, %s, %s, job_id, 'fix_queued' from r",
    ),
    # row 09 (012): all four tables are pod-private. Parents (valid Silico Pod A rows) are made in the same statement.
    "shortlists": ("pod_id", "insert into shortlists (tenant_id, pod_id, title) values (%s, %s, 't')"),
    "shortlist_items": (
        "pod_id",
        "with s as (insert into shortlists (tenant_id, pod_id, title) values ('silico', 'pod-a', 't') returning id) "
        "insert into shortlist_items (tenant_id, pod_id, shortlist_id, candidate_id, position) "
        "select %s, %s, s.id, c.id, 1 from s, (select id from candidates where tenant_id = 'silico' limit 1) c",
    ),
    "guest_links": (
        "pod_id",
        "with s as (insert into shortlists (tenant_id, pod_id, title) values ('silico', 'pod-a', 't') returning id) "
        "insert into guest_links (tenant_id, pod_id, shortlist_id, token_sha256, reviewer_label, created_at, expires_at) "
        "select %s, %s, s.id, sha256(gen_random_uuid()::text::bytea), 'r', now(), now() + interval '72 hours' from s",
    ),
    "shortlist_decisions": (
        "pod_id",
        "with s as (insert into shortlists (tenant_id, pod_id, title) values ('silico', 'pod-a', 't') returning id), "
        "     i as (insert into shortlist_items (tenant_id, pod_id, shortlist_id, candidate_id, position) "
        "           select 'silico', 'pod-a', s.id, c.id, 1 from s, (select id from candidates where tenant_id = 'silico' limit 1) c "
        "           returning id), "
        "     l as (insert into guest_links (tenant_id, pod_id, shortlist_id, token_sha256, reviewer_label, created_at, expires_at) "
        "           select 'silico', 'pod-a', s.id, sha256(gen_random_uuid()::text::bytea), 'r', now(), now() + interval '72 hours' from s "
        "           returning id) "
        "insert into shortlist_decisions (tenant_id, pod_id, link_id, item_id, decision, reason) "
        "select %s, %s, l.id, i.id, 'approve', 'good_match' from l, i",
    ),
    # row 10 (013): requisitions and their decisions are pod-private. The decision's parent is a valid Silico Pod A row.
    "requisitions": ("pod_id", "insert into requisitions (tenant_id, pod_id, title, headcount, source, status) values (%s, %s, 't', 1, 'app', 'open')"),
    "requisition_decisions": (
        "pod_id",  # the parent: a Silico Pod A requisition made by the app (fixture below)
        "insert into requisition_decisions (tenant_id, pod_id, requisition_id, step, decision) "
        "select %s, %s, id, 'branch', 'approve' from requisitions where title = 'guard parent' and pod_id = 'pod-a'",
    ),
    # row 15 (015): runs and results are pod-private. The parents (a Silico Pod A requisition and run) are valid.
    "screening_runs": (
        "pod_id",
        "insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, model_code, prompt_version, candidates, started_by_role) "
        "select %s, %s, id, array[gen_random_uuid()], array['crit'], 's', 'm', 'p', 1, 'recruiter' "
        "from requisitions where title = 'guard parent' and pod_id = 'pod-a'",
    ),
    "screening_results": (
        "pod_id",
        "with r as (insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, model_code, prompt_version, candidates, started_by_role) "
        "           select 'silico', 'pod-a', id, array[gen_random_uuid()], array['crit'], 's', 'm', 'p', 1, 'recruiter' "
        "           from requisitions where title = 'guard parent' and pod_id = 'pod-a' returning id) "
        "insert into screening_results (run_id, tenant_id, pod_id, candidate_id) "
        "select r.id, %s, %s, c.id from r, (select id from candidates where tenant_id = 'silico' limit 1) c",
    ),
    # row 17 (024): pod-private. Valid Silico Pod A run and result are made in the same statement.
    "screening_disagreements": (
        "pod_id",
        "with r as (insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, model_code, prompt_version, candidates, started_by_role) "
        "           select 'silico', 'pod-a', id, array[gen_random_uuid()], array['crit'], 's', 'm', 'p', 1, 'recruiter' "
        "           from requisitions where title = 'guard parent' and pod_id = 'pod-a' returning id), "
        "     sr as (insert into screening_results (run_id, tenant_id, pod_id, candidate_id) "
        "            select r.id, 'silico', 'pod-a', c.id from r, (select id from candidates where tenant_id = 'silico' limit 1) c "
        "            returning id, run_id, candidate_id) "
        "insert into screening_disagreements (result_id, run_id, tenant_id, pod_id, candidate_id, reason, disagreed_by_role) "
        "select sr.id, sr.run_id, %s, %s, sr.candidate_id, 'other', 'recruiter' from sr",
    ),
    # row 11 (024): all six interview tables are pod-private.
    "interviews": (
        "pod_id",
        "insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "select %s, %s, id, 't' from candidates where tenant_id = 'silico' limit 1",
    ),
    "interview_panelists": (
        "pod_id",
        "with p as (insert into panelists (tenant_id, panelist_key, db_role, display_label) "
        "           values ('silico', 'pod_guard_p', 'pod_guard_role', 'Guard') on conflict do nothing), "
        "     iv as (insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "            select 'silico', 'pod-a', id, 't' from candidates where tenant_id = 'silico' limit 1 returning id) "
        "insert into interview_panelists (tenant_id, pod_id, interview_id, panelist_key) "
        "select %s, %s, iv.id, 'pod_guard_p' from iv",
    ),
    "interview_slots": (
        "pod_id",
        "with iv as (insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "            select 'silico', 'pod-a', id, 't' from candidates where tenant_id = 'silico' limit 1 returning id) "
        "insert into interview_slots (tenant_id, pod_id, interview_id, starts_at, ends_at) "
        "select %s, %s, iv.id, now(), now() + interval '1 hour' from iv",
    ),
    "panelist_bookings": (
        "pod_id",
        "with p as (insert into panelists (tenant_id, panelist_key, db_role, display_label) "
        "           values ('silico', 'pod_guard_p', 'pod_guard_role', 'Guard') on conflict do nothing), "
        "     iv as (insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "            select 'silico', 'pod-a', id, 't' from candidates where tenant_id = 'silico' limit 1 returning id), "
        "     sl as (insert into interview_slots (tenant_id, pod_id, interview_id, starts_at, ends_at) "
        "            select 'silico', 'pod-a', iv.id, now(), now() + interval '1 hour' from iv returning id, interview_id) "
        "insert into panelist_bookings (tenant_id, pod_id, interview_id, slot_id, panelist_key, during) "
        "select %s, %s, sl.interview_id, sl.id, 'pod_guard_p', tstzrange(now(), now() + interval '1 hour', '[)') from sl",
    ),
    "interview_scorecards": (
        "pod_id",
        "with p as (insert into panelists (tenant_id, panelist_key, db_role, display_label) "
        "           values ('silico', 'pod_guard_p', 'pod_guard_role', 'Guard') on conflict do nothing), "
        "     iv as (insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "            select 'silico', 'pod-a', id, 't' from candidates where tenant_id = 'silico' limit 1 returning id), "
        "     ip as (insert into interview_panelists (tenant_id, pod_id, interview_id, panelist_key) "
        "            select 'silico', 'pod-a', iv.id, 'pod_guard_p' from iv returning interview_id, panelist_key) "
        "insert into interview_scorecards (tenant_id, pod_id, interview_id, panelist_key, role_fit, problem_solving, communication, recommendation) "
        "select %s, %s, ip.interview_id, ip.panelist_key, 4, 4, 4, 'yes' from ip",
    ),
    "interview_client_feedback": (
        "pod_id",
        "with s as (insert into shortlists (tenant_id, pod_id, title) values ('silico', 'pod-a', 't') returning id), "
        "     l as (insert into guest_links (tenant_id, pod_id, shortlist_id, token_sha256, reviewer_label, created_at, expires_at) "
        "           select 'silico', 'pod-a', s.id, sha256(gen_random_uuid()::text::bytea), 'r', now(), now() + interval '72 hours' from s returning id), "
        "     iv as (insert into interviews (tenant_id, pod_id, candidate_id, title) "
        "            select 'silico', 'pod-a', id, 't' from candidates where tenant_id = 'silico' limit 1 returning id) "
        "insert into interview_client_feedback (tenant_id, pod_id, interview_id, link_id, role_fit, problem_solving, communication, recommendation) "
        "select %s, %s, iv.id, l.id, 4, 4, 4, 'yes' from iv, l",
    ),
    # row 12 (024): offers, versions, decisions are pod-private.
    "offers": (
        "pod_id",
        "insert into offers (tenant_id, pod_id, candidate_id, template_code, status) "
        "select %s, %s, id, 'si_contractor', 'withdrawn' from candidates where tenant_id = 'silico' limit 1",
    ),
    "offer_versions": (
        "pod_id",
        "with o as (insert into offers (tenant_id, pod_id, candidate_id, template_code, status) "
        "           select 'silico', 'pod-a', id, 'si_contractor', 'withdrawn' from candidates where tenant_id = 'silico' limit 1 returning id) "
        "insert into offer_versions (tenant_id, pod_id, offer_id, version_no, template_code, role_title, grade, currency, "
        "base_salary, allowance, band_min, band_max, in_band, start_date, probation_days, notice_days, clauses) "
        "select %s, %s, o.id, 1, 'si_contractor', 'Guard', 'L2', 'USD', 4000, 0, 2500, 5500, true, '2027-02-01', 30, 30, 'c' from o",
    ),
    "offer_decisions": (
        "pod_id",
        "insert into offer_decisions (tenant_id, pod_id, offer_id, version_id, step, decision) "
        "select %s, %s, offer_id, id, 'branch', 'approve' from offer_versions where role_title = 'guard parent offer' and pod_id = 'pod-a'",
    ),
    # row 13 (024): pod-private job postings; parent requisition is open in silico pod-a.
    "job_postings": (
        "pod_id",
        "with r as (insert into requisitions (tenant_id, pod_id, title, headcount, source, status) "
        "           values ('silico', 'pod-a', 'post guard', 1, 'app', 'open') returning id) "
        "insert into job_postings (tenant_id, pod_id, requisition_id, channel, source_tag) "
        "select %s, %s, r.id, 'linkedin', 'req-grd00002-linkedin' from r",
    ),
    # row 18 (036): pod-private soft-lock acknowledgements.
    "submittal_acknowledgements": (
        "pod_id",
        "insert into submittal_acknowledgements (tenant_id, pod_id, candidate_id, action, reason, other_pods) "
        "select %s, %s, id, 'log_contact', 'Guard test acknowledgement reason of twenty plus chars.', 1 "
        "from candidates where tenant_id = 'silico' limit 1",
    ),
    # row 19 (037): pod-private Band C/D HITL advance justifications.
    "screening_advances": (
        "pod_id",
        "with r as (insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, model_code, prompt_version, candidates, started_by_role) "
        "           select 'silico', 'pod-a', id, array[gen_random_uuid()], array['crit'], 's', 'm', 'p', 1, 'recruiter' "
        "           from requisitions where title = 'guard parent' and pod_id = 'pod-a' returning id), "
        "     sl as (insert into shortlists (tenant_id, pod_id, title) values ('silico', 'pod-a', 'guard sl') returning id) "
        "insert into screening_advances (tenant_id, pod_id, run_id, candidate_id, shortlist_id, band, reason, actor_role) "
        "select %s, %s, r.id, c.id, sl.id, 'D', 'Guard test advance justification over twenty characters.', 'recruiter' "
        "from r, sl, (select id from candidates where tenant_id = 'silico' limit 1) c",
    ),
}


@pytest.fixture(autouse=True)
def _a_requisition_made_by_the_app(seeded_db):
    """requisition_decisions' line needs a parent requisition whose requester isn't the superuser running the insert
    (the database refuses a requester's own decision, row 10). One made by pragmati_app, created if missing."""
    from conftest import app_dsn

    with psycopg.connect(app_dsn()) as conn:
        set_persona(conn, "silico", "pod-a", "recruiter")
        if conn.execute("select count(*) from requisitions where title = 'guard parent'").fetchone()[0] == 0:
            conn.execute("insert into requisitions (tenant_id, pod_id, title, headcount, source, status) "
                         "values ('silico', 'pod-a', 'guard parent', 1, 'app', 'pending_approval')")
        if conn.execute("select count(*) from offer_versions where role_title = 'guard parent offer'").fetchone()[0] == 0:
            oid = conn.execute(
                "insert into offers (tenant_id, pod_id, candidate_id, template_code, status) "
                "select 'silico', 'pod-a', id, 'si_contractor', 'withdrawn' from candidates "
                "where tenant_id = 'silico' and confidentiality_tier = 'standard' limit 1 returning id"
            ).fetchone()[0]
            conn.execute(
                "insert into offer_versions (tenant_id, pod_id, offer_id, version_no, template_code, role_title, grade, "
                "currency, base_salary, allowance, band_min, band_max, in_band, start_date, probation_days, notice_days, clauses) "
                "values ('silico', 'pod-a', %s, 1, 'si_contractor', 'guard parent offer', 'L2', 'USD', "
                "4000, 0, 2500, 5500, true, '2027-02-01', 30, 30, 'c')", (oid,)
            )


def test_the_insert_list_covers_every_pod_column(admin_conn):
    columns = {
        (t, c) for t, c in admin_conn.execute(
            "select table_name, column_name from information_schema.columns "
            "where table_schema = 'public' and table_name <> 'pods' and column_name in ('pod_id', 'uploaded_by_pod') "
            # sim_* tables belong to the simulated outside systems (sim_role only): the Bench ERP's log keeps the pod it
            # was sent as plain data and can't reference the ATS's pods table (row 03).
            "and table_name not like 'sim\\_%%'"
        )
    }
    assert columns == {(t, col) for t, (col, _) in POD_TABLES.items()}, "a new pod column needs a line in POD_TABLES"


def test_every_pod_column_has_a_composite_foreign_key_to_pods(admin_conn):
    found = set()
    for table, keys in admin_conn.execute(
        "select conrelid::regclass::text, "
        "(select array_agg(a.attname order by k.ord) from unnest(conkey) with ordinality k(attnum, ord) "
        "   join pg_attribute a on a.attrelid = conrelid and a.attnum = k.attnum) "
        "from pg_constraint where contype = 'f' and confrelid = to_regclass('public.pods')"
    ):
        found.add((table, tuple(keys)))
    assert found == {(t, ("tenant_id", col)) for t, (col, _) in POD_TABLES.items()}


def test_pods_table_matches_the_config(admin_conn):
    from app.config.tenants import TENANTS

    expected = {(tenant, pod) for tenant, cfg in TENANTS.items() for pod in cfg["pods"]}
    assert set(admin_conn.execute("select tenant_id, pod_id from pods").fetchall()) == expected, (
        "a new pod needs a migration row in pods as well as its entry in app/config/tenants.py"
    )


def test_every_pod_policy_treats_an_empty_setting_as_unset(admin_conn):
    pod_policies = [
        (t, n, e) for t, n, q, w in admin_conn.execute(
            "select tablename, policyname, qual, with_check from pg_policies where schemaname = 'public'"
        ) for e in (q, w) if e and "app.pod_id" in e
    ]
    assert pod_policies, "pod_notes has a pod policy"
    for table, name, expression in pod_policies:
        assert "nullif(current_setting('app.pod_id'" in expression.lower(), f"{table}.{name}: {expression}"
        assert "pod_id = current_setting" not in expression, f"{table}.{name} compares the raw setting"


CASES = [
    ("silico", "", "blank"),
    ("silico", "pod-z", "unknown"),
    ("silico", "cb-ta", "other_tenants_pod"),
    ("carbon_bank", "pod-a", "other_tenants_pod_cb"),
    ("silico", None, "null"),
]


@pytest.mark.parametrize("tenant, pod", [(t, p) for t, p, _ in CASES], ids=[i for _, _, i in CASES])
@pytest.mark.parametrize("table", sorted(POD_TABLES))
def test_the_database_refuses_a_blank_unknown_or_other_tenants_pod_even_for_the_superuser(admin_conn, table, tenant, pod):
    """The superuser skips RLS, so only the schema (the composite foreign key, NOT NULL) can stop this."""
    insert = POD_TABLES[table][1]
    assert attempt(admin_conn, lambda: admin_conn.execute(insert, ("silico", "pod-a"))) == "inserted", "control: a valid pod works"
    try:
        with admin_conn.transaction():
            with pytest.raises(REFUSED):
                with admin_conn.transaction():
                    admin_conn.execute(insert, (tenant, pod))
            raise Undo
    except Undo:
        pass


def conn_with_an_earlier_pod(app_conn):
    """An app connection whose last transaction set tenant and pod: the state a reused connection is in."""
    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-a", "recruiter")
        app_conn.execute("select count(*) from pod_notes")
    assert app_conn.execute("select current_setting('app.pod_id', true)").fetchone()[0] == "", (
        "the premise: after the transaction the pod setting reads '' on this connection"
    )
    return app_conn


def test_a_reused_connection_that_forgot_the_pod_cannot_file_a_blank_pod_note(app_conn, admin_conn):
    conn = conn_with_an_earlier_pod(app_conn)
    raw = "current_setting('app.pod_id', true)"  # exactly what the old policy compared against

    def tenant_only():
        conn.execute("select set_config('app.tenant_id', 'silico', true)")  # the tenant is set, the pod is not

    tries = {
        "pod_notes": f"insert into pod_notes (tenant_id, pod_id, body) values (current_setting('app.tenant_id', true), {raw}, 'blank pod')",
        "submittals": f"insert into submittals (tenant_id, candidate_id, pod_id) select current_setting('app.tenant_id', true), id, {raw} from candidates limit 1",
        "import_jobs": f"insert into import_jobs (tenant_id, uploaded_by_pod, uploaded_by_role, idempotency_key, board, file_name, file_sha256) "
                       f"values (current_setting('app.tenant_id', true), {raw}, 'r', 'k', 'topdev', 'f', 's')",
    }
    outcomes = {name: attempt(conn, lambda sql=sql: (tenant_only(), conn.execute(sql))) for name, sql in tries.items()}
    assert outcomes == {name: "refused" for name in tries}
    assert admin_conn.execute("select count(*) from pod_notes where pod_id = ''").fetchone()[0] == 0


def test_a_note_cannot_be_filed_under_another_pod_or_another_tenants_pod(app_conn):
    def file_note(tenant, my_pod, note_pod):
        def run():
            set_persona(app_conn, tenant, my_pod, "recruiter")
            app_conn.execute("insert into pod_notes (tenant_id, pod_id, body) values (%s, %s, 'x')", (tenant, note_pod))
        return attempt(app_conn, run)

    assert file_note("silico", "pod-a", "pod-a") == "inserted", "control: your own pod works"
    assert file_note("silico", "pod-b", "pod-a") == "refused", "another pod of the same tenant"
    assert file_note("carbon_bank", "cb-ta", "pod-a") == "refused", "another tenant's pod"
    assert file_note("silico", "cb-ta", "cb-ta") == "refused", "a pod that belongs to the other tenant, even as your own"
