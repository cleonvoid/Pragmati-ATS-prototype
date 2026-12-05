"""The one place that locks import, candidate and hire rows (CLAUDE.md Rules: one lock order for rows).

Order, everywhere: outbox row → import row → candidate row → hire row → submittals. A transaction takes only the rows it
needs, in that order, and never goes back to an earlier one. `lock_for_update` makes the middle of that order
structural: it always locks the import row first, then the candidate, then the hire (each only if asked). Every
`select … for update` on `import_rows`, `candidates` or `hires` in the app is in this function; tests/test_lock_order.py
scans the source and fails on any other.

Why it holds: while a transaction holds a candidate's row, no other path can lock that candidate's hire, because each
of them must take the candidate first. So two transactions can't each hold one of the pair and wait for the other.

Paths: Confirm, Record placement, Cancel and Log contact call it first. Retry and the worker (hand-off, and recording a
dead hand-off) hold their outbox row, then call it. Discard (and, from C-05-004/005, the fix POST and the worker's
`import.fix_row`) lock their import row through it. Plain `update`s of these tables come after it in every path.
"""

from dataclasses import dataclass

# Tests only (tests/test_lock_order.py): called with the connection as lock_for_update starts, before any lock. For the worker and Retry that is just after their first lock (the outbox row), so a test can pause one
# transaction there and interleave another. Always None in the app.
before_locking = None


@dataclass(frozen=True)
class LockedCandidate:
    id: str
    tenant_id: str
    availability: str | None
    available_from: object  # a date or None


def candidate_of(conn, hire_id: str) -> str | None:
    """The candidate a hire belongs to (no lock), or None if the viewer can't see the hire. A hire never changes
    candidate, so this can be read before the locks are taken."""
    row = conn.execute("select candidate_id::text from hires where id = %s", (str(hire_id),)).fetchone()
    return row[0] if row else None


def lock_for_update(
    conn, candidate_id: str | None = None, hire_id: str | None = None, *, import_row_id: str | None = None
) -> LockedCandidate | None:
    """Lock, for the rest of the transaction and in this order: the import row (if `import_row_id` is given), the
    candidate (if `candidate_id` is given), then the hire (if `hire_id` is given too). A second caller waits at the
    first row they share until the first caller commits, then reads the new values.

    The import row: Postgres applies the UPDATE policies to `for update`, so a row this viewer may not change (another
    pod's job, SPEC-05 FR-05-13) or can't see is simply not locked. The caller reads its import row itself, after this.

    Returns the candidate, or None if no candidate was asked for or the viewer can't see it (RLS: missing and hidden
    look the same). A hire is locked only with its candidate: one that isn't visible, or isn't this candidate's, is
    simply not locked, and the caller's own read of the hire then finds nothing."""
    if before_locking is not None:
        before_locking(conn)
    if import_row_id is not None:
        conn.execute("select 1 from import_rows where id = %s for update", (str(import_row_id),))
    if candidate_id is None:
        return None
    row = conn.execute(
        "select id::text, tenant_id, availability, available_from from candidates where id = %s for update",
        (str(candidate_id),),
    ).fetchone()
    if row is None:
        return None
    if hire_id is not None:
        conn.execute("select 1 from hires where id = %s and candidate_id = %s for update", (str(hire_id), row[0]))
    return LockedCandidate(*row)
