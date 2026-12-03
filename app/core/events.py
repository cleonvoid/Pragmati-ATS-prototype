"""Telemetry (Artifact 12): one `events` row per user action or worker step.

PII never leaves the database, so `properties` is an ALLOWLIST: each event name lists the
keys it may carry, and each key has a type. Anything else raises ValueError: an unknown
event, an unknown key, a free-text value, a number out of range. That blocks personal data
whatever its format (a phone hidden under an innocent key, as a string or as an int).

A roadmap row that adds an event adds it here, in its own SPEC.
"""

import re
import uuid

import psycopg
from psycopg.types.json import Jsonb

from app.config.tenants import TENANTS

# Fixed code lists. A "code" value must be one of these, never free text.
REASON_CODES = {
    "national_id_malformed",
    "national_id_duplicate_hcm",
    "national_id_duplicate_pending",
    "branch_code_unknown",
    "payroll_locked",
    "signature_invalid",
    "clock_skew",
    "http_error",
    "timeout",
    "retries_exhausted",
}
BOARDS = {"itviec", "topdev", "linkedin"}
POD_IDS = {pod for cfg in TENANTS.values() for pod in cfg["pods"]}


def _id(value) -> bool:
    """A UUID string (ids are UUIDs, so a phone number can't pass as an id)."""
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def _int_between(low: int, high: int):
    # bool is an int in Python; refuse it explicitly. The upper bounds are far below any phone number.
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and low <= v <= high


def _number_between(low: float, high: float):
    return lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and low <= v <= high


def _code(allowed: set[str]):
    return lambda v: isinstance(v, str) and v in allowed


ID = _id
COUNT = _int_between(0, 1_000_000)
LATENCY_MS = _number_between(0, 3_600_000)
DURATION_SEC = _number_between(0, 86_400)
REASON = _code(REASON_CODES)
BOARD = _code(BOARDS)
POD = _code(POD_IDS)

# event_name -> {key: type check}. Keys may be omitted; nothing else may be added.
ALLOWED = {
    "import_started": {"job_id": ID, "board": BOARD, "rows": COUNT},
    "import_completed": {"job_id": ID, "rows": COUNT, "merged": COUNT, "needs_review": COUNT, "duration_sec": DURATION_SEC},
    "pool_search": {"latency_ms": LATENCY_MS, "pods_covered": COUNT, "results": COUNT},
    "hire_validated": {"hire_id": ID},
    "hire_rejected": {"hire_id": ID, "reason": REASON},
    "handoff_sent": {"hire_id": ID, "outbox_id": ID, "attempts": COUNT, "latency_ms": LATENCY_MS},
    "handoff_held": {"hire_id": ID, "outbox_id": ID, "reason": REASON},
    "handoff_released": {"hire_id": ID, "outbox_id": ID},
    "bench_rolloff_received": {"candidate_id": ID, "latency_ms": LATENCY_MS},
    "webhook_delivered": {"outbox_id": ID, "latency_ms": LATENCY_MS, "attempts": COUNT},
    "webhook_alert": {"outbox_id": ID, "attempts": COUNT, "reason": REASON},
    "submittal_withdrawn": {"submittal_id": ID, "candidate_id": ID, "pod_id": POD},
    "submittal_collision_blocked": {"candidate_id": ID, "pod_id": POD},
}

UI_TRIGGER = re.compile(r"[a-z][a-z0-9_]{0,47}")


def check_event(event_name: str, ui_trigger: str, properties: dict) -> None:
    """Raise ValueError unless every part of the event is on the allowlist."""
    allowed = ALLOWED.get(event_name)
    if allowed is None:
        raise ValueError(f"unknown event {event_name!r}: add it to ALLOWED first")
    if not isinstance(ui_trigger, str) or not UI_TRIGGER.fullmatch(ui_trigger):
        raise ValueError("ui_trigger must be a snake_case identifier")
    for key, value in properties.items():
        check = allowed.get(key)
        if check is None:
            raise ValueError(f"{event_name}: property {key!r} is not allowed")
        if not check(value):
            raise ValueError(f"{event_name}: property {key!r} has a value of the wrong type or range")


def emit(conn: psycopg.Connection, event_name: str, ui_trigger: str, properties: dict | None = None) -> int:
    """Write one event in the caller's transaction. The tenant context comes from the
    session settings (app.tenant_id / app.pod_id / app.role), so callers can't fake it.
    With no tenant set, tenant_id is NULL and the insert fails: no context, no event."""
    props = properties or {}
    check_event(event_name, ui_trigger, props)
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
