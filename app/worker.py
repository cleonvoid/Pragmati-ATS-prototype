"""`python -m app.worker`: the background worker, its own Compose service.

It polls the outbox for every tenant, as its own DB role `pragmati_worker` with app.role = 'system'. That role is
the only one RLS honours `system` for, and every policy still has its tenant clause, so a connection sees one tenant
at a time. The worker is the composition root: it knows which handler serves which outbox kind, so app/core never
imports an adapter.

A handler is an object with  run_job(conn, payload)  and  on_dead(conn, payload), and optionally  start(conn, payload):
(run_job and on_dead may also take an `outbox_id` keyword: the worker then passes the row's id. Rows 01 and 02's handlers
don't, and are called exactly as before.)
start runs in its own short transaction, committed before run_job begins, so what it writes (a job's `running`)
survives a crash or rollback of the work. The order for one row is in app/core/outbox.py: lease, count the try,
start, work. A try is counted only when the handler runs.
Lock order (CLAUDE.md Rules: outbox row → import row → candidate row → hire row → submittals): the worker always holds
its outbox row first, then a handler takes the import row (a fix), the candidate (roll-off) or the hire (hand-off),
through app.core.locks.lock_for_update, never one after the other in reverse.
Log lines carry ids, kinds and counts only. Never str(exc) or a traceback: a database error message can contain
personal data ("Key (email_norm)=(...)").
"""

import inspect
import signal
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone

import psycopg

from app import settings
from app.adapters import scoring
from app.adapters.inbound import review_fix, unified_import
from app.config import tenants as tenant_config
from app.config.tenants import TENANTS
from app.core import availability, hires, outbox, postings, requisitions, retention, screening, spend
from app.db.migrate import status_line

HEARTBEAT_SECONDS = 5
IDLE_SECONDS = 0.3
RETENTION_SECONDS = 24 * 3600  # FR-14-10: once at start, then every 24 h
running = True

class HireHandoff:
    """Serves the outbox kind "hire.handoff" (SPEC-02). The worker is the composition root: it picks the tenant's
    adapters from the config map and hands them to the core, which only ever sees the ports."""

    def tenant(self, conn: psycopg.Connection) -> str:
        return conn.execute("select current_setting('app.tenant_id')").fetchone()[0]

    def run_job(self, conn: psycopg.Connection, payload: dict):
        tenant_id = self.tenant(conn)
        return hires.run_handoff(
            conn, payload,
            tenant_config.adapter(tenant_id, "hcm_directory"), tenant_config.adapter(tenant_id, "hiring_events"),
            event_names=tenant_config.handoff_events(tenant_id),  # e.g. handoff_sent, or webhook_delivered (row 03)
        )

    def on_dead(self, conn: psycopg.Connection, payload: dict) -> None:
        hires.on_dead(conn, payload, event_names=tenant_config.handoff_events(self.tenant(conn)))


class AvailabilityRelease:
    """Serves the outbox kind "availability.released" (SPEC-03): a client's ERP said an engineer rolled off.
    It asks for the row's id, so its events name the row they came from."""

    def run_job(self, conn: psycopg.Connection, payload: dict, outbox_id: str | None = None):
        return availability.run_release(conn, payload, outbox_id)

    def on_dead(self, conn: psycopg.Connection, payload: dict, outbox_id: str | None = None) -> None:
        availability.on_dead(conn, payload, outbox_id)


class SeatOpened:
    """Serves the outbox kind "requisition.seat_opened" (SPEC-10): the client's ERP opened a seat in a pod."""

    def run_job(self, conn: psycopg.Connection, payload: dict, outbox_id: str | None = None):
        return requisitions.open_from_seat(conn, payload, outbox_id)

    def on_dead(self, conn: psycopg.Connection, payload: dict, outbox_id: str | None = None) -> None:
        requisitions.on_seat_dead(conn, payload, outbox_id)


class ScreeningScore:
    """Serves the outbox kind "screening.score" (SPEC-15 FR-15-05). It runs OUTSIDE the worker's work transaction: the
    core opens its own short transactions (`tx`) so none is open, and no row lock is held, during the model call. Two
    workers can't both call for one result: the result row's claim (pending → running) decides, not the outbox lease."""

    outside_transaction = True

    def run_job(self, tx, payload: dict, tenant_id: str, outbox_id: str | None = None):
        return screening.score(tx, payload, scoring.select(), tenant_config.masking_profile(tenant_id), outbox_id)

    def on_dead(self, conn: psycopg.Connection, payload: dict, outbox_id: str | None = None) -> None:
        screening.on_dead(conn, payload, outbox_id)


class ScreeningRetry:
    """Serves the outbox kind "screening.retry" (SPEC-16 FR-16-10): Retry failed CVs, in the worker's transaction."""

    def run_job(self, conn: psycopg.Connection, payload: dict, outbox_id: str | None = None):
        return screening.retry_run(conn, payload, outbox_id)

    def on_dead(self, conn: psycopg.Connection, payload: dict) -> None:
        """Nothing to undo: retry_run moves rows in one transaction, so a failed try changed nothing."""


class PostingPublish:
    """Serves the outbox kind "posting.publish" (SPEC-13 FR-13-02): publish an approved requisition to a board."""

    def _port(self, conn: psycopg.Connection):
        tenant_id = conn.execute("select current_setting('app.tenant_id')").fetchone()[0]
        return tenant_config.adapter(tenant_id, "job_boards")

    def run_job(self, conn: psycopg.Connection, payload: dict, outbox_id: str | None = None):
        return postings.run_publish(conn, payload, self._port(conn), outbox_id=outbox_id)

    def on_dead(self, conn: psycopg.Connection, payload: dict, outbox_id: str | None = None) -> None:
        postings.on_dead(conn, payload, action="publish", outbox_id=outbox_id)


class PostingRemove:
    """Serves the outbox kind "posting.remove" (SPEC-13 FR-13-06): remove an ad after a requisition closes."""

    def _port(self, conn: psycopg.Connection):
        tenant_id = conn.execute("select current_setting('app.tenant_id')").fetchone()[0]
        return tenant_config.adapter(tenant_id, "job_boards")

    def run_job(self, conn: psycopg.Connection, payload: dict, outbox_id: str | None = None):
        return postings.run_remove(conn, payload, self._port(conn), outbox_id=outbox_id)

    def on_dead(self, conn: psycopg.Connection, payload: dict, outbox_id: str | None = None) -> None:
        postings.on_dead(conn, payload, action="remove", outbox_id=outbox_id)


# outbox kind -> handler. Each roadmap row adds its own:
#   row 01: "import.parse" → app.adapters.inbound.unified_import (C-01-007b)
#   row 02: "hire.handoff"  → HireHandoff (C-02-007)
#   row 03: "availability.released" → AvailabilityRelease (C-03-004)
#   row 05: "import.fix_row" → app.adapters.inbound.review_fix (C-05-004)
#   row 10: "requisition.seat_opened" → SeatOpened (C-10-005)
#   row 15: "screening.score" → ScreeningScore (C-15-006)
#   row 16: "screening.retry" → ScreeningRetry (C-16-005)
HANDLERS: dict = {
    "import.parse": unified_import,
    "hire.handoff": HireHandoff(),
    "availability.released": AvailabilityRelease(),
    "import.fix_row": review_fix,
    "requisition.seat_opened": SeatOpened(),
    "screening.score": ScreeningScore(),
    "screening.retry": ScreeningRetry(),
    "posting.publish": PostingPublish(),
    "posting.remove": PostingRemove(),
}


def call(method, conn: psycopg.Connection, row: outbox.Claimed):
    """Call a handler's run_job or on_dead with (conn, payload), adding outbox_id=<the row's id> only if the method has
    an `outbox_id` parameter."""
    if "outbox_id" in inspect.signature(method).parameters:
        return method(conn, row.payload, outbox_id=row.id)
    return method(conn, row.payload)


def stop(signum, frame):
    global running
    running = False


def set_system_context(conn: psycopg.Connection, tenant_id: str) -> None:
    """The settings RLS reads, for this transaction only (set_config(..., true))."""
    conn.execute("select set_config('app.tenant_id', %s, true)", (tenant_id,))
    conn.execute("select set_config('app.role', 'system', true)")


def log(message: str) -> None:
    print(f"worker: {message}", flush=True)


def timing(latency_ms: int | None) -> str:
    """The latency part of an attempt's log line (AC-03-19): a number only, and nothing if the handler gave none."""
    return f", latency_ms={latency_ms}" if latency_ms is not None else ""


def process_one(conn: psycopg.Connection, tenant_id: str, handlers: dict) -> int:
    """Claim and handle at most one due row of this tenant. Returns 1 if a row was claimed, else 0.
    A try is counted only when the handler is about to run. A lock that can't be had in time leaves the row pending."""
    with conn.transaction():  # 1. claim: a lease, committed before anything else
        set_system_context(conn, tenant_id)
        row = outbox.claim(conn, list(handlers))
    if row is None:
        return 0

    handler = handlers[row.kind]
    if row.attempts >= outbox.MAX_ATTEMPTS:
        # The last try was counted (that happens before the handler starts) but never recorded how it ended: the worker
        # died. End the row without running it again, and without counting a try that never ran.
        fail(conn, tenant_id, row, handler, "WorkerCrashed", attempt=row.attempts, give_up=True)
        return 1

    try:
        with conn.transaction():  # 1b. count the try, in a short transaction of its own, committed before the handler
            set_system_context(conn, tenant_id)
            counted = outbox.begin_attempt(conn, row.id)
    except outbox.LockBusy:
        log(f"{row.kind} {row.id} busy (row locked for over {outbox.LOCK_TIMEOUT}), left pending for a later pass")
        return 1
    if counted is None:
        return 1  # no longer pending: someone finished it first, and nothing was counted

    if getattr(handler, "outside_transaction", False):
        return run_outside(conn, tenant_id, row, handler, counted)

    start_ran = False
    outcome = None
    permanent = None  # a Permanent(code) outcome: the failure won't pass by retrying
    try:
        start = getattr(handler, "start", None)
        if start is not None:
            with conn.transaction():  # 1c. also committed before the work: a job reads `running` even if the work rolls back
                set_system_context(conn, tenant_id)
                start(conn, row.payload)
        with conn.transaction():  # 2. work: the handler's writes, its events and `done` commit together
            set_system_context(conn, tenant_id)
            if outbox.lock(conn, row.id):
                start_ran = True
                outcome = call(handler.run_job, conn, row)
                if outcome == outbox.HELD:
                    outbox.hold(conn, row.id, settings.held_retry_seconds())
                elif isinstance(outcome, outbox.Permanent):
                    permanent = outcome  # the handler's own writes commit; the row is ended below, not finished
                else:
                    outbox.finish(conn, row.id)
    except outbox.LockBusy:
        pass  # the work rolled back; start_ran is False, so the try is given back below
    except Exception as exc:  # the work rolled back; keep only a code: a Retry's, else the class name
        if isinstance(exc, outbox.Retry):
            fail(conn, tenant_id, row, handler, exc.code, attempt=counted, latency_ms=exc.latency_ms)
        else:
            fail(conn, tenant_id, row, handler, type(exc).__name__, attempt=counted)
        return 1

    if permanent is not None:  # dead at once, on one attempt
        fail(conn, tenant_id, row, handler, permanent.code, attempt=counted, latency_ms=permanent.latency_ms, give_up=True)
        return 1
    if start_ran:
        latency_ms = outcome.latency_ms if isinstance(outcome, outbox.Done) else None
        log(f"{row.kind} {row.id} {'held' if outcome == outbox.HELD else 'done'} (attempt {counted}{timing(latency_ms)})")
    else:
        give_back_attempt(conn, tenant_id, row)
    return 1


@contextmanager
def system_tx(conn: psycopg.Connection, tenant_id: str):
    """One short transaction in this tenant's system context, for a handler that runs outside the work transaction."""
    with conn.transaction():
        set_system_context(conn, tenant_id)
        yield conn


def run_outside(conn: psycopg.Connection, tenant_id: str, row: outbox.Claimed, handler, counted: int) -> int:
    """2'. The work of a handler that opens its own transactions (row 15). The outbox row is not locked during the work;
    finishing it is its own transaction. Retry and other exceptions go through fail() as for every handler."""
    try:
        outcome = handler.run_job(lambda: system_tx(conn, tenant_id), row.payload, tenant_id, outbox_id=row.id)
    except outbox.Retry as exc:
        fail(conn, tenant_id, row, handler, exc.code, attempt=counted, latency_ms=exc.latency_ms)
        return 1
    except Exception as exc:
        fail(conn, tenant_id, row, handler, type(exc).__name__, attempt=counted)
        return 1
    with system_tx(conn, tenant_id):
        if outcome == outbox.HELD:  # another worker's claim on the result: look again once it can be stale (FIX-05)
            outbox.hold(conn, row.id, screening.STALE_CLAIM_MINUTES * 60)
            log(f"{row.kind} {row.id} held: its result is claimed by another worker (attempt given back)")
            return 1
        outbox.finish(conn, row.id)
    latency_ms = outcome.latency_ms if isinstance(outcome, outbox.Done) else None
    log(f"{row.kind} {row.id} done (attempt {counted}{timing(latency_ms)})")
    return 1


def give_back_attempt(conn: psycopg.Connection, tenant_id: str, row: outbox.Claimed) -> None:
    """The handler never ran (the work lock timed out, or the row was finished first): the try it was counted for is returned."""
    try:
        with conn.transaction():
            set_system_context(conn, tenant_id)
            outbox.release_attempt(conn, row.id)
        log(f"{row.kind} {row.id} not run (row locked or already finished), attempt given back, left for a later pass")
    except outbox.LockBusy:
        log(f"{row.kind} {row.id} not run, and the attempt could not be given back in time (it stays counted)")


def fail(conn: psycopg.Connection, tenant_id: str, row: outbox.Claimed, handler, error_code: str, attempt: int,
         latency_ms: int | None = None, give_up=False) -> None:
    """3. Record the failure in a new transaction; after the last attempt the row is dead and on_dead runs.
    `attempt` is the try that failed (its number), `latency_ms` its call's round trip if the handler gave one."""
    with conn.transaction():
        set_system_context(conn, tenant_id)
        status = outbox.record_failure(conn, row.id, error_code, give_up)
        if status == "dead":
            try:
                with conn.transaction():  # a savepoint: a broken on_dead must not undo the dead mark
                    call(handler.on_dead, conn, row)
            except Exception as exc:
                log(f"{row.kind} {row.id} on_dead failed ({type(exc).__name__})")
    outcome = {"dead": "dead", "skipped": "failed, already finished elsewhere"}.get(status, "failed, will retry")
    log(f"{row.kind} {row.id} {outcome} "
        f"(attempt {attempt}, {error_code}{timing(latency_ms)})")


def run_once(handlers: dict | None = None) -> int:
    """One pass over every tenant: claim and handle at most one due row each. Returns how many rows were claimed.
    handlers=None uses HANDLERS (tests pass their own)."""
    handlers = HANDLERS if handlers is None else handlers
    if not handlers:
        return 0
    handled = 0
    with psycopg.connect(settings.worker_dsn()) as conn:
        for tenant_id in TENANTS:
            sweep_tenant(conn, tenant_id)
            handled += process_one(conn, tenant_id, handlers)
    return handled


def sweep_tenant(conn: psycopg.Connection, tenant_id: str) -> int:
    """Reclaim this tenant's stale spend reservations (FR-15-18), in its own short transaction, under its RLS. A sweep that
    raises is logged (tenant and error class only) and skipped: it must never stop this tenant's outbox work or the next
    tenants' (run_once calls it before process_one)."""
    try:
        with conn.transaction():
            set_system_context(conn, tenant_id)
            return spend.sweep(conn)
    except Exception as exc:
        log(f"sweep failed for {tenant_id} ({type(exc).__name__})")
        return 0


def sweep_once() -> int:
    """The sweep alone, for every tenant (run_once does the same each loop). Returns how many reservations it reclaimed."""
    with psycopg.connect(settings.worker_dsn()) as conn:
        return sum(sweep_tenant(conn, tenant_id) for tenant_id in TENANTS)


def retention_sweep() -> None:
    """FR-14-10: one sweep at the real clock (no `--now` here). Counts only in the log; a failure is logged by class and
    retried at the next sweep, never stopping the outbox loop."""
    try:
        counts = retention.sweep(datetime.now(timezone.utc))
        log("retention sweep " + ", ".join(f"{t}: erased {c['erased']}" for t, c in counts.items()))
    except Exception as exc:
        log(f"retention sweep failed ({type(exc).__name__})")


def main(once: bool = False) -> None:
    """The loop. once=True (`python -m app.worker --once`): drain the queue, then exit; 1 if the loop hit an error."""
    signal.signal(signal.SIGTERM, stop)  # docker compose stop
    signal.signal(signal.SIGINT, stop)   # Ctrl+C
    log("started")
    try:
        settings.refuse_placeholder_secrets()  # prod with a placeholder or dev secret: refuse to start (FIX-07)
        scoring.check_mode(worker=True)  # live without both caps or a real key: refuse to start (SPEC-22 FR-22-01)
        scoring.select()
        if settings.ai_scoring_live():
            log(f"spend cap {spend.cap()} USD, {spend.daily_cap()} USD a day")  # amounts are not secrets
    except (RuntimeError, ValueError) as exc:  # our own fixed messages, no values
        log(f"refusing to start: {exc}")
        sys.exit(2)
    log(status_line(settings.worker_dsn()))  # the migration ceiling, visible in docker compose logs
    last_heartbeat = 0.0
    last_retention = None
    while running:
        now = time.monotonic()
        if last_retention is None or now - last_retention >= RETENTION_SECONDS:
            retention_sweep()
            last_retention = now
        if now - last_heartbeat >= HEARTBEAT_SECONDS:
            log(f"heartbeat (outbox loop running, handlers: {', '.join(HANDLERS) or 'none yet'})")
            last_heartbeat = now
        try:
            busy = run_once()
        except Exception as exc:  # e.g. the database restarting: say what kind of error, then try again
            log(f"loop error ({type(exc).__name__})")
            if once:
                sys.exit(1)
            busy = 0
            time.sleep(1)
        if not busy:
            if once:
                break
            time.sleep(IDLE_SECONDS)  # short sleeps so SIGTERM stops us at once
    log("stopped")


if __name__ == "__main__":
    if "--now" in sys.argv[1:]:  # FR-14-12: moving the clock is for `python -m app.retention` only
        log("refusing to start: --now is not allowed in the worker (use python -m app.retention)")
        sys.exit(2)
    main(once="--once" in sys.argv[1:])
