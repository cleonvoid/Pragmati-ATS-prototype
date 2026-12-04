"""The one place that locks candidate and hire rows (CLAUDE.md Rules: one lock order for rows).

Order, everywhere: outbox row → candidate row → hire row → submittals. A transaction takes only the rows it needs, in
that order, and never goes back to an earlier one. `lock_for_update` makes the middle of that order structural: it
always locks the candidate first, then (if asked) the hire. Every `select … for update` on `candidates` or `hires` in
the app is in this function; tests/test_lock_order.py scans the source and fails on any other.

Why it holds: while a transaction holds a candidate's row, no other path can lock that candidate's hire, because each
of them must take the candidate first. So two transactions can't each hold one of the pair and wait for the other.

Paths: Confirm, Record placement, Cancel and Log contact call it first. Retry and the worker (hand-off, and recording a
dead hand-off) hold their outbox row, then call it. Plain `update`s of these tables come after it in every path.
"""

from dataclasses import dataclass

# Tests only (tests/test_lock_order.py): called with the connection as lock_for_update starts, before the candidate
# lock. For the worker and Retry that is just after their first lock (the outbox row), so a test can pause one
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


def lock_for_update(conn, candidate_id: str, hire_id: str | None = None) -> LockedCandidate | None:
    """Lock the candidate's row, then the hire's (if `hire_id` is given), for the rest of the transaction. A second
    caller waits at the candidate until the first one commits, then reads the new values.

    Returns the candidate, or None if the viewer can't see it (RLS: missing and hidden look the same). A hire that isn't
    visible, or isn't this candidate's, is simply not locked: the caller's own read of the hire then finds nothing."""
    if before_locking is not None:
        before_locking(conn)
    row = conn.execute(
        "select id::text, tenant_id, availability, available_from from candidates where id = %s for update",
        (str(candidate_id),),
    ).fetchone()
    if row is None:
        return None
    if hire_id is not None:
        conn.execute("select 1 from hires where id = %s and candidate_id = %s for update", (str(hire_id), row[0]))
    return LockedCandidate(*row)
