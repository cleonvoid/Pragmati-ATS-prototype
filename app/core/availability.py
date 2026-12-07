"""Availability from the client's ERP (SPEC-03 FR-03-03, 04): `receive` (the inbound adapter's short transaction, before
its 202) and the worker's handler for outbox kind `availability.released`.

An inbound adapter (`app/adapters/inbound/erp_events.py`) has already verified the signature and replied 202; run_release runs
later, in the worker, as `system`, in one transaction. The payload is ids and a date only:
    {"source": "bench_erp", "external_ref": "ERP-ENG-111", "release_date": "2026-12-10"}
The worker passes the outbox row's id as `outbox_id`, so each event names the row it came from.
Client-neutral: `source` is whichever board the tenant's availability comes from (candidate_sources.board).
"""

from app.core import outbox
from app.core.locks import lock_for_update, note_locks
from app.core.events import LATENCY_MS, emit

OUTBOX_KIND = "availability.released"
UI_TRIGGER = "erp_rolloff_worker"
RECEIVE_TRIGGER = "erp_event_received"

ACCEPTED, DUPLICATE, REQUEUED, MISMATCH = "accepted", "duplicate", "requeued", "mismatch"


def receive(conn, idempotency_key: str, payload: dict) -> str:
    """A verified roll-off event, in the inbound adapter's short transaction (the reply waits for it, so: one insert, or
    one locked read). Returns:
      ACCEPTED   a new event id: one outbox row, the worker does the work.
      DUPLICATE  the id is known and its row is pending, running or done: nothing changes.
      REQUEUED   the id is known and its row is DEAD (its work failed every try), and the body is the same as the first
                 time: that same row is reset (attempts 0, error cleared, due now), and `rolloff_requeued` says so.
                 This is how the ERP's Resend recovers a failed roll-off.
      MISMATCH   the id is known, its row is dead, and the body differs: nothing changes (the caller answers 409).
    The row is locked while it is checked, so two Resends at once requeue it once; the second sees it pending."""
    if outbox.enqueue(conn, OUTBOX_KIND, idempotency_key, payload) is not None:
        return ACCEPTED
    note_locks(conn, ("outbox row", idempotency_key))
    row = conn.execute(
        "select id::text, status, payload from outbox where idempotency_key = %s and kind = %s for update",
        (idempotency_key, OUTBOX_KIND),
    ).fetchone()
    if row is None or row[1] != "dead":
        return DUPLICATE
    outbox_id, _, stored = row
    if stored != payload:
        return MISMATCH
    outbox.reset(conn, outbox_id)
    emit(conn, "rolloff_requeued", RECEIVE_TRIGGER, {"erp_id": payload["external_ref"], "outbox_id": outbox_id})
    return REQUEUED


def run_release(conn, payload: dict, outbox_id: str) -> None:
    """The engineer is free from `release_date`: mark them available, end a placement that was running, say so.
    Running it twice changes nothing more. An engineer we don't know is not an error to retry: it is an event."""
    latency_ms = _since_received(conn, outbox_id)
    found = conn.execute(
        "select candidate_id from candidate_sources where board = %s and external_ref = %s limit 1",
        (payload["source"], payload["external_ref"]),
    ).fetchone()
    if found is None:
        emit(conn, "bench_rolloff_received", UI_TRIGGER, {"outbox_id": outbox_id, "reason": "engineer_unknown"})
        return None
    candidate_id = str(found[0])
    lock_for_update(conn, candidate_id)  # after the worker's outbox row; the only way candidates are locked (CLAUDE.md)
    conn.execute(
        "update candidates set availability = 'available', available_from = %s, updated_at = now() where id = %s",
        (payload["release_date"], candidate_id),
    )
    note_locks(conn, ("submittals", candidate_id))
    conn.execute(
        "update submittals set status = 'ended', updated_at = now() where candidate_id = %s and status = 'placed'",
        (candidate_id,),
    )
    emit(conn, "bench_rolloff_received", UI_TRIGGER, {"candidate_id": candidate_id, "outbox_id": outbox_id,
                                                      **({"latency_ms": latency_ms} if LATENCY_MS(latency_ms) else {})})


def on_dead(conn, payload: dict, outbox_id: str) -> None:
    """The roll-off failed MAX_ATTEMPTS times and the row is dead; the candidate was not changed. Say so, with the ERP's
    engineer id (an id, not personal data), so the console shows which engineer is still missing from the search."""
    emit(conn, "rolloff_failed", UI_TRIGGER,
         {"erp_id": payload["external_ref"], "outbox_id": outbox_id, "reason": "retries_exhausted"})


def _since_received(conn, outbox_id: str) -> int:
    """Milliseconds from the latest 202 for this row to now: its first receipt, or its latest requeue. Over an hour
    (the allowlist's bound; the worker was down) it is left out of the event rather than failing the work."""
    return conn.execute(
        """
        select round(extract(epoch from now() - coalesce(
                   (select max(e.ts) from events e
                     where e.event_name = 'rolloff_requeued' and e.properties ->> 'outbox_id' = o.id::text),
                   o.created_at)) * 1000)::int
          from outbox o where o.id = %s
        """,
        (outbox_id,),
    ).fetchone()[0]
