"""The outbox: Postgres is the queue (CLAUDE.md). One table, `outbox`, and a worker loop that uses
SELECT ... FOR UPDATE SKIP LOCKED. Rows 02 and 03 reuse it for the hire hand-off and the placement webhook.

Every function takes a connection that already carries the tenant's settings (app.tenant_id, app.role),
so RLS decides which rows it can see. Nothing here knows which client a row belongs to.

How one row is handled (app/worker.py drives it):
  1. claim:   a LEASE. The row's next try time is pushed out (1 s, 2 s) and committed, so no other worker claims it
              while this one starts on it. attempts is not touched: a claim that never reaches the handler uses no try.
              Rows `pending` or `held` are claimed alike.
  1b. count:  one short statement that takes the row's lock (waiting at most LOCK_TIMEOUT) and adds 1 to attempts, then
              commits, BEFORE the handler runs. So a worker that dies mid-job has still used a try, and a lock that can't
              be had in time (a timeout) counts nothing: the row stays pending for a later pass. Not a failure.
  2. work:    lock the row (same timeout), run the handler, mark it done, commit: the handler's writes, its events and
              `done` land together or not at all. If this lock times out, the try is given back (release_attempt).
  3. failure: roll the work back, then record the failure in a new transaction. After MAX_ATTEMPTS the row is dead.

An attempt counts only when the handler actually runs (or was running when the worker died).

What a handler's run_job may return (row 02): nothing or Done(latency_ms) (the row is `done`), HELD (the client's
system is locked for now: `hold` parks the row as `held`, gives the try back and sets the next look), or Permanent(code)
(the failure won't pass by retrying: the row goes `dead` at once, after the one attempt already counted). It may also
raise: a Retry(code) or any other exception is an ordinary failed try (1 s, 2 s, then `dead` after MAX_ATTEMPTS).
Done, Permanent and Retry may carry the attempt's `latency_ms` (row 03): the worker writes it on the attempt's log line.

PII: the payload holds ids only, and last_error holds the exception's class name only. A database error message can
contain the offending value ("Key (email_norm)=(...)"), so a message is never stored or printed.
"""

from dataclasses import dataclass

import psycopg
from psycopg import errors
from psycopg.types.json import Jsonb

from app.core.locks import note_locks

# Wait before the next try, indexed by the attempt that just failed: fail → wait 1 s → fail → wait 2 s → fail → dead.
# The 4 s step is unused while MAX_ATTEMPTS = 3 (CLAUDE.md Rules, decided Dec 3).
BACKOFF = (1, 2, 4)
MAX_ATTEMPTS = 3
LOCK_TIMEOUT = "2s"  # the longest a worker waits for a row lock before it leaves the row for a later pass (FIX-02)


HELD = "held"  # returned by a handler: not a failure, not a try; see `hold`


@dataclass(frozen=True)
class Done:
    """Returned by a handler instead of None when the job called out and the call's time is worth logging: the row is
    `done`, exactly as for None. `latency_ms` is that call's round trip."""

    latency_ms: int | None = None


@dataclass(frozen=True)
class Permanent:
    """Returned by a handler: this failure won't pass by retrying (e.g. the client's system refused with a 4xx).
    `code` is a code, never a message or a value; it is kept as the row's last_error."""

    code: str
    latency_ms: int | None = None


class Retry(Exception):
    """Raised by a handler for a failure worth another try. `code` (e.g. "timeout", "http_503") is kept as the row's
    last_error instead of the exception's class name. Never put a message or a value in it."""

    def __init__(self, code: str, latency_ms: int | None = None):
        super().__init__(code)
        self.code = code
        self.latency_ms = latency_ms


@dataclass(frozen=True)
class Claimed:
    id: str
    kind: str
    payload: dict
    attempts: int  # tries used so far, NOT counting this one (begin_attempt adds it)


def enqueue(conn: psycopg.Connection, kind: str, idempotency_key: str, payload: dict) -> str | None:
    """Add a row in the caller's transaction. Returns its id, or None if the key already exists.
    The tenant comes from the session settings, so a caller can't enqueue for another tenant. After a transaction
    that set app.tenant_id locally, the setting reads back as '' (not NULL): nullif turns that into NULL, so with no
    tenant the insert is refused (RLS check; and the foreign key to `tenants` as the last line) instead of writing a tenant-less row."""
    row = conn.execute(
        """
        insert into outbox (tenant_id, kind, idempotency_key, payload)
        values (nullif(current_setting('app.tenant_id', true), ''), %s, %s, %s)
        on conflict (tenant_id, idempotency_key) do nothing
        returning id
        """,
        (kind, idempotency_key, Jsonb(payload)),
    ).fetchone()
    return str(row[0]) if row else None


def claim(conn: psycopg.Connection, kinds: list[str]) -> Claimed | None:
    """Step 1. Take the oldest due row of a kind we can handle and lease it: its next try time moves out by the backoff
    for the tries used so far. The caller commits at once. attempts is not changed here.
    SKIP LOCKED: a row another worker is claiming or working on is passed over, not waited for."""
    note_locks(conn, ("outbox row", None))  # which row isn't known yet; a claim is its own transaction
    row = conn.execute(
        """
        update outbox
           set next_try_at = now() + coalesce((%s::int[])[attempts + 1], %s) * interval '1 second',
               updated_at = now()
         where id = (
               select id from outbox
                where status in ('pending', 'held') and next_try_at <= now() and kind = any(%s)
                order by created_at
                limit 1
                for update skip locked)
        returning id, kind, payload, attempts
        """,
        (list(BACKOFF), BACKOFF[-1], kinds),
    ).fetchone()
    return Claimed(str(row[0]), row[1], row[2], row[3]) if row else None


class LockBusy(Exception):
    """The row's lock could not be had within LOCK_TIMEOUT. The transaction it happened in is aborted: the caller rolls
    it back (leaving a `with conn.transaction()` block does) and leaves the row pending. It is not a failure."""


def _wait_for_row(conn: psycopg.Connection, sql: str, params: tuple):
    """Run a statement that locks the row, waiting at most LOCK_TIMEOUT. Raises LockBusy on a timeout. The timeout is
    local to the transaction and the previous value is put back, so the handler's own statements are not limited by it."""
    previous = conn.execute("select current_setting('lock_timeout')").fetchone()[0]
    conn.execute("select set_config('lock_timeout', %s, true)", (LOCK_TIMEOUT,))
    try:
        row = conn.execute(sql, params).fetchone()
    except errors.LockNotAvailable:
        raise LockBusy() from None
    conn.execute("select set_config('lock_timeout', %s, true)", (previous,))
    return row


def begin_attempt(conn: psycopg.Connection, outbox_id: str) -> int | None:
    """Step 1b: count this try. The worker runs it in a transaction of its own and commits before the handler starts.
    The UPDATE takes the row's lock, so it waits for a rival's moment lock (see lock) but gives up after LOCK_TIMEOUT
    with LockBusy and counts nothing. Returns the new count, or None if the row is no longer pending (someone finished
    it first): nothing is counted then either."""
    note_locks(conn, ("outbox row", outbox_id))
    row = _wait_for_row(
        conn,
        "update outbox set attempts = attempts + 1, updated_at = now() where id = %s and status in ('pending', 'held') returning attempts",
        (outbox_id,),
    )
    return row[0] if row else None


def release_attempt(conn: psycopg.Connection, outbox_id: str) -> None:
    """Give a counted try back, because the handler never ran (the work lock timed out, or the row was finished first).
    Takes the lock like begin_attempt, so it can raise LockBusy too: the worker then logs it and the count stays."""
    note_locks(conn, ("outbox row", outbox_id))
    _wait_for_row(
        conn, "update outbox set attempts = greatest(attempts - 1, 0), updated_at = now() where id = %s returning 1", (outbox_id,)
    )


def lock(conn: psycopg.Connection, outbox_id: str) -> bool:
    """Step 2, first line. Lock the claimed row for the length of the work. False: it is no longer pending (someone
    finished it), so do nothing. Raises LockBusy if the lock takes longer than LOCK_TIMEOUT.
    This WAITS for the lock instead of skipping a locked row (FIX-02). Whoever holds the row at this moment is either a
    rival worker's claim query, which looked at the row, found it no longer due and keeps a lock on it until its own
    transaction ends (a moment), or a worker that really took it. Skipping would have read the first as the second:
    the job would never run. After the wait, `status = 'pending'` is checked again."""
    note_locks(conn, ("outbox row", outbox_id))
    return _wait_for_row(
        conn, "select 1 from outbox where id = %s and status in ('pending', 'held') for update", (outbox_id,)
    ) is not None


def hold(conn: psycopg.Connection, outbox_id: str, seconds: float) -> None:
    """The client's system is locked for now (SPEC-02 FR-02-05). Park the row as `held`, give back the try that was
    counted for this run (a hold is not a failure), and look again in `seconds`. A held row is claimed like a pending one."""
    conn.execute(
        """
        update outbox
           set status = 'held', attempts = greatest(attempts - 1, 0),
               next_try_at = now() + %s * interval '1 second', updated_at = now()
         where id = %s and status in ('pending', 'held')
        """,
        (seconds, outbox_id),
    )  # FIX-07: a row another worker finished (or marked dead) stays as it is


def finish(conn: psycopg.Connection, outbox_id: str) -> None:
    conn.execute("update outbox set status = 'done', updated_at = now() where id = %s and status in ('pending', 'held')",
                 (outbox_id,))  # FIX-07: never over a row another worker marked dead


def record_failure(conn: psycopg.Connection, outbox_id: str, error_code: str, give_up: bool = False) -> str:
    """Step 3. Keep the error code (a class name, never a message). The row goes dead after MAX_ATTEMPTS,
    or at once with give_up. The wait for the next try starts now (FIX-07: a slow try must not use it up). Returns the row's status afterwards: 'pending' (will retry) or 'dead', or 'skipped' if the row was no longer pending or held
    (FIX-09: another worker finished it, or marked it dead, while this try ran)."""
    row = conn.execute(
        """
        update outbox
           set last_error = %s,
               status = case when %s or attempts >= %s then 'dead' else status end,
               next_try_at = now() + coalesce((%s::int[])[attempts], %s) * interval '1 second',
               updated_at = now()
         where id = %s and status in ('pending', 'held')
        returning status
        """,
        (error_code, give_up, MAX_ATTEMPTS, list(BACKOFF), BACKOFF[-1], outbox_id),
    ).fetchone()
    return row[0] if row else "skipped"


def receive_once(conn: psycopg.Connection, kind: str, idempotency_key: str, payload: dict) -> tuple[str, str | None]:
    """A signed event from a client's ERP, in the inbound adapter's short transaction (the reply waits for it: one
    insert, or one locked read). Returns (outcome, outbox id):
      ("accepted", id)  a new event id: one outbox row, the worker does the work.
      ("duplicate", None)  the id is known and its row is pending, running or done: nothing changes.
      ("requeued", id)  the id is known, its row is DEAD and the body is the same as the first time: that row is reset
                        (attempts 0, due now). This is how the ERP's Resend recovers failed work; the caller says so.
      ("mismatch", None)  the id is known, its row is dead, and the body differs: nothing changes (the caller answers 409).
    The row is locked while it is checked, so two Resends at once requeue it once; the second sees it pending."""
    new_id = enqueue(conn, kind, idempotency_key, payload)
    if new_id is not None:
        return "accepted", new_id
    note_locks(conn, ("outbox row", idempotency_key))
    row = conn.execute(
        "select id::text, status, payload from outbox where idempotency_key = %s and kind = %s for update",
        (idempotency_key, kind),
    ).fetchone()
    if row is None or row[1] != "dead":
        return "duplicate", None
    if row[2] != payload:
        return "mismatch", None
    reset(conn, row[0])
    return "requeued", row[0]


def reset(conn: psycopg.Connection, outbox_id: str) -> bool:
    """Retry (C-02-006b): a dead row goes back to pending with a fresh set of tries, under the same key.
    False if the row isn't dead (nothing changes)."""
    return conn.execute(
        """
        update outbox
           set status = 'pending', attempts = 0, last_error = null, next_try_at = now(), updated_at = now()
         where id = %s and status = 'dead'
        returning id
        """,
        (outbox_id,),
    ).fetchone() is not None
