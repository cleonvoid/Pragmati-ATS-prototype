"""C-03-004b: pragmati_integration, the DB role POST /v1/erp/events connects as (migration 009).

It may read and insert outbox rows, update only the columns a Resend resets, and insert events. Everything else is
refused by the database itself, not just filtered by RLS. The route's own behaviour over real HTTP (accepted, duplicate,
requeued, 409) is in test_erp_events_inbound.py.
"""

import re
from pathlib import Path

import psycopg
import pytest
from psycopg import errors

from conftest import _dsn

ROOT = Path(__file__).resolve().parents[1]


def integration_conn(tenant_id: str = "silico"):
    """A connection as pragmati_integration, in a transaction with the tenant set as integration_tx sets it."""
    import os

    conn = psycopg.connect(_dsn("pragmati_integration", os.environ["INTEGRATION_DB_PASSWORD"]))
    conn.execute("select set_config('app.tenant_id', %s, true)", (tenant_id,))
    conn.execute("select set_config('app.pod_id', '', true)")
    conn.execute("select set_config('app.role', 'integration', true)")
    return conn


def refused(sql: str, params=()) -> bool:
    """True if the database refuses the statement for lack of a GRANT ("permission denied for table/column ...").
    An RLS refusal has the same SQLSTATE (42501) but another message; it does not count here, so a test can't pass
    because RLS happened to block a row the role was in fact granted."""
    with integration_conn() as conn:
        try:
            conn.execute(sql, params)
        except errors.InsufficientPrivilege as exc:
            return (exc.diag.message_primary or "").startswith("permission denied for")
    return False


FORBIDDEN_TABLES = ["candidates", "submittals", "hires", "pod_notes",
                    "candidate_sources", "import_jobs", "import_rows", "branches",
                    "sim_bench_engineers", "sim_peoplecore_workers", "sim_settings", "sim_webhook_log"]


@pytest.mark.parametrize("table", FORBIDDEN_TABLES)
def test_integration_role_cannot_select_from(seeded_db, table):
    assert refused(f"select 1 from {table} limit 1")


@pytest.mark.parametrize("table", FORBIDDEN_TABLES)
def test_integration_role_cannot_insert_into(seeded_db, table):
    assert refused(f"insert into {table} default values")


@pytest.mark.parametrize("table", ["candidates", "submittals", "hires", "pod_notes"])
def test_integration_role_cannot_update_or_delete(seeded_db, table):
    assert refused(f"update {table} set tenant_id = tenant_id")
    assert refused(f"delete from {table}")


def test_integration_role_cannot_read_events_beyond_their_id(seeded_db):
    assert refused("select properties from events limit 1")
    assert refused("select tenant_context from events limit 1")
    assert refused("delete from events")


def test_integration_role_updates_only_the_outbox_columns_a_resend_resets(seeded_db):
    assert refused("update outbox set payload = '{}'::jsonb")
    assert refused("update outbox set kind = 'hire.handoff'")
    assert refused("update outbox set idempotency_key = 'x'")
    assert refused("delete from outbox")
    with integration_conn() as conn:  # allowed (and RLS-scoped to the tenant); rolled back when the block ends
        conn.execute("update outbox set status = status, attempts = attempts, last_error = last_error, "
                     "next_try_at = next_try_at, updated_at = updated_at")
        conn.rollback()


def test_integration_role_is_what_integration_tx_connects_as(seeded_db):
    from app.db.session import integration_tx

    with integration_tx("silico") as conn:
        assert conn.execute("select current_user, current_setting('app.role')").fetchone() == ("pragmati_integration", "integration")


def test_integration_role_is_not_privileged(admin_conn):
    row = admin_conn.execute(
        "select rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolcanlogin from pg_roles where rolname = 'pragmati_integration'"
    ).fetchone()
    assert row == (False, False, False, False, True)
    assert admin_conn.execute(
        "select count(*) from pg_tables where tableowner = 'pragmati_integration'").fetchone()[0] == 0


def test_integration_role_grants_are_exactly_these(admin_conn):
    """Table grants and column grants, as the catalog holds them. A new grant fails this test until it is listed here."""
    tables = admin_conn.execute(
        "select table_name, privilege_type from information_schema.role_table_grants "
        "where grantee = 'pragmati_integration' order by 1, 2").fetchall()
    assert tables == [("events", "INSERT"), ("outbox", "INSERT"), ("outbox", "SELECT")]
    columns = admin_conn.execute(
        "select table_name, column_name, privilege_type from information_schema.column_privileges "
        "where grantee = 'pragmati_integration' and (table_name, privilege_type) not in "
        "(('outbox', 'SELECT'), ('outbox', 'INSERT'), ('events', 'INSERT')) order by 1, 2, 3").fetchall()
    assert columns == [("events", "id", "SELECT")] + [
        ("outbox", c, "UPDATE") for c in sorted(["attempts", "last_error", "next_try_at", "status", "updated_at"])]


def test_only_the_erp_events_route_uses_the_integration_role():
    """integration_tx / integration_dsn appear only where they are defined and in app/adapters/inbound/erp_events.py."""
    users = set()
    for path in (ROOT / "app").rglob("*.py"):
        if re.search(r"\bintegration_(tx|dsn)\b", path.read_text(encoding="utf-8")):
            users.add(path.relative_to(ROOT).as_posix())
    assert users == {"app/settings.py", "app/db/session.py", "app/adapters/inbound/erp_events.py"}


# Migration 010: in the outbox, only roll-off rows ------------------------------------------------------------------


def dead_handoff_row(admin_conn, tenant_id: str = "silico") -> tuple[str, str]:
    """A dead hire.handoff outbox row in the tenant, written as the DB admin. Returns (id, idempotency_key)."""
    import uuid

    key = f"handoff:{uuid.uuid4()}:1"
    row = admin_conn.execute(
        "insert into outbox (tenant_id, kind, idempotency_key, payload, status, attempts, last_error) "
        "values (%s, 'hire.handoff', %s, %s, 'dead', 3, 'timeout') returning id::text",
        (tenant_id, key, '{"hire_id": "00000000-0000-4000-8000-000000000000"}'),
    ).fetchone()
    return row[0], key


def test_integration_role_cannot_see_or_requeue_a_dead_handoff_row_in_its_own_tenant(fresh_db, admin_conn):
    from app.core import availability, outbox

    outbox_id, key = dead_handoff_row(admin_conn)
    with integration_conn() as conn:
        assert conn.execute("select count(*) from outbox where kind <> 'availability.released'").fetchone()[0] == 0
        assert conn.execute("select 1 from outbox where id = %s", (outbox_id,)).fetchone() is None
        assert conn.execute("select 1 from outbox where id = %s for update", (outbox_id,)).fetchone() is None
        assert outbox.reset(conn, outbox_id) is False  # the requeue finds no row
        assert conn.execute("update outbox set status = 'pending' where id = %s", (outbox_id,)).rowcount == 0
        # The route's own path with that key: enqueue conflicts, the dead check sees nothing → duplicate, nothing changes.
        payload = {"source": "bench_erp", "external_ref": "ERP-ENG-111", "release_date": "2026-12-10"}
        assert availability.receive(conn, key, payload) == availability.DUPLICATE
        conn.commit()
    row = admin_conn.execute("select status, attempts, last_error, kind from outbox where id = %s", (outbox_id,)).fetchone()
    assert row == ("dead", 3, "timeout", "hire.handoff")
    assert admin_conn.execute("select count(*) from events where event_name = 'rolloff_requeued'").fetchone()[0] == 0


def test_integration_role_cannot_insert_another_kind(fresh_db):
    with integration_conn() as conn:
        with pytest.raises(errors.InsufficientPrivilege) as exc:
            conn.execute("insert into outbox (tenant_id, kind, idempotency_key) values ('silico', 'hire.handoff', 'handoff:x:1')")
        assert "row-level security" in exc.value.diag.message_primary


def test_integration_role_still_sees_and_requeues_its_own_dead_roll_off(fresh_db, admin_conn):
    """The restriction leaves the roll-off path whole: enqueue, the dead check, the requeue (over real HTTP:
    test_erp_events_inbound.py's Resend tests)."""
    from app.core import availability

    payload = {"source": "bench_erp", "external_ref": "ERP-ENG-111", "release_date": "2026-12-10"}
    with integration_conn() as conn:
        assert availability.receive(conn, "erp-event:test-010", payload) == availability.ACCEPTED
        conn.commit()
    admin_conn.execute("update outbox set status = 'dead', attempts = 3 where idempotency_key = 'erp-event:test-010'")
    with integration_conn() as conn:
        assert availability.receive(conn, "erp-event:test-010", payload) == availability.REQUEUED
        conn.commit()
    assert admin_conn.execute(
        "select status, attempts from outbox where idempotency_key = 'erp-event:test-010'").fetchone() == ("pending", 0)


def test_the_kind_restriction_applies_to_pragmati_integration_only(admin_conn):
    roles = admin_conn.execute(
        # 010's integration_rolloffs_only, replaced in 013 (row 10) by one that also allows seat events
        "select permissive, roles from pg_policies where tablename = 'outbox' and policyname = 'integration_own_kinds_only'"
    ).fetchone()
    assert roles == ("RESTRICTIVE", ["pragmati_integration"])
