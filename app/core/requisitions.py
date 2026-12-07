"""Requisitions and their approval (row 10, SPEC-10 FR-10-04…06, 14). Client-neutral.

Who must approve comes from the tenant's ApprovalPort (`steps()`, `step_for(role)`); whether a branch exists from its
HcmDirectoryPort (`check_branch`). The database adds what the code can't be trusted with: the step must be the login
role's (approval_steps), the actor and the time come from triggers, and decisions are append-only (migration 013).

A decision runs under the requisition row's lock (rank 0, first in the one lock order), so two approvers at once are
ordered: the second reads the first's decision and only one of them opens the requisition.
"""

import re
import uuid

import psycopg

from app.core.events import REQUISITION_REJECT_REASONS, emit
from app.core.locks import lock_for_update

TITLE_MAX = 120
HEADCOUNT_MAX = 50
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# The database's own refusals of a decision insert (migration 013), by the trigger's fixed message or the step policy's
# name. Each becomes a code, so it is recorded like any other refusal (Hoang, C-10-004 approval).
DB_REFUSALS = {
    "the requester cannot decide on their own requisition": "requester_cannot_decide",
    "one actor cannot approve two steps of a requisition": "same_actor_twice",
    'new row violates row-level security policy "approver_step_is_the_login_roles"': "step_not_allowed",
}


def _db_refusal(exc: psycopg.Error) -> str | None:
    message = (exc.diag.message_primary or "") if exc.diag else ""
    return next((code for text, code in DB_REFUSALS.items() if message.startswith(text)), None)


class Refused(Exception):
    """A request the rules refuse. `code`: title_invalid, headcount_invalid, branch_code_missing, branch_code_unknown
    (create); not_an_approver, already_decided, not_pending, reason_required, not_found (decide)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def create(conn, approval, directory, *, title: str, headcount: int, branch_code: str | None,
           ui_trigger: str = "requisition_form") -> str:
    """A requisition in the caller's tenant and pod, `pending_approval` (or `open` if the tenant has no steps).
    Raises Refused for a bad field and DirectoryUnavailable if the branch can't be checked. Returns its id."""
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= TITLE_MAX or CONTROL.search(title):
        raise Refused("title_invalid")
    if not isinstance(headcount, int) or isinstance(headcount, bool) or not 1 <= headcount <= HEADCOUNT_MAX:
        raise Refused("headcount_invalid")
    check = directory.check_branch(branch_code)
    if not check.ok:
        raise Refused(check.reason)
    steps = approval.steps()
    rid, source = conn.execute(
        "insert into requisitions (tenant_id, pod_id, title, headcount, branch_code, source, status, opened_at)"
        " values (nullif(current_setting('app.tenant_id', true), ''), nullif(current_setting('app.pod_id', true), ''),"
        " %s, %s, %s, 'app', %s, case when %s then clock_timestamp() end) returning id::text, source",
        (title.strip(), headcount, (branch_code or "").strip() or None, "pending_approval" if steps else "open", not steps),
    ).fetchone()
    emit(conn, "requisition_created", ui_trigger, {"requisition_id": rid, "source": source, "steps": len(steps)})
    if not steps:
        emit(conn, "requisition_opened", ui_trigger, {"requisition_id": rid, "source": source, "duration_sec": 0})
    return rid


def _refuse(conn, rid: str, code: str, ui_trigger: str):
    """Record the refusal in the caller's transaction, then raise. The caller catches Refused inside its transaction,
    so the event commits (as app/web/shortlists.py does)."""
    emit(conn, "requisition_decision_refused", ui_trigger, {"requisition_id": rid, "code": code})
    raise Refused(code)


def decide(conn, approval, requisition_id: str, *, role: str, decision: str, reason: str | None = None,
           ui_trigger: str = "requisition_decision") -> str:
    """Record `decision` ('approve' or 'reject', a reject with a reason code) on the step `role` decides, then move the
    requisition: any reject → rejected; every step approved → open; otherwise still pending_approval. Returns the new
    status. Raises Refused (with its event written, except not_found), including the database's own refusals (DB_REFUSALS):
    a step that isn't the login role's, the requester deciding, one actor approving two steps."""
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    try:
        rid = str(uuid.UUID(str(requisition_id)))
    except ValueError:
        raise Refused("not_found") from None
    step = approval.step_for(role)
    if step is None:
        _refuse(conn, rid, "not_an_approver", ui_trigger)
    lock_for_update(conn, requisition_id=rid)
    row = conn.execute("select status, source from requisitions where id = %s", (rid,)).fetchone()
    if row is None:  # another pod's or tenant's: RLS hides it, so missing and hidden look the same
        raise Refused("not_found")
    status, source = row
    if status != "pending_approval":
        _refuse(conn, rid, "not_pending", ui_trigger)
    if decision == "reject" and reason not in REQUISITION_REJECT_REASONS:
        _refuse(conn, rid, "reason_required", ui_trigger)
    if conn.execute("select 1 from requisition_decisions where requisition_id = %s and step = %s", (rid, step)).fetchone():
        _refuse(conn, rid, "already_decided", ui_trigger)

    reason = reason if decision == "reject" else None
    try:
        with conn.transaction():  # a savepoint: a refusal by the database undoes only the insert, so its event still commits
            conn.execute(
                "insert into requisition_decisions (tenant_id, pod_id, requisition_id, step, decision, reason)"
                " select tenant_id, pod_id, id, %s, %s, %s from requisitions where id = %s",
                (step, decision, reason, rid),
            )
    except (psycopg.errors.CheckViolation, psycopg.errors.InsufficientPrivilege) as exc:
        code = _db_refusal(exc)
        if code is None:
            raise
        _refuse(conn, rid, code, ui_trigger)
    emit(conn, "requisition_decision_recorded", ui_trigger,
         {"requisition_id": rid, "step": step, "decision": decision, **({"reason": reason} if reason else {})})

    if decision == "reject":
        conn.execute("update requisitions set status = 'rejected', closed_at = clock_timestamp() where id = %s", (rid,))
        emit(conn, "requisition_rejected", ui_trigger, {"requisition_id": rid, "step": step})
        return "rejected"
    approved = {s for (s,) in conn.execute(
        "select step from requisition_decisions where requisition_id = %s and decision = 'approve'", (rid,))}
    if not set(approval.steps()) <= approved:
        return "pending_approval"
    (duration,) = conn.execute(
        "update requisitions set status = 'open', opened_at = clock_timestamp() where id = %s"
        " returning extract(epoch from opened_at - created_at)::float8", (rid,),
    ).fetchone()
    emit(conn, "requisition_opened", ui_trigger, {"requisition_id": rid, "source": source, "duration_sec": max(duration, 0)})
    return "open"
