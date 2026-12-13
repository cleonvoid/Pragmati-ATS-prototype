"""SPEC-14 AC-14-01 (B-11): `events` is append-only for the app and worker roles, in the database.

The grants of every role on `events` match a fixed list, so a later migration can't quietly give one back.
"""

import pytest
from psycopg import errors

import psycopg
from conftest import admin_dsn, app_dsn, set_persona, worker_dsn

# role -> the privileges it holds on events (SPEC-14 FR-14-01; 009 for the integration role, 018 for the eraser).
EXPECTED_GRANTS = {
    "pragmati_app": {"INSERT", "SELECT"},
    "pragmati_worker": {"INSERT", "SELECT"},
    "pragmati_eraser": {"INSERT"},
}


def _refused(dsn: str, tenant: str, role: str, statement: str) -> bool:
    with psycopg.connect(dsn) as conn:
        set_persona(conn, tenant, "", role)
        try:
            conn.execute(statement)
        except errors.InsufficientPrivilege as exc:
            return (exc.diag.message_primary or "").startswith("permission denied for")
    return False


@pytest.mark.parametrize("who", ["app", "worker"])
@pytest.mark.parametrize("statement", ["update events set ui_trigger = ui_trigger", "delete from events"])
def test_events_update_and_delete_are_refused(seeded_db, who, statement):
    dsn, role = (app_dsn(), "hr_exec") if who == "app" else (worker_dsn(), "system")
    assert _refused(dsn, "silico", role, statement), f"pragmati_{who} may still run: {statement}"


def test_events_grants_per_role_match_the_fixed_list(seeded_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        rows = conn.execute(
            "select grantee, privilege_type from information_schema.role_table_grants "
            "where table_schema = 'public' and table_name = 'events' and grantee like 'pragmati\\_%%'"
        ).fetchall()
        column_rows = conn.execute(
            "select grantee, privilege_type, column_name from information_schema.column_privileges "
            "where table_schema = 'public' and table_name = 'events' and grantee = 'pragmati_integration'"
        ).fetchall()
    grants: dict[str, set[str]] = {}
    for grantee, privilege in rows:
        grants.setdefault(grantee, set()).add(privilege)
    grants.pop("pragmati_owner", None)  # the owner, never a login
    grants.pop("pragmati_integration", None)  # column grants only (009), checked below
    grants.pop("pragmati_approver", None)  # row 10's restrictive-policy grants, checked in test_approver_role.py
    for role in ("pragmati_app", "pragmati_worker", "pragmati_eraser"):
        assert grants.get(role, set()) == EXPECTED_GRANTS[role], f"{role} on events: {grants.get(role)}"
    leftover = {r: g for r, g in grants.items() if r not in EXPECTED_GRANTS and g & {"UPDATE", "DELETE", "TRUNCATE"}}
    assert leftover == {}, f"other roles may change events: {leftover}"
    assert not {p for _, p, _ in column_rows} & {"UPDATE", "DELETE"}, column_rows
