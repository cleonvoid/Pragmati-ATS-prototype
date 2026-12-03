"""`python -m app.worker`: the background worker, its own Compose service.

It polls the outbox for every tenant, as its own DB role `pragmati_worker` with app.role = 'system'. That role is
the only one RLS honours `system` for, and every policy still has its tenant clause, so a connection sees one tenant
at a time. The worker is the composition root: it knows which handler serves which outbox kind, so app/core never
imports an adapter.

A handler is an object with  run_job(conn, payload)  and  on_dead(conn, payload), and optionally  start(conn, payload):
start runs in its own short transaction, committed before run_job begins, so what it writes (a job's `running`)
survives a crash or rollback of the work.
Log lines carry ids, kinds and counts only. Never str(exc) or a traceback: a database error message can contain
personal data ("Key (email_norm)=(...)").
"""

import signal
import time

import psycopg

from app import settings
from app.adapters.inbound import unified_import
from app.config.tenants import TENANTS
from app.core import outbox

HEARTBEAT_SECONDS = 5
IDLE_SECONDS = 0.3
running = True

# outbox kind -> handler. Each roadmap row adds its own:
#   row 01: "import.parse" → app.adapters.inbound.unified_import (C-01-007b)
HANDLERS: dict = {"import.parse": unified_import}


def stop(signum, frame):
    global running
    running = False


def set_system_context(conn: psycopg.Connection, tenant_id: str) -> None:
    """The settings RLS reads, for this transaction only (set_config(..., true))."""
    conn.execute("select set_config('app.tenant_id', %s, true)", (tenant_id,))
    conn.execute("select set_config('app.role', 'system', true)")


def log(message: str) -> None:
    print(f"worker: {message}", flush=True)


def process_one(conn: psycopg.Connection, tenant_id: str, handlers: dict) -> int:
    """Claim and handle at most one due row of this tenant. Returns 1 if a row was claimed, else 0."""
    with conn.transaction():  # 1. claim, committed before any work
        set_system_context(conn, tenant_id)
        row = outbox.claim(conn, list(handlers))
    if row is None:
        return 0

    handler = handlers[row.kind]
    if row.attempts > outbox.MAX_ATTEMPTS:
        # A worker died on the last try: it counted the attempt but never recorded the failure.
        fail(conn, tenant_id, row, handler, "WorkerCrashed", give_up=True)
        return 1
    try:
        start = getattr(handler, "start", None)
        if start is not None:
            with conn.transaction():  # 1b. a short transaction of its own, committed before the work starts
                set_system_context(conn, tenant_id)
                start(conn, row.payload)
        with conn.transaction():  # 2. work: the handler's writes, its events and `done` commit together
            set_system_context(conn, tenant_id)
            if not outbox.lock(conn, row.id):
                return 1
            handler.run_job(conn, row.payload)
            outbox.finish(conn, row.id)
        log(f"{row.kind} {row.id} done (attempt {row.attempts})")
    except Exception as exc:  # the work rolled back; keep only the class name
        fail(conn, tenant_id, row, handler, type(exc).__name__)
    return 1


def fail(conn: psycopg.Connection, tenant_id: str, row: outbox.Claimed, handler, error_code: str, give_up=False) -> None:
    """3. Record the failure in a new transaction; after the last attempt the row is dead and on_dead runs."""
    with conn.transaction():
        set_system_context(conn, tenant_id)
        status = outbox.record_failure(conn, row.id, error_code, give_up)
        if status == "dead":
            try:
                with conn.transaction():  # a savepoint: a broken on_dead must not undo the dead mark
                    handler.on_dead(conn, row.payload)
            except Exception as exc:
                log(f"{row.kind} {row.id} on_dead failed ({type(exc).__name__})")
    log(f"{row.kind} {row.id} {'dead' if status == 'dead' else 'failed, will retry'} "
        f"(attempt {row.attempts}, {error_code})")


def run_once(handlers: dict | None = None) -> int:
    """One pass over every tenant: claim and handle at most one due row each. Returns how many rows were claimed.
    handlers=None uses HANDLERS (tests pass their own)."""
    handlers = HANDLERS if handlers is None else handlers
    if not handlers:
        return 0
    handled = 0
    with psycopg.connect(settings.worker_dsn()) as conn:
        for tenant_id in TENANTS:
            handled += process_one(conn, tenant_id, handlers)
    return handled


def main() -> None:
    signal.signal(signal.SIGTERM, stop)  # docker compose stop
    signal.signal(signal.SIGINT, stop)   # Ctrl+C
    log("started")
    last_heartbeat = 0.0
    while running:
        now = time.monotonic()
        if now - last_heartbeat >= HEARTBEAT_SECONDS:
            log(f"heartbeat (outbox loop running, handlers: {', '.join(HANDLERS) or 'none yet'})")
            last_heartbeat = now
        try:
            busy = run_once()
        except Exception as exc:  # e.g. the database restarting: say what kind of error, then try again
            log(f"loop error ({type(exc).__name__})")
            busy = 0
            time.sleep(1)
        if not busy:
            time.sleep(IDLE_SECONDS)  # short sleeps so SIGTERM stops us at once
    log("stopped")


if __name__ == "__main__":
    main()
