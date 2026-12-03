"""Telemetry (Artifact 12): one `events` row per user action or worker step.

`properties` hold IDs and counts only, never raw PII. emit() refuses anything that
looks like PII: a known personal-data key, a nested object, or a long string.
"""

import psycopg
from psycopg.types.json import Jsonb

PII_KEYS = {
    "email", "phone", "name", "full_name", "national_id", "cccd",
    "cv_text", "note", "body", "address",
}
MAX_STRING = 64  # long enough for an ID or a reason code, too short for free text


def check_properties(properties: dict) -> None:
    """Raise ValueError if properties could carry PII."""
    for key, value in properties.items():
        if key.lower() in PII_KEYS:
            raise ValueError(f"event property {key!r} is personal data")
        if value is None or isinstance(value, (bool, int, float)):
            continue
        if isinstance(value, str) and len(value) <= MAX_STRING:
            continue
        raise ValueError(f"event property {key!r} must be a number, bool, null or short string")


def emit(conn: psycopg.Connection, event_name: str, ui_trigger: str, properties: dict | None = None) -> int:
    """Write one event in the caller's transaction. The tenant context comes from the
    session settings (app.tenant_id / app.pod_id / app.role), so callers can't fake it.
    With no tenant set, tenant_id is NULL and the insert fails: no context, no event."""
    props = properties or {}
    check_properties(props)
    row = conn.execute(
        """
        insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties)
        values (
            current_setting('app.tenant_id', true),
            %s, %s,
            jsonb_build_object(
                'tenant_id', current_setting('app.tenant_id', true),
                'pod_id',    current_setting('app.pod_id', true),
                'role',      current_setting('app.role', true)
            ),
            %s
        )
        returning id
        """,
        (event_name, ui_trigger, Jsonb(props)),
    ).fetchone()
    return row[0]
