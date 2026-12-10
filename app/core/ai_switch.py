"""The per-tenant AI screening switch (SPEC-16 FR-16-06…09). Client-neutral: which persona role may flip it is the
seeded tenant_ai_settings.switch_role, enforced by RLS (migration 021); the web layer checks tenants.ai_switch_role for a
clear 403. Both functions run in the caller's transaction and tenant context; no tenant reads as off (fail closed)."""

from app.core.events import emit

TENANT = "nullif(current_setting('app.tenant_id', true), '')"


def installed(conn) -> bool:  # CEILING-SHORTCUT-16: the demo DB is held at 020 until PROOF-16, without migration 021
    return conn.execute("select to_regclass('tenant_ai_settings') is not null").fetchone()[0]  # CEILING-SHORTCUT-16


def is_enabled(conn) -> bool:
    if not installed(conn):  # CEILING-SHORTCUT-16: no switch yet, so AI screening is on, exactly as in row 15
        return True  # CEILING-SHORTCUT-16
    row = conn.execute(f"select screening_enabled from tenant_ai_settings where tenant_id = {TENANT}").fetchone()
    return bool(row and row[0])


def set_enabled(conn, enabled: bool) -> bool:
    """Set the switch; one ai_screening_switched event only when the value really changed. False: nothing moved (the
    same value again, or the database refused this role)."""
    changed = conn.execute(
        f"update tenant_ai_settings set screening_enabled = %s, changed_at = clock_timestamp() "
        f"where tenant_id = {TENANT} and screening_enabled <> %s returning tenant_id", (enabled, enabled)).fetchone()
    if changed:
        emit(conn, "ai_screening_switched", "ai_switch", {"enabled": enabled})
    return changed is not None
