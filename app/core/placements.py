"""The placement lock (SPEC-03 FR-03-06, 07, 14; CLAUDE.md "The placement lock follows availability"). Client-neutral.

When a tenant's hires place the candidate (the web layer passes `locks_candidate=True`; this module never reads config),
confirming a hire also, in the same transaction:
  - withdraws every OTHER pod's active submittal for the candidate (one `submittal_withdrawn` event each),
  - turns this pod's active submittal into the `placed` one (or adds one), keeping the hire's id and the candidate's
    availability from before, so a Cancel can put it back,
  - sets the candidate's availability to `placed`.
While a candidate is `placed`, no pod can submit (Log contact) or place them. A roll-off (availability.run_release) or a
Cancel of the placement lifts it.

Lock order, everywhere (CLAUDE.md Rules): outbox row → candidate row → hire row → submittals. Each path takes only the
ones it needs, in that order: Confirm, Record placement, Cancel and Log contact take the candidate with `lock_candidate`
before the hire or any submittal; the worker takes its outbox row first, then the hire (hand-off) or the candidate
(roll-off); Retry takes the dead outbox row before the hire. Inserting a NEW outbox row (Confirm queuing a hand-off) locks
no existing row. One order means no two transactions can wait on each other in a circle: no deadlock.

"This pod" is the connection's own `app.pod_id`, set by the inbound adapter, so a caller can't act for another pod.
"""

from app.core.events import emit

PLACED = "placed"
MY_POD = "nullif(current_setting('app.pod_id', true), '')"


def lock_candidate(conn, candidate_id: str) -> tuple[str | None, object] | None:
    """Lock the candidate's row for the rest of the transaction and return (availability, available_from), or None if
    the viewer can't see the candidate. A second caller waits here until the first one commits, then reads the new
    values."""
    return conn.execute(
        "select availability, available_from from candidates where id = %s for update", (candidate_id,)
    ).fetchone()


def is_placed(availability: str | None) -> bool:
    return availability == PLACED


def block(conn, candidate_id: str, ui_trigger: str) -> None:
    """A submit or placement was refused because the candidate is taken. The event names the pod that tried (stored
    only; the console shows other pods as "another-pod")."""
    (pod_id,) = conn.execute(f"select {MY_POD}").fetchone()
    emit(conn, "submittal_collision_blocked", ui_trigger, {"candidate_id": candidate_id, "pod_id": pod_id})


def place(conn, candidate_id: str, hire_id: str, availability_before: str | None, available_from_before,
          ui_trigger: str) -> None:
    """Steps (3) to (5) of FR-03-06. The caller holds the candidate's row lock and has checked it isn't placed."""
    withdrawn = conn.execute(
        f"""
        update submittals set status = 'withdrawn', updated_at = now()
         where candidate_id = %s and status = 'active' and pod_id <> {MY_POD}
        returning id::text, pod_id
        """,
        (candidate_id,),
    ).fetchall()
    for submittal_id, pod_id in withdrawn:
        emit(conn, "submittal_withdrawn", ui_trigger,
             {"submittal_id": submittal_id, "candidate_id": candidate_id, "pod_id": pod_id})

    values = (hire_id, availability_before, available_from_before)
    mine = conn.execute(
        f"""
        update submittals set status = 'placed', hire_id = %s, availability_before = %s, available_from_before = %s,
               updated_at = now()
         where candidate_id = %s and status = 'active' and pod_id = {MY_POD}
        returning id
        """,
        (*values, candidate_id),
    ).fetchone()
    if mine is None:  # this pod never submitted the candidate: the placement still gets its submittal
        conn.execute(
            f"""
            insert into submittals (tenant_id, candidate_id, pod_id, status, hire_id, availability_before, available_from_before)
            values (nullif(current_setting('app.tenant_id', true), ''), %s, {MY_POD}, 'placed', %s, %s, %s)
            """,
            (candidate_id, *values),
        )

    conn.execute(
        "update candidates set availability = 'placed', available_from = null, updated_at = now() where id = %s",
        (candidate_id,),
    )


def release(conn, hire_id: str) -> None:
    """Cancel lifts the lock (FR-03-14): the hire's `placed` submittal is withdrawn and the candidate's availability and
    date go back to what the submittal kept. A hire without a placed submittal (any hire of a tenant whose hires never place) changes nothing.
    Other pods' withdrawn submittals stay withdrawn. The caller holds the candidate's row lock."""
    row = conn.execute(
        """
        update submittals set status = 'withdrawn', updated_at = now()
         where hire_id = %s and status = 'placed'
        returning candidate_id, availability_before, available_from_before
        """,
        (hire_id,),
    ).fetchone()
    if row is None:
        return
    candidate_id, availability, available_from = row
    conn.execute(
        "update candidates set availability = %s, available_from = %s, updated_at = now() where id = %s",
        (availability, available_from, candidate_id),
    )
