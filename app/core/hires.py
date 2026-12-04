"""Hires core (SPEC-02). Client-neutral: no tenant names here; the ports arrive as arguments.

C-02-006a: `confirm` and `record_offer`. C-02-006b: `retry` and `cancel`. C-02-007: the hand-off itself (`run_handoff`, `on_dead`).

Every function runs in the caller's transaction, on a connection whose tenant context is already set (the web layer's
`tenant_tx`), so row-level security decides what a hire or candidate is visible. Nothing here commits. If a function
raises (DirectoryUnavailable, HireConflict, HireNotFound), the caller rolls back and the hire is as it was.

Nothing a person typed is ever put in a message, an event or an exception: the national ID is stored in `hires` and goes
only to the tenant's HR system. Everything else is a reason code from `MESSAGES`.
"""

from dataclasses import dataclass
from datetime import date

from psycopg import errors

from app.core import outbox
from app.core.events import REASON_CODES, emit

# A candidate may have at most one hire in these states (the partial unique index `hires_one_open_per_candidate` in
# db/migrations/006_*.sql repeats this list; tests/test_handoff_core.py compares the two).
# `sent` and `cancelled` are not here: a candidate can be placed again after either.
HIRE_IN_PROGRESS = ("accepted", "rejected", "queued", "held", "failed")

CONFIRMABLE = ("accepted", "rejected")  # Confirm works from these; a `failed` hire uses Retry or Cancel
RETRYABLE = ("failed",)
WAITING = ("queued", "held")  # the statuses the worker's own hire updates are conditional on
HANDOFF_KIND = "hire.handoff"
CANCELLABLE = ("accepted", "rejected", "failed")  # a queued or held hire is already handed off; sent and cancelled are closed
WAITING_ID_INDEX = "hires_national_id_waiting"  # two waiting hires can't share a national ID
ONE_OPEN_INDEX = "hires_one_open_per_candidate"

# Reason code → the fixed text a person reads, as a template. `{system}` is the client's system for the hand-off and
# `{held_message}` the whole text of a held hire; `describe` fills both from the tenant's config
# (`handoff_system_name`, `held_message`): this module never names a client's system.
# A reason is a hire's `reason` column and an event's `reason`; a conflict code is only ever an HTTP 409's message.
# None holds a value the person typed.
MESSAGES = {
    # rejections (validation)
    "national_id_missing": "National ID is required",
    "branch_code_missing": "Branch code is required",
    "national_id_malformed": "National ID must be 12 digits",
    "branch_code_unknown": "This branch code isn't in {system}'s branch list",
    "national_id_duplicate_hcm": "This ID is already on a {system} worker",
    "national_id_duplicate_pending": "This ID is already on a hire that is queued or held",
    "start_date_invalid": "Start date must be a date",
    # why a hire is held or failed (set by the hand-off)
    "system_locked": "{held_message}",
    "retries_exhausted": "{system} didn't answer",
    "http_error": "{system} refused this hand-off, contact HR",
    "hire_ref_conflict": "Already in {system} with different details, contact HR",
    "bad_signature": "{system} refused the hand-off's signature, contact support",
    "clock_skew": "{system} refused the hand-off's timestamp, contact support",
    # conflicts (HTTP 409)
    "hire_not_confirmable": "This hire has already been confirmed or closed",
    "hire_queued_or_held": "This candidate already has a hire that is queued or held",
    "hire_failed": "This candidate's hire failed to send: retry or cancel it on the Hires page",
    "hire_in_progress": "This candidate already has a hire in progress",
    "directory_unavailable": "Can't check with {system} right now, try again in a moment",
    "not_approved": "This offer isn't approved yet",
    "hire_not_failed": "Only a failed hire can be retried",
    "hire_handed_off": "Sent to {system}, contact HR to reverse",
    "hire_closed": "This hire is already closed",
}


def describe(code: str, system: str, held_message: str) -> str:
    """The message for a reason or conflict code, with the tenant's words filled in:
    `describe(code, **tenants.message_names(tenant_id))`."""
    return MESSAGES[code].format(system=system, held_message=held_message)


@dataclass(frozen=True)
class HireFields:
    """What the form sends. The web layer has already turned start_date into a date (a bad one is its 422)."""

    national_id: str | None
    branch_code: str | None
    start_date: date


@dataclass(frozen=True)
class Result:
    hire_id: str
    status: str  # "queued", "rejected" or "cancelled"
    reason: str | None  # the reason code when rejected


class HireNotFound(Exception):
    """No such hire or candidate, or not visible to this persona: the same 404 for both."""


class HireConflict(Exception):
    """The hire's state doesn't allow this (HTTP 409). `code` is a key of MESSAGES; the exception holds nothing else."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _reject(conn, hire_id: str, reason: str, ui_trigger: str) -> Result:
    """The hire goes back to the recruiter with a reason. It never reaches the outbox."""
    conn.execute(
        "update hires set status = 'rejected', reason = %s, updated_at = now() where id = %s", (reason, hire_id)
    )
    emit(conn, "hire_rejected", ui_trigger, {"hire_id": hire_id, "reason": reason})
    return Result(hire_id, "rejected", reason)


def confirm(conn, hire_id, fields: HireFields, directory, approval, ui_trigger: str = "hires_confirm") -> Result:
    """Save the fields, ask the approval port, validate through the tenant's HcmDirectoryPort, then queue the hand-off
    or reject. Allowed from `accepted` and `rejected` only (a second Confirm is a HireConflict).

    The fields are saved before the check, so a rejected hire keeps what was typed and the form can be shown again for
    fixing. The whole thing is one transaction: the hire's row is locked first, so two Confirms can't both queue it."""
    row = conn.execute("select id::text, tenant_id, status, round from hires where id = %s for update", (str(hire_id),)).fetchone()
    if row is None:
        raise HireNotFound()
    hire_id, tenant_id, status, round_ = row
    if status not in CONFIRMABLE:
        raise HireConflict("hire_not_confirmable")
    if not approval.is_approved(tenant_id, hire_id):
        raise HireConflict("not_approved")

    national_id = (fields.national_id or "").strip() or None  # stored trimmed; empty means "none given"
    branch_code = (fields.branch_code or "").strip() or None
    conn.execute(
        "update hires set national_id = %s, branch_code = %s, start_date = %s, updated_at = now() where id = %s",
        (national_id, branch_code, fields.start_date, hire_id),
    )

    check = directory.check_hire(national_id, branch_code, hire_id)  # DirectoryUnavailable passes through: caller rolls back
    if not check.ok:
        return _reject(conn, hire_id, check.reason, ui_trigger)

    next_round = round_ + 1
    try:
        with conn.transaction():  # a savepoint: a clash on the national ID undoes only this
            conn.execute(
                "update hires set status = 'queued', reason = null, round = %s, validated_at = now(), updated_at = now() "
                "where id = %s",
                (next_round, hire_id),
            )
            outbox.enqueue(conn, "hire.handoff", f"handoff:{hire_id}:{next_round}", {"hire_id": hire_id})
    except errors.UniqueViolation as exc:
        # Told apart by the constraint's name. Never str(exc): its message quotes "Key (tenant_id, national_id)=(…)".
        if exc.diag.constraint_name != WAITING_ID_INDEX:
            raise
        return _reject(conn, hire_id, "national_id_duplicate_pending", ui_trigger)
    emit(conn, "hire_validated", ui_trigger, {"hire_id": hire_id})
    return Result(hire_id, "queued", None)


def record_offer(conn, candidate_id, fields: HireFields, directory, approval, ui_trigger: str = "offer_form") -> Result:
    """Record an accepted offer from the candidate's page: one open hire per candidate.

    - no hire in progress (none at all, or only `sent` / `cancelled` ones) → a new `accepted` hire, then Confirm;
    - `accepted` / `rejected` → that hire is corrected through Confirm (a second one is never inserted);
    - `queued` / `held` → HireConflict("hire_queued_or_held"); `failed` → HireConflict("hire_failed"): nothing changes.
    Two offers at the same moment: the partial unique index lets one in, and the other is a HireConflict."""
    candidate = conn.execute("select id::text, tenant_id from candidates where id = %s", (str(candidate_id),)).fetchone()
    if candidate is None:
        raise HireNotFound()
    candidate_id, tenant_id = candidate

    open_hire = conn.execute(
        "select id::text, status from hires where candidate_id = %s and status = any(%s) for update",
        (candidate_id, list(HIRE_IN_PROGRESS)),
    ).fetchone()
    if open_hire is not None:
        hire_id, status = open_hire
        if status in CONFIRMABLE:
            return confirm(conn, hire_id, fields, directory, approval, ui_trigger)
        raise HireConflict("hire_failed" if status == "failed" else "hire_queued_or_held")

    try:
        with conn.transaction():
            (hire_id,) = conn.execute(
                "insert into hires (tenant_id, candidate_id, national_id, branch_code, start_date, status) "
                "values (%s, %s, %s, %s, %s, 'accepted') returning id::text",
                (tenant_id, candidate_id, (fields.national_id or "").strip() or None,
                 (fields.branch_code or "").strip() or None, fields.start_date),
            ).fetchone()
    except errors.UniqueViolation as exc:
        if exc.diag.constraint_name != ONE_OPEN_INDEX:
            raise
        raise HireConflict("hire_in_progress") from None  # a second offer at the same moment lost on the index
    return confirm(conn, hire_id, fields, directory, approval, ui_trigger)


def _refuse(conn, hire_id, action: str):
    """The conditional update changed nothing. Unknown or invisible → HireNotFound; otherwise the hire is in a state
    this action doesn't allow (read after the update, so it is the state some other transaction just committed)."""
    row = conn.execute("select status from hires where id = %s", (hire_id,)).fetchone()
    if row is None:
        raise HireNotFound()
    if action == "retry":
        raise HireConflict("hire_not_failed")
    raise HireConflict("hire_handed_off" if row[0] in ("queued", "held") else "hire_closed")


def retry(conn, hire_id, ui_trigger: str = "hires_retry") -> Result:
    """A failed hire goes back to `queued`, and its dead outbox row back to `pending` (same row, same key, tries reset).

    ONE conditional statement, `update … where status = any(RETRYABLE)`: if a Confirm, a Cancel or the worker moved the
    hire first, this waits for their row lock, finds the new status, changes nothing and is a HireConflict."""
    try:
        with conn.transaction():  # a savepoint, for the waiting-ID clash below
            row = conn.execute(
                "update hires set status = 'queued', reason = null, updated_at = now() "
                "where id = %s and status = any(%s) returning id::text, round",
                (str(hire_id), list(RETRYABLE)),
            ).fetchone()
    except errors.UniqueViolation as exc:
        # Another hire queued this national ID while this one was failed (a failed hire doesn't hold the ID).
        if exc.diag.constraint_name != WAITING_ID_INDEX:
            raise
        raise HireConflict("national_id_duplicate_pending") from None
    if row is None:
        _refuse(conn, str(hire_id), "retry")
    hire_id, round_ = row

    dead = conn.execute(
        "select id::text from outbox where idempotency_key = %s and status = 'dead'", (f"handoff:{hire_id}:{round_}",)
    ).fetchone()
    if dead is None or not outbox.reset(conn, dead[0]):
        raise HireConflict("hire_not_failed")  # a failed hire always has its dead row; if not, change nothing (caller rolls back)
    emit(conn, "hire_retried", ui_trigger, {"hire_id": hire_id, "outbox_id": dead[0]})
    return Result(hire_id, "queued", None)


def cancel(conn, hire_id, ui_trigger: str = "hires_cancel") -> Result:
    """Cancel a hire that is `accepted`, `rejected` or `failed`; the candidate is then free for a new hire.
    A queued or held hire is already handed off (HireConflict "hire_handed_off": "Sent to {system}, contact HR to reverse").

    ONE conditional statement, like retry: it can't race a Confirm or the worker."""
    row = conn.execute(
        "update hires set status = 'cancelled', updated_at = now() where id = %s and status = any(%s) returning id::text",
        (str(hire_id), list(CANCELLABLE)),
    ).fetchone()
    if row is None:
        _refuse(conn, str(hire_id), "cancel")
    emit(conn, "hire_cancelled", ui_trigger, {"hire_id": row[0]})
    return Result(row[0], "cancelled", None)


# The hand-off (C-02-007) -------------------------------------------------------------------------------------


def _move_waiting(conn, hire_id: str, status: str, reason: str | None = None) -> bool:
    """The worker's only way to change a hire: conditional on it still being queued or held. False if it moved on
    (then the caller emits nothing). Setting `sent` also stamps sent_at."""
    return conn.execute(
        "update hires set status = %s, reason = %s, sent_at = case when %s = 'sent' then now() else sent_at end, "
        "updated_at = now() where id = %s and status = any(%s) returning id",
        (status, reason, status, hire_id, list(WAITING)),
    ).fetchone() is not None


def _outbox_row(conn, hire_id: str, round_: int) -> tuple[str | None, int]:
    """(id, attempts) of the hire's outbox row for this round, found by its key. The worker holds that row's lock."""
    row = conn.execute(
        "select id::text, attempts from outbox where idempotency_key = %s", (f"handoff:{hire_id}:{round_}",)
    ).fetchone()
    return (row[0], row[1]) if row else (None, 0)


def _external_refs(conn, candidate_id: str) -> dict:
    """{board: external_ref} from the candidate's sources, e.g. {"bench_erp": "ERP-ENG-136"}: the ids a client's own
    system knows the person by. Read fresh at send time, like the rest of the payload."""
    rows = conn.execute(
        "select board, external_ref from candidate_sources where candidate_id = %s and external_ref is not null "
        "order by seen_at",
        (candidate_id,),
    ).fetchall()
    return {board: ref for board, ref in rows}


def run_handoff(conn, payload: dict, directory, events, *, event_names: dict, ui_trigger: str = "handoff_worker"):
    """One try at handing a queued or held hire to the tenant's system (the worker calls this inside its work
    transaction, as `system`, with the tenant's ports). The outbox payload holds only the hire id: everything else is read
    fresh here, so a hire corrected since it was queued is sent as it is now.

    `event_names` is {"sent": ..., "failed": ...}: the names this tenant's hand-off events go by (the worker reads them
    from the config map; this module never does).

    Returns outbox.Done(latency_ms) or None (the row is done), outbox.HELD (the system is locked: not a failure, no try
    counted) or outbox.Permanent(code, latency_ms) (it won't pass by retrying). Raises outbox.Retry(code, latency_ms) (or
    lets DirectoryUnavailable through) for a failure worth another try: the worker records it as a failed try. Every
    hire update is conditional on the hire still being queued or held, so a hire that moved on is left alone and
    nothing is sent."""
    hire_id = str(payload["hire_id"])
    row = conn.execute(
        "select h.id::text, h.candidate_id::text, h.national_id, h.branch_code, h.start_date, h.status, h.round, "
        "c.full_name, h.pod_id "
        "from hires h join candidates c on c.id = h.candidate_id where h.id = %s for update of h",
        (hire_id,),
    ).fetchone()
    if row is None or row[5] not in WAITING:
        return None  # gone, or already sent / rejected / failed / cancelled: nothing to send
    _, candidate_id, national_id, branch_code, start_date, status, round_, full_name, pod_id = row
    outbox_id, attempts = _outbox_row(conn, hire_id, round_)
    ids = {"hire_id": hire_id, **({"outbox_id": outbox_id} if outbox_id else {})}

    # Re-validate just before sending: the world may have changed while it was queued or held.
    check = directory.check_hire(national_id, branch_code, hire_id)  # DirectoryUnavailable: an ordinary failed try
    if not check.ok:
        if _move_waiting(conn, hire_id, "rejected", check.reason):
            emit(conn, "hire_rejected", ui_trigger, {"hire_id": hire_id, "reason": check.reason})
        return None

    # The same payload for every tenant; each adapter takes only what its system needs (the webhook: ids only).
    delivery = events.send(
        HANDOFF_KIND,
        {"hire_id": hire_id, "candidate_id": candidate_id, "full_name": full_name, "national_id": national_id,
         "branch_code": branch_code, "start_date": start_date, "pod_id": pod_id,
         "external_refs": _external_refs(conn, candidate_id)},
        f"handoff:{hire_id}:{round_}",
    )

    if delivery.status == "delivered":
        if _move_waiting(conn, hire_id, "sent"):
            if status == "held":
                emit(conn, "handoff_released", ui_trigger, ids)
            emit(conn, event_names["sent"], ui_trigger, {**ids, "attempts": attempts, "latency_ms": delivery.latency_ms})
        return outbox.Done(delivery.latency_ms)

    if delivery.status == "held":
        if status == "queued" and _move_waiting(conn, hire_id, "held", "system_locked"):  # once per hold, not per recheck
            emit(conn, "handoff_held", ui_trigger, {**ids, "reason": "system_locked"})
        return outbox.HELD

    code = delivery.detail or "http_error"  # a code from the adapter, never a value
    if delivery.retryable:
        raise outbox.Retry(code, latency_ms=delivery.latency_ms)
    reason = code if code in REASON_CODES else "http_error"
    if _move_waiting(conn, hire_id, "failed", reason):
        emit(conn, event_names["failed"], ui_trigger, {**ids, "attempts": attempts, "reason": reason})
    return outbox.Permanent(code, latency_ms=delivery.latency_ms)


def on_dead(conn, payload: dict, *, event_names: dict, ui_trigger: str = "handoff_worker") -> None:
    """The outbox row is dead after its last try (or the worker died on it): the hire is `failed` and the recruiter
    chooses Retry or Cancel. (A permanent failure was already recorded by run_handoff: the hire is no longer waiting,
    so nothing happens here.)"""
    hire_id = str(payload["hire_id"])
    row = conn.execute("select round, status from hires where id = %s for update", (hire_id,)).fetchone()
    if row is None or row[1] not in WAITING:
        return
    outbox_id, attempts = _outbox_row(conn, hire_id, row[0])
    if _move_waiting(conn, hire_id, "failed", "retries_exhausted"):
        emit(conn, event_names["failed"], ui_trigger, {"hire_id": hire_id, **({"outbox_id": outbox_id} if outbox_id else {}),
                                                       "attempts": attempts, "reason": "retries_exhausted"})
