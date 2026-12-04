"""The outbox: Postgres is the queue (CLAUDE.md). One table, `outbox`, and a worker loop that uses
SELECT ... FOR UPDATE SKIP LOCKED. Rows 02 and 03 reuse it for the PeopleCore hand-off and the Bench ERP webhook.

Every function takes a connection that already carries the tenant's settings (app.tenant_id, app.role),
so RLS decides which rows it can see. Nothing here knows which client a row belongs to.

How one row is handled (app/worker.py drives it):
  1. claim:   attempts + 1 and the next try time are written and COMMITTED before any work. So a worker that
              crashes mid-job has still used an attempt, and a second worker can't take the row for 1 s or more.
  2. work:    lock the row (waiting out a rival claim's moment lock), run the handler, mark it done, commit: the handler's writes, its events
              and `done` land together or not at all.
  3. failure: roll the work back, then record the failure in a new transaction. After MAX_ATTEMPTS the row is dead.

PII: the payload holds ids only, and last_error holds the exception's class name only. A database error message can
contain the offending value ("Key (email_norm)=(...)"), so a message is never stored or printed.
"""

from dataclasses import dataclass

import psycopg
from psycopg.types.json import Jsonb

# Wait before the next try, indexed by the attempt that just failed: fail → wait 1 s → fail → wait 2 s → fail → dead.
# The 4 s step is unused while MAX_ATTEMPTS = 3 (CLAUDE.md Rules, decided Dec 3).
BACKOFF = (1, 2, 4)
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Claimed:
    id: str
    kind: str
    payload: dict
    attempts: int  # including this one


def enqueue(conn: psycopg.Connection, kind: str, idempotency_key: str, payload: dict) -> str | None:
    """Add a row in the caller's transaction. Returns its id, or None if the key already exists.
    The tenant comes from the session settings, so a caller can't enqueue for another tenant. After a transaction
    that set app.tenant_id locally, the setting reads back as '' (not NULL): nullif turns that into NULL, so with no
    tenant the insert is refused (RLS check; and the foreign key to `tenants` as the last line) instead of writing a tenant-less row."""
    row = conn.execute(
        """
        insert into outbox (tenant_id, kind, idempotency_key, payload)
        values (nullif(current_setting('app.tenant_id', true), ''), %s, %s, %s)
        on conflict (idempotency_key) do nothing
        returning id
        """,
        (kind, idempotency_key, Jsonb(payload)),
    ).fetchone()
    return str(row[0]) if row else None


def claim(conn: psycopg.Connection, kinds: list[str]) -> Claimed | None:
    """Step 1. Take the oldest due row of a kind we can handle and count the attempt. The caller commits at once.
    SKIP LOCKED: a row another worker is claiming or working on is passed over, not waited for."""
    row = conn.execute(
        """
        update outbox
           set attempts = attempts + 1,
               next_try_at = now() + coalesce((%s::int[])[attempts + 1], %s) * interval '1 second',
               updated_at = now()
         where id = (
               select id from outbox
                where status = 'pending' and next_try_at <= now() and kind = any(%s)
                order by created_at
                limit 1
                for update skip locked)
        returning id, kind, payload, attempts
        """,
        (list(BACKOFF), BACKOFF[-1], kinds),
    ).fetchone()
    return Claimed(str(row[0]), row[1], row[2], row[3]) if row else None


def lock(conn: psycopg.Connection, outbox_id: str) -> bool:
    """Step 2, first line. Lock the claimed row for the length of the work. False: it is no longer pending (someone
    finished it), so do nothing.
    This WAITS for the lock instead of skipping a locked row (FIX-02). Whoever holds the row at this moment is either a
    rival worker's claim query, which looked at the row, found it no longer due and keeps a lock on it until its own
    transaction ends (a moment), or a worker that really took it. Skipping would have read the first as the second:
    the attempt would be used and the job never run. After the wait, `status = 'pending'` is checked again."""
    return conn.execute(
        "select 1 from outbox where id = %s and status = 'pending' for update", (outbox_id,)
    ).fetchone() is not None


def finish(conn: psycopg.Connection, outbox_id: str) -> None:
    conn.execute("update outbox set status = 'done', updated_at = now() where id = %s", (outbox_id,))


def record_failure(conn: psycopg.Connection, outbox_id: str, error_code: str, give_up: bool = False) -> str:
    """Step 3. Keep the error code (a class name, never a message). The row goes dead after MAX_ATTEMPTS,
    or at once with give_up. Returns the row's status afterwards: 'pending' (will retry) or 'dead'."""
    return conn.execute(
        """
        update outbox
           set last_error = %s,
               status = case when %s or attempts >= %s then 'dead' else status end,
               updated_at = now()
         where id = %s
        returning status
        """,
        (error_code, give_up, MAX_ATTEMPTS, outbox_id),
    ).fetchone()[0]
