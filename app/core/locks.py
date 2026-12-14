"""The one place that locks shortlist, guest link, import, candidate and hire rows (CLAUDE.md Rules: one lock order for rows).

Order, everywhere: requisition row (row 10) → offer → shortlist row → guest link row → outbox row → job posting → import job (FIX-09) → import row → candidate row → hire row → submittals
→ screening result → scoring reservation → scoring ledger (row 15) → screening run (FIX-05) → interview. A transaction takes only the rows it
needs, in that order, and never goes back to an earlier one. `lock_for_update` makes the middle of that order
structural: it always locks the import row first, then the candidate, then the hire (each only if asked). Every
`select … for update` on `import_rows`, `candidates` or `hires` in the app is in this function; tests/test_lock_order.py
scans the source and fails on any other.

Why it holds: while a transaction holds a candidate's row, no other path can lock that candidate's hire, because each
of them must take the candidate first. So two transactions can't each hold one of the pair and wait for the other.

Paths: Confirm, Record placement, Cancel and Log contact call it first. Retry and the worker (hand-off, and recording a
dead hand-off) hold their outbox row, then call it. Discard (and, from C-05-004/005, the fix POST and the worker's
`import.fix_row`) lock their import row through it. Plain `update`s of these tables come after it in every path.

Row 09: a sharer's add item, remove item and create link take the shortlist row; revoke takes the shortlist and then the
link in one call. A guest request takes only its link row (the guest role can't lock a shortlist row at all). No path
takes a link and then a shortlist (tests/test_lock_order.py).
"""

import weakref
from dataclasses import dataclass

# Tests only (tests/test_lock_order.py): called with the connection as lock_for_update starts, before any lock. For the worker and Retry that is just after their first lock (the outbox row), so a test can pause one
# transaction there and interleave another. Always None in the app.
before_locking = None


# The runtime check (Hoang, C-09-003 approval): each kind of row has a rank in the one lock order. lock_for_update, and
# note_locks for the locks taken elsewhere (the outbox row, 3, by the outbox module, Retry and the roll-off receive;
# submittals, 7, by their updates in placements and availability; Hoang, C-09-004 approval), remember per connection and
# transaction the highest rank locked and refuse a lower one before taking it, unless it is a row this transaction already holds (re-locking a held
# row never waits, so it can't close a cycle). The transaction is told apart by its id: a row lock always gives the
# transaction one, so a new transaction on the same connection starts again.
# Not tracked: any other plain UPDATE (it locks its rows too); the rule for those is KL-03-02 (CLAUDE.md).
# Row 15 (Hoang, C-15-004 STOP): screening result (C-15-006's claim), scoring reservation, scoring ledger, after the rest;
# reported through note_locks by app/core/screening.py and app/core/spend.py. The worker's screening path locks no import
# row, candidate or hire (mask() only reads), so outbox row → screening result holds. FIX-14: start_run (requisition,
# then its candidates) and pool.add_note lock candidates, so an erasure in flight commits before they write.
# FIX-05: the screening run row (14) comes after the result: finish_run_if_done locks it after the result (and any settle) of its
# transaction, as every other path that writes the run already did (store → finish, _halt, retry_run).
# FIX-09 (Hoang, Dec 12): the import job row (6) after the outbox row and before the import rows: the worker's import.parse
# holds its outbox row, then its job, then rows and candidates; an erasure locks the stale jobs it may cancel before its rows.
RANKS = {"requisition": 0, "offer": 1, "shortlist": 2, "guest link": 3, "outbox row": 4, "job posting": 5, "import job": 6,
         "import row": 7, "candidate": 8, "hire": 9, "submittals": 10, "screening result": 11, "scoring reservation": 12,
         "scoring ledger": 13, "screening run": 14, "interview": 15}
_taken = weakref.WeakKeyDictionary()  # connection -> (transaction id, (highest rank, its kind), {(kind, row id) held})


class LockOrderViolation(RuntimeError):
    """A lock that comes earlier in the order was asked for after a later one in the same transaction."""


def _check_order(conn, xid: str, asked: list[tuple[str, str]]) -> None:
    """Raise before any lock is taken if this call breaks the order; otherwise remember what it locks."""
    held_xid, highest, rows = _taken.get(conn, (None, (-1, ""), set()))  # -1: below the requisition row's rank 0
    if held_xid != xid:
        highest, rows = (-1, ""), set()
    for kind, row_id in asked:
        if RANKS[kind] < highest[0] and (kind, row_id) not in rows:
            raise LockOrderViolation(f"{kind} row asked for after a {highest[1]} row in the same transaction")
        highest = max(highest, (RANKS[kind], kind))
    _taken[conn] = (xid, highest, rows | set(asked))


def note_locks(conn, *rows: tuple[str, str | None]) -> None:
    """Report locks taken outside lock_for_update, as (kind, row id) pairs, right before the statement that takes them:
    raises LockOrderViolation if they break the order, and remembers them otherwise."""
    xid = conn.execute("select pg_current_xact_id()::text").fetchone()[0]
    _check_order(conn, xid, [(kind, str(row_id)) for kind, row_id in rows])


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
    conn, candidate_id: str | None = None, hire_id: str | None = None, *, import_row_id: str | None = None,
    shortlist_id: str | None = None, link_id: str | None = None, requisition_id: str | None = None,
    offer_id: str | None = None,
    interview_id: str | None = None,
    posting_id: str | None = None,
) -> LockedCandidate | None:
    """Lock, for the rest of the transaction and in this order: the shortlist row, the guest link row, the import row
    (each if its id is given), the candidate (if `candidate_id` is given), then the hire (if `hire_id` is given too). A second caller waits at the
    first row they share until the first caller commits, then reads the new values.

    The shortlist, link and import rows: RLS decides as for the import row below; the caller reads its row itself, after this.

    The import row: Postgres applies the UPDATE policies to `for update`, so a row this viewer may not change (another
    pod's job, SPEC-05 FR-05-13) or can't see is simply not locked. The caller reads its import row itself, after this.

    Returns the candidate, or None if no candidate was asked for or the viewer can't see it (RLS: missing and hidden
    look the same). A hire is locked only with its candidate: one that isn't visible, or isn't this candidate's, is
    simply not locked, and the caller's own read of the hire then finds nothing."""
    if before_locking is not None:
        before_locking(conn)
    # note_locks reads pg_current_xact_id(), which assigns the id now if needed; the first lock would assign one anyway.
    note_locks(conn, *[(kind, given) for kind, given in (
        ("requisition", requisition_id), ("offer", offer_id), ("shortlist", shortlist_id), ("guest link", link_id),
        ("job posting", posting_id), ("import row", import_row_id), ("candidate", candidate_id),
        ("hire", hire_id if candidate_id is not None else None), ("interview", interview_id)) if given is not None])
    if requisition_id is not None:  # row 10: rank 0, before everything else
        conn.execute("select 1 from requisitions where id = %s for update", (str(requisition_id),))
    if offer_id is not None:  # row 12: rank 1, before candidate/hire so accept -> hires.record_offer is monotonic
        conn.execute("select 1 from offers where id = %s for update", (str(offer_id),))
    if shortlist_id is not None:
        conn.execute("select 1 from shortlists where id = %s for update", (str(shortlist_id),))
    if link_id is not None:
        conn.execute("select 1 from guest_links where id = %s for update", (str(link_id),))
    if posting_id is not None:  # row 13: rank 5, right after outbox row (4)
        conn.execute("select 1 from job_postings where id = %s for update", (str(posting_id),))
    if import_row_id is not None:
        conn.execute("select 1 from import_rows where id = %s for update", (str(import_row_id),))
    locked_candidate = None
    if candidate_id is not None:
        row = conn.execute(
            "select id::text, tenant_id, availability, available_from from candidates where id = %s for update",
            (str(candidate_id),),
        ).fetchone()
        if row is not None:
            if hire_id is not None:
                conn.execute("select 1 from hires where id = %s and candidate_id = %s for update", (str(hire_id), row[0]))
            locked_candidate = LockedCandidate(*row)
    if interview_id is not None:  # row 11: rank 15, after everything else
        conn.execute("select 1 from interviews where id = %s for update", (str(interview_id),))
    return locked_candidate
