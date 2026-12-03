"""Acceptance tests for SPEC-00, database side: roles, RLS, simulator boundary, seed."""

import re

import psycopg
import pytest
from psycopg import errors

from conftest import set_persona

TENANT_TABLES = [
    "branches",
    "candidates",
    "candidate_sources",
    "pod_notes",
    "submittals",
    "hires",
    "events",
]
SIM_TABLES = ["sim_peoplecore_workers", "sim_bench_engineers", "sim_settings"]
SEEDED_TABLES = TENANT_TABLES + SIM_TABLES


def table_counts(conn):
    return {t: conn.execute(f"select count(*) from {t}").fetchone()[0] for t in SEEDED_TABLES}


# AC-00-03 ----------------------------------------------------------------------


@pytest.mark.parametrize("role", ["pragmati_app", "sim_role"])
def test_roles_are_not_super_and_cannot_bypass_rls(admin_conn, role):
    row = admin_conn.execute(
        "select rolsuper, rolbypassrls from pg_roles where rolname = %s", (role,)
    ).fetchone()
    assert row is not None, f"role {role} missing"
    assert row == (False, False)


@pytest.mark.parametrize("role", ["pragmati_app", "sim_role"])
def test_roles_own_no_tables(admin_conn, role):
    owned = admin_conn.execute(
        "select tablename from pg_tables where schemaname = 'public' and tableowner = %s",
        (role,),
    ).fetchall()
    assert owned == []


@pytest.mark.parametrize("table", TENANT_TABLES)
def test_roles_rls_enabled_and_forced(admin_conn, table):
    row = admin_conn.execute(
        "select relrowsecurity, relforcerowsecurity from pg_class "
        "where relname = %s and relnamespace = 'public'::regnamespace",
        (table,),
    ).fetchone()
    assert row == (True, True), f"{table}: RLS must be enabled AND forced"


# AC-00-04 ----------------------------------------------------------------------


@pytest.mark.parametrize("table", ["candidates", "pod_notes", "hires", "events"])
def test_fail_closed_without_settings(app_conn, table):
    assert app_conn.execute(f"select count(*) from {table}").fetchone()[0] == 0


def test_fail_closed_after_local_settings_end(app_conn):
    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-a", "recruiter")
        assert app_conn.execute("select count(*) from candidates").fetchone()[0] > 0
    # set_config(..., true) ends with the transaction; the GUC is now '' and matches nothing.
    assert app_conn.execute("select count(*) from candidates").fetchone()[0] == 0
    assert app_conn.execute("select count(*) from pod_notes").fetchone()[0] == 0


# AC-00-17 ----------------------------------------------------------------------


@pytest.mark.parametrize("table", SIM_TABLES)
def test_sim_boundary_app_cannot_read_sim_tables(app_conn, table):
    with pytest.raises(errors.InsufficientPrivilege):
        app_conn.execute(f"select * from {table}")


@pytest.mark.parametrize("table", ["candidates", "pod_notes", "hires", "events"])
def test_sim_boundary_sim_cannot_read_ats_tables(sim_conn, table):
    with pytest.raises(errors.InsufficientPrivilege):
        sim_conn.execute(f"select * from {table}")


def test_sim_boundary_sim_can_read_its_own_tables(sim_conn):
    assert sim_conn.execute("select count(*) from sim_peoplecore_workers").fetchone()[0] == 30


# AC-00-02 ----------------------------------------------------------------------


def test_seed_plain_run_keeps_data(admin_conn):
    from app import seed

    before = table_counts(admin_conn)
    admin_conn.execute("insert into sim_settings (key, value) values ('test_marker', '1')")
    admin_conn.commit()
    seed.run(reset=False)  # what the init service does on every start
    after = table_counts(admin_conn)
    assert after["sim_settings"] == before["sim_settings"] + 1, "plain seed must not wipe data"
    admin_conn.execute("delete from sim_settings where key = 'test_marker'")
    admin_conn.commit()


def test_seed_reset_is_repeatable(admin_conn):
    from app import seed

    seed.run(reset=True)
    first = table_counts(admin_conn)
    seed.run(reset=True)
    assert table_counts(admin_conn) == first


# AC-00-13 (storage side) -------------------------------------------------------


def test_seed_contacts_readable_and_normalized(admin_conn):
    from app.core.identity import normalize_email, normalize_phone_vn

    rows = admin_conn.execute("select email, phone, email_norm, phone_norm from candidates").fetchall()
    assert rows
    for email, phone, email_norm, phone_norm in rows:
        assert email and phone, "every seeded candidate has a readable email and phone"
        assert email_norm == normalize_email(email)
        assert phone_norm == normalize_phone_vn(phone)
        assert re.fullmatch(r"\+84\d{9}", phone_norm)
    cols = {
        r[0]
        for r in admin_conn.execute(
            "select column_name from information_schema.columns where table_name = 'candidates'"
        )
    }
    assert not any("hash" in c for c in cols)
    indexes = {
        r[0]
        for r in admin_conn.execute(
            "select indexdef from pg_indexes where tablename = 'candidates' and indexdef like 'CREATE UNIQUE%%'"
        )
    }
    assert any("(tenant_id, email_norm)" in d for d in indexes)
    assert any("(tenant_id, phone_norm)" in d for d in indexes)
    # CVs carry no contacts, so nothing outside the contact columns can leak them.
    assert admin_conn.execute(
        "select count(*) from candidates where cv_text like '%%@%%' or cv_text like '%%+84%%'"
    ).fetchone()[0] == 0


# AC-00-14 (database side) ------------------------------------------------------


def _one(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


def test_seed_carbon_bank(admin_conn):
    c = admin_conn
    assert _one(c, "select count(*) from branches where tenant_id = 'carbon_bank'") == 42
    assert _one(c, "select count(*) from candidates where tenant_id = 'carbon_bank'") == 16
    assert (
        _one(
            c,
            "select count(*) from candidates where tenant_id = 'carbon_bank' "
            "and confidentiality_tier = 'exec_band_L9'",
        )
        == 1
    )
    hires = c.execute(
        "select national_id, status from hires where tenant_id = 'carbon_bank'"
    ).fetchall()
    assert len(hires) == 3
    assert all(status == "accepted" for _, status in hires)
    malformed = [nid for nid, _ in hires if not re.fullmatch(r"\d{12}", nid)]
    assert len(malformed) == 1 and len(malformed[0]) == 11
    assert all(nid.startswith("999") for nid, _ in hires)
    assert _one(c, "select count(*) from sim_peoplecore_workers") == 30
    assert (
        _one(c, "select count(*) from sim_peoplecore_workers where national_id not like '999%%'")
        == 0
    )
    assert (
        _one(c, "select value #>> '{}' from sim_settings where key = 'payroll_lock_override'")
        == "auto"
    )


def test_seed_carbon_bank_overlaps_fixtures(admin_conn):
    """5 of the 15 already-pooled Carbon Bank candidates also appear in the board exports."""
    from app.core.identity import normalize_email, normalize_phone_vn
    from test_fixtures import load_all_rows

    emails = {normalize_email(r["email"]) for r in load_all_rows()} - {None}
    phones = {normalize_phone_vn(r["phone"]) for r in load_all_rows()} - {None}
    pooled = admin_conn.execute(
        "select email_norm, phone_norm from candidates "
        "where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard'"
    ).fetchall()
    assert len(pooled) == 15
    overlap = [1 for e, p in pooled if e in emails or p in phones]
    assert len(overlap) == 5


def test_seed_silico(admin_conn):
    c = admin_conn
    assert _one(c, "select count(*) from candidates where tenant_id = 'silico'") == 40
    assert _one(c, "select count(*) from sim_bench_engineers") == 40
    rolloffs = c.execute(
        "select seniority, skills from sim_bench_engineers where rolloff_date is not null"
    ).fetchall()
    assert len(rolloffs) == 5
    senior_go = [r for r in rolloffs if r[0] == "senior" and "Go" in r[1]]
    assert len(senior_go) == 1, "exactly one Senior Go engineer can roll off"
    # Before the roll-off, nobody available is a Senior Go engineer: clinic task 3 has one answer.
    assert (
        _one(
            c,
            "select count(*) from candidates where tenant_id = 'silico' "
            "and availability = 'available' and seniority = 'senior' and 'Go' = any(skills)",
        )
        == 0
    )
    # Every engineer is linked to their Bench ERP record.
    assert (
        _one(c, "select count(*) from candidate_sources where tenant_id = 'silico' and board = 'bench_erp'")
        == 40
    )
    collision = c.execute(
        "select candidate_id from submittals where status = 'active' "
        "group by candidate_id having count(distinct pod_id) >= 2"
    ).fetchall()
    assert len(collision) == 1


def test_seed_one_confidential_note_per_pod(admin_conn):
    rows = admin_conn.execute(
        "select tenant_id, pod_id, count(*), min(body) from pod_notes group by tenant_id, pod_id"
    ).fetchall()
    pods = {(t, p): (n, body) for t, p, n, body in rows}
    assert set(pods) == {
        ("carbon_bank", "cb-ta"),
        ("silico", "pod-a"),
        ("silico", "pod-b"),
        ("silico", "pod-c"),
    }
    for (n, body) in pods.values():
        assert n == 1
        assert body.startswith("CONFIDENTIAL")
