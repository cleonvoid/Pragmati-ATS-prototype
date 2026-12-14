"""Client-neutral offers, immutable counter-offer versions, dual sign-off via ApprovalPort,
and single-path acceptance through the existing hires core (row 12, SPEC-12).

Zero tenant names or client-system names live here (tests/test_no_core_branching.py).
All amounts are integer minor/major units (bigint, never floats).
An accepted offer calls `hires.record_offer()` in the same transaction under lock order
`offer (1) -> candidate (6) -> hire (7) -> submittals (8)` — zero second hire path.
"""

from datetime import date
import re
import uuid

import psycopg
from psycopg import errors

from app.core import hires
from app.core.events import (
    OFFER_CHANGE_REASONS,
    OFFER_CLOSE_STATUSES,
    OFFER_DECISIONS,
    OFFER_REJECT_REASONS,
    emit,
)
from app.core.locks import lock_for_update

CONTROL = re.compile(r"[\x00-\x1f\x7f]")
ACTIVE_OFFER_INDEX = "offers_one_active_per_candidate"
MAX_SALARY = 10_000_000_000  # 10B VND/USD sanity ceiling
MAX_VERSIONS = 50  # FIX-20: the events' version_no range

# Separation of duties note (mirrors KL-10-03 from Row 10): today requesters connect as `pragmati_app` while approvers
# connect as separate login roles (`pragmati_branch_approver`, `pragmati_risk_approver`), so DB logins already guarantee
# requester != approver; the trigger check matters once per-user DB identities exist.
# Send-check cross-reference: `ApprovalPort.offer_steps(in_band)` and `028_offers.sql::offers_check_send_approval` both
# enforce the CL-3 in-band fast path ('branch') vs out-of-band full steps; update both together if a tenant's rule changes.
DB_REFUSALS = {
    "the requester cannot decide on their own offer": "requester_cannot_decide",
    "one actor cannot approve two steps of an offer": "same_actor_twice",
    'new row violates row-level security policy "approver_step_is_the_login_roles"': "step_not_allowed",
    "offer version lacks required approvals before sending": "not_approved",
    "rejected offer version cannot be sent": "not_approved",
}

CHANGE_REASON_LABELS = {
    "initial": "Initial offer",
    "candidate_counter": "Candidate counter-offer",
    "band_adjustment": "Pay-band adjustment",
    "start_date_change": "Start date revision",
    "branch_change": "Branch change",
    "other": "Other revision",
}

REJECT_REASON_LABELS = {
    "above_pay_band": "Above pay band",
    "budget_not_available": "Budget not available",
    "terms_non_compliant": "Terms non-compliant",
    "role_mismatch": "Role mismatch",
    "other": "Other",
}

STATUS_LABELS = {
    "pending_approval": "Waiting for approval",
    "approved": "Approved (ready to send)",
    "rejected": "Rejected",
    "sent": "Sent to candidate",
    "accepted": "Accepted (hire created)",
    "declined": "Declined by candidate",
    "withdrawn": "Withdrawn",
}


class OfferNotFound(Exception):
    """Offer, candidate, requisition or template does not exist or is hidden by RLS."""


class OfferRefused(Exception):
    """Business or DB rule refused this action. `code` is a fixed error/refusal code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _uuid(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise OfferNotFound from None


def _db_refusal(exc: psycopg.Error) -> str | None:
    msg = (exc.diag.message_primary or "") if exc.diag else ""
    return next((code for text, code in DB_REFUSALS.items() if msg.startswith(text)), None)


def _clean_int(val, *, low: int, high: int, code: str) -> int:
    if isinstance(val, bool):
        raise OfferRefused(code)
    try:
        n = int(val)
    except (TypeError, ValueError):
        raise OfferRefused(code) from None
    if n < low or n > high:
        raise OfferRefused(code)
    return n


def _clean_text(val: str, *, low: int, high: int, code: str) -> str:
    if not isinstance(val, str):
        raise OfferRefused(code)
    s = val.strip()
    if not (low <= len(s) <= high) or CONTROL.search(s.replace("\n", " ").replace("\r", " ")):
        raise OfferRefused(code)
    return s


def _clean_date(val) -> date:
    if isinstance(val, date):
        return val
    if isinstance(val, str):
        try:
            return date.fromisoformat(val.strip())
        except ValueError:
            pass
    raise OfferRefused("start_date_invalid")


def list_templates(conn: psycopg.Connection, tenant_id: str) -> list[dict]:
    rows = conn.execute(
        "select code, grade, title, currency, min_salary, max_salary, default_allowance, "
        "probation_days, notice_days, clauses from offer_templates where tenant_id = %s order by code",
        (tenant_id,),
    ).fetchall()
    return [
        {
            "code": r[0], "grade": r[1], "title": r[2], "currency": r[3],
            "min_salary": r[4], "max_salary": r[5], "default_allowance": r[6],
            "probation_days": r[7], "notice_days": r[8], "clauses": r[9],
        }
        for r in rows
    ]


def _load_template(conn: psycopg.Connection, template_code: str) -> dict:
    row = conn.execute(
        "select tenant_id, code, grade, title, currency, min_salary, max_salary, default_allowance, "
        "probation_days, notice_days, clauses from offer_templates "
        "where tenant_id = nullif(current_setting('app.tenant_id', true), '') and code = %s",
        ((template_code or "").strip(),),
    ).fetchone()
    if row is None:
        raise OfferRefused("template_unknown")
    return {
        "tenant_id": row[0], "code": row[1], "grade": row[2], "title": row[3], "currency": row[4],
        "min_salary": row[5], "max_salary": row[6], "default_allowance": row[7],
        "probation_days": row[8], "notice_days": row[9], "clauses": row[10],
    }


def create(
    conn: psycopg.Connection,
    approval,
    directory,
    *,
    candidate_id: str,
    template_code: str,
    base_salary,
    allowance=None,
    role_title: str | None = None,
    branch_code: str | None = None,
    start_date,
    probation_days=None,
    notice_days=None,
    clauses: str | None = None,
    requisition_id: str | None = None,
    ui_trigger: str = "offer_form",
) -> str:
    cid = _uuid(candidate_id)
    if cid is None:
        raise OfferNotFound
    req_id = _uuid(requisition_id)
    tpl = _load_template(conn, template_code)
    sal = _clean_int(base_salary, low=1, high=MAX_SALARY, code="salary_invalid")
    allow = _clean_int(tpl["default_allowance"] if allowance in (None, "") else allowance,
                       low=0, high=MAX_SALARY, code="allowance_invalid")
    title = _clean_text(role_title if role_title and role_title.strip() else tpl["title"],
                        low=1, high=120, code="title_invalid")
    dt = _clean_date(start_date)
    prob = _clean_int(tpl["probation_days"] if probation_days in (None, "") else probation_days,
                      low=0, high=180, code="probation_invalid")
    notice = _clean_int(tpl["notice_days"] if notice_days in (None, "") else notice_days,
                        low=0, high=90, code="notice_invalid")
    clean_clauses = _clean_text(clauses if clauses and clauses.strip() else tpl["clauses"],
                                low=1, high=1000, code="clauses_invalid")
    clean_branch = (branch_code or "").strip() or None

    check = directory.check_branch(clean_branch)
    if not check.ok:
        raise OfferRefused(check.reason)

    if req_id is not None:
        if conn.execute("select 1 from requisitions where id = %s", (req_id,)).fetchone() is None:
            raise OfferNotFound
    # FIX-21: the requisition (rank 0) first: the offer row's key-share lock on it must not come after the candidate (8)
    if lock_for_update(conn, candidate_id=cid, requisition_id=req_id) is None:
        raise OfferNotFound

    in_band = tpl["min_salary"] <= sal <= tpl["max_salary"]
    steps = approval.offer_steps(in_band)
    initial_status = "pending_approval" if steps else "approved"

    try:
        with conn.transaction():
            oid = str(conn.execute(
                "insert into offers (tenant_id, pod_id, candidate_id, requisition_id, template_code, current_version_no, status) "
                "values (nullif(current_setting('app.tenant_id', true), ''), nullif(current_setting('app.pod_id', true), ''), "
                "%s, %s, %s, 1, %s) returning id",
                (cid, req_id, tpl["code"], initial_status),
            ).fetchone()[0])
    except errors.UniqueViolation as exc:
        if exc.diag.constraint_name == ACTIVE_OFFER_INDEX:
            raise OfferRefused("active_offer_exists") from None
        raise

    conn.execute(
        "insert into offer_versions (tenant_id, pod_id, offer_id, version_no, template_code, role_title, grade, "
        "currency, base_salary, allowance, band_min, band_max, in_band, branch_code, start_date, probation_days, "
        "notice_days, clauses, change_reason) "
        "values (nullif(current_setting('app.tenant_id', true), ''), nullif(current_setting('app.pod_id', true), ''), "
        "%s, 1, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'initial')",
        (oid, tpl["code"], title, tpl["grade"], tpl["currency"], sal, allow,
         tpl["min_salary"], tpl["max_salary"], in_band, clean_branch, dt, prob, notice, clean_clauses),
    )

    emit(conn, "offer_created", ui_trigger, {
        "offer_id": oid, "candidate_id": cid, "version_no": 1, "in_band": in_band, "steps": len(steps),
    })
    if not steps:
        emit(conn, "offer_approved", ui_trigger, {"offer_id": oid, "version_no": 1, "in_band": in_band})
    return oid


def revise(
    conn: psycopg.Connection,
    approval,
    directory,
    offer_id: str,
    *,
    base_salary,
    allowance=None,
    role_title: str | None = None,
    branch_code: str | None = None,
    start_date,
    probation_days=None,
    notice_days=None,
    clauses: str | None = None,
    change_reason: str = "candidate_counter",
    ui_trigger: str = "offer_revise",
) -> int:
    oid = _uuid(offer_id)
    if oid is None:
        raise OfferNotFound
    reason = (change_reason or "").strip()
    if reason not in OFFER_CHANGE_REASONS or reason == "initial":
        raise OfferRefused("change_reason_invalid")

    lock_for_update(conn, offer_id=oid)
    row = conn.execute(
        "select status, current_version_no, template_code from offers where id = %s", (oid,)
    ).fetchone()
    if row is None:
        raise OfferNotFound
    status, cur_no, template_code = row
    if status in ("accepted", "declined", "withdrawn"):
        raise OfferRefused("offer_closed")

    prev = conn.execute(
        "select role_title, grade, currency, allowance, band_min, band_max, branch_code, probation_days, notice_days, clauses "
        "from offer_versions where offer_id = %s and version_no = %s",
        (oid, cur_no),
    ).fetchone()
    if prev is None:
        raise OfferNotFound

    sal = _clean_int(base_salary, low=1, high=MAX_SALARY, code="salary_invalid")
    allow = _clean_int(prev[3] if allowance in (None, "") else allowance, low=0, high=MAX_SALARY, code="allowance_invalid")
    title = _clean_text(role_title if role_title and role_title.strip() else prev[0], low=1, high=120, code="title_invalid")
    dt = _clean_date(start_date)
    prob = _clean_int(prev[7] if probation_days in (None, "") else probation_days, low=0, high=180, code="probation_invalid")
    notice = _clean_int(prev[8] if notice_days in (None, "") else notice_days, low=0, high=90, code="notice_invalid")
    clean_clauses = _clean_text(clauses if clauses and clauses.strip() else prev[9], low=1, high=1000, code="clauses_invalid")
    clean_branch = prev[6] if branch_code is None else ((branch_code or "").strip() or None)

    check = directory.check_branch(clean_branch)
    if not check.ok:
        raise OfferRefused(check.reason)

    next_no = cur_no + 1
    if next_no > MAX_VERSIONS:  # FIX-20: events carry version_no 1-50
        raise OfferRefused("too_many_versions")
    in_band = prev[4] <= sal <= prev[5]
    steps = approval.offer_steps(in_band)
    next_status = "pending_approval" if steps else "approved"

    try:  # FIX-20: a rejected offer revived while the candidate has another active one hits the one-active index
        with conn.transaction():
            conn.execute(
                "insert into offer_versions (tenant_id, pod_id, offer_id, version_no, template_code, role_title, grade, "
                "currency, base_salary, allowance, band_min, band_max, in_band, branch_code, start_date, probation_days, "
                "notice_days, clauses, change_reason) "
                "values (nullif(current_setting('app.tenant_id', true), ''), nullif(current_setting('app.pod_id', true), ''), "
                "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (oid, next_no, template_code, title, prev[1], prev[2], sal, allow,
                 prev[4], prev[5], in_band, clean_branch, dt, prob, notice, clean_clauses, reason),
            )
            conn.execute(
                "update offers set current_version_no = %s, status = %s, sent_at = null, closed_at = null, updated_at = now() "
                "where id = %s",
                (next_no, next_status, oid),
            )
    except errors.UniqueViolation as exc:
        if exc.diag.constraint_name == ACTIVE_OFFER_INDEX:
            raise OfferRefused("active_offer_exists") from None
        raise

    emit(conn, "offer_version_created", ui_trigger, {
        "offer_id": oid, "version_no": next_no, "in_band": in_band, "change_reason": reason, "steps": len(steps),
    })
    if not steps:
        emit(conn, "offer_approved", ui_trigger, {"offer_id": oid, "version_no": next_no, "in_band": in_band})
    return next_no


def _refuse_decision(conn, oid: str, code: str, ui_trigger: str):
    emit(conn, "offer_decision_refused", ui_trigger, {"offer_id": oid, "code": code})
    raise OfferRefused(code)


def decide(
    conn: psycopg.Connection,
    approval,
    offer_id: str,
    *,
    role: str,
    decision: str,
    reason: str | None = None,
    ui_trigger: str = "offer_decision",
) -> str:
    if decision not in OFFER_DECISIONS:
        raise OfferRefused("decision_invalid")
    oid = _uuid(offer_id)
    if oid is None:
        raise OfferNotFound
    step = approval.step_for(role)
    if step is None:
        _refuse_decision(conn, oid, "not_an_approver", ui_trigger)

    lock_for_update(conn, offer_id=oid)
    row = conn.execute("select status, current_version_no from offers where id = %s", (oid,)).fetchone()
    if row is None:
        raise OfferNotFound
    status, cur_no = row
    if status != "pending_approval":
        _refuse_decision(conn, oid, "not_pending", ui_trigger)

    vrow = conn.execute(
        "select id::text, in_band from offer_versions where offer_id = %s and version_no = %s", (oid, cur_no)
    ).fetchone()
    if vrow is None:
        raise OfferNotFound
    vid, in_band = vrow
    req_steps = approval.offer_steps(in_band)
    if step not in req_steps:
        _refuse_decision(conn, oid, "step_not_allowed", ui_trigger)
    if decision == "reject" and reason not in OFFER_REJECT_REASONS:
        _refuse_decision(conn, oid, "reason_required", ui_trigger)
    if conn.execute("select 1 from offer_decisions where version_id = %s and step = %s", (vid, step)).fetchone():
        _refuse_decision(conn, oid, "already_decided", ui_trigger)

    clean_reason = reason if decision == "reject" else None
    try:
        with conn.transaction():
            conn.execute(
                "insert into offer_decisions (tenant_id, pod_id, offer_id, version_id, step, decision, reason) "
                "select tenant_id, pod_id, id, %s, %s, %s, %s from offers where id = %s",
                (vid, step, decision, clean_reason, oid),
            )
    except (errors.CheckViolation, errors.InsufficientPrivilege) as exc:
        code = _db_refusal(exc)
        if code is None:
            raise
        _refuse_decision(conn, oid, code, ui_trigger)

    emit(conn, "offer_decision_recorded", ui_trigger, {
        "offer_id": oid, "version_no": cur_no, "step": step, "decision": decision,
        **({"reason": clean_reason} if clean_reason else {}),
    })

    if decision == "reject":
        conn.execute("update offers set status = 'rejected', closed_at = clock_timestamp(), updated_at = now() where id = %s", (oid,))
        emit(conn, "offer_rejected", ui_trigger, {"offer_id": oid, "version_no": cur_no, "step": step})
        return "rejected"

    approved_steps = {
        s for (s,) in conn.execute(
            "select step from offer_decisions where version_id = %s and decision = 'approve'", (vid,)
        )
    }
    if not set(req_steps) <= approved_steps:
        return "pending_approval"

    conn.execute("update offers set status = 'approved', updated_at = now() where id = %s", (oid,))
    emit(conn, "offer_approved", ui_trigger, {"offer_id": oid, "version_no": cur_no, "in_band": in_band})
    return "approved"


def send(conn: psycopg.Connection, approval, offer_id: str, *, ui_trigger: str = "offer_send") -> str:
    oid = _uuid(offer_id)
    if oid is None:
        raise OfferNotFound
    lock_for_update(conn, offer_id=oid)
    row = conn.execute("select status, current_version_no from offers where id = %s", (oid,)).fetchone()
    if row is None:
        raise OfferNotFound
    status, cur_no = row
    if status != "approved":
        emit(conn, "offer_decision_refused", ui_trigger, {"offer_id": oid, "code": "not_approved"})
        raise OfferRefused("not_approved")
    in_band = conn.execute(
        "select in_band from offer_versions where offer_id = %s and version_no = %s", (oid, cur_no)
    ).fetchone()[0]
    try:
        with conn.transaction():
            conn.execute("update offers set status = 'sent', sent_at = clock_timestamp(), updated_at = now() where id = %s", (oid,))
    except errors.CheckViolation as exc:
        code = _db_refusal(exc)
        if code is None:
            raise
        emit(conn, "offer_decision_refused", ui_trigger, {"offer_id": oid, "code": code})
        raise OfferRefused(code) from None
    emit(conn, "offer_sent", ui_trigger, {"offer_id": oid, "version_no": cur_no, "in_band": in_band})
    return "sent"


def accept(
    conn: psycopg.Connection,
    directory,
    offer_id: str,
    *,
    national_id: str | None,
    locks_candidate: bool = False,
    ui_trigger: str = "offer_accept",
) -> hires.Result:
    """Accept a sent offer and create exactly one hire via the existing hires core (`hires.record_offer`)."""
    oid = _uuid(offer_id)
    if oid is None:
        raise OfferNotFound
    lock_for_update(conn, offer_id=oid)
    row = conn.execute(
        "select status, current_version_no, candidate_id::text, hire_id::text from offers where id = %s", (oid,)
    ).fetchone()
    if row is None:
        raise OfferNotFound
    status, cur_no, candidate_id, existing_hire = row
    if status == "accepted" or existing_hire is not None:
        raise OfferRefused("already_accepted")
    if status != "sent":
        raise OfferRefused("not_sent")

    branch_code, start_date = conn.execute(
        "select branch_code, start_date from offer_versions where offer_id = %s and version_no = %s",
        (oid, cur_no),
    ).fetchone()

    fields = hires.HireFields(national_id=national_id, branch_code=branch_code, start_date=start_date)
    result = hires.record_offer(conn, candidate_id, fields, directory,
                                ui_trigger=ui_trigger, locks_candidate=locks_candidate)
    if result.status == "queued" and result.hire_id is not None:
        conn.execute(
            "update offers set status = 'accepted', hire_id = %s, accepted_at = clock_timestamp(), updated_at = now() where id = %s",
            (result.hire_id, oid),
        )
        emit(conn, "offer_accepted", ui_trigger, {
            "offer_id": oid, "version_no": cur_no, "hire_id": result.hire_id,
        })
    return result


def close(conn: psycopg.Connection, offer_id: str, *, status: str, ui_trigger: str = "offer_close") -> str:
    clean_status = (status or "").strip()
    if clean_status not in OFFER_CLOSE_STATUSES:
        raise OfferRefused("status_invalid")
    oid = _uuid(offer_id)
    if oid is None:
        raise OfferNotFound
    lock_for_update(conn, offer_id=oid)
    row = conn.execute("select status, current_version_no from offers where id = %s", (oid,)).fetchone()
    if row is None:
        raise OfferNotFound
    cur_status, cur_no = row
    if cur_status in ("accepted", "declined", "withdrawn"):
        raise OfferRefused("offer_closed")
    if clean_status == "declined" and cur_status != "sent":
        raise OfferRefused("not_sent")

    candidate_id = conn.execute(
        "update offers set status = %s, closed_at = clock_timestamp(), updated_at = now() where id = %s "
        "returning candidate_id::text",
        (clean_status, oid),
    ).fetchone()[0]
    emit(conn, "offer_closed", ui_trigger, {"offer_id": oid, "version_no": cur_no, "status": clean_status})
    # FIX-20: an accept the directory refused left a rejected hire, kept so the next accept fixes it in place. With the
    # offer closed nothing will, and a rejected hire blocks a later hire and the erasure: cancel it (candidate, then hire).
    for (hire_id,) in conn.execute("select id::text from hires where candidate_id = %s and status = 'rejected' order by id",
                                   (candidate_id,)).fetchall():
        hires.cancel(conn, hire_id, ui_trigger)
    return clean_status


COMPARE_FIELDS = (
    ("role_title", "Role title"),
    ("grade", "Grade"),
    ("base_salary", "Base salary"),
    ("allowance", "Allowance"),
    ("in_band", "Pay band"),
    ("branch_code", "Branch"),
    ("start_date", "Start date"),
    ("probation_days", "Probation (days)"),
    ("notice_days", "Notice (days)"),
    ("clauses", "Clauses"),
    ("change_reason", "Revision reason"),
)


def compare_versions(versions: list[dict], left_no: int, right_no: int) -> list[dict]:
    by_no = {v["version_no"]: v for v in versions}
    left = by_no.get(left_no)
    right = by_no.get(right_no)
    if left is None or right is None:
        return []
    rows = []
    for key, label in COMPARE_FIELDS:
        lv, rv = left.get(key), right.get(key)
        rows.append({
            "field": key,
            "label": label,
            "left": lv,
            "right": rv,
            "changed": lv != rv,
        })
    return rows


def list_offers(conn: psycopg.Connection, approval, *, is_approver: bool, status: str | None = None) -> list[dict]:
    cand_join = "" if is_approver else "join candidates c on c.id = o.candidate_id"
    cand_col = "'' as candidate_name" if is_approver else "c.full_name as candidate_name"
    where = ""
    params: list = []
    if status and status in STATUS_LABELS:
        where = "where o.status = %s"
        params.append(status)
    rows = conn.execute(
        f"""
        select o.id::text, o.candidate_id::text, {cand_col}, o.current_version_no, o.status,
               o.hire_id::text, o.created_at,
               v.role_title, v.grade, v.currency, v.base_salary, v.in_band, v.branch_code, v.start_date
          from offers o
          join offer_versions v on v.offer_id = o.id and v.version_no = o.current_version_no
          {cand_join}
          {where}
         order by o.created_at desc
        """,
        params,
    ).fetchall()
    return [
        {
            "id": r[0],
            "candidate_id": r[1],
            "candidate_name": r[2] or f"Candidate #{r[1][:8]}",
            "current_version_no": r[3],
            "status": r[4],
            "status_label": STATUS_LABELS.get(r[4], r[4]),
            "hire_id": r[5],
            "created_at": r[6],
            "role_title": r[7],
            "grade": r[8],
            "currency": r[9],
            "base_salary": r[10],
            "in_band": r[11],
            "branch_code": r[12],
            "start_date": r[13],
        }
        for r in rows
    ]


def get_offer(conn: psycopg.Connection, approval, offer_id: str, *, is_approver: bool) -> dict | None:
    try:
        oid = _uuid(offer_id)
    except OfferNotFound:
        return None
    if oid is None:
        return None
    cand_join = "" if is_approver else "join candidates c on c.id = o.candidate_id"
    cand_col = "'' as candidate_name" if is_approver else "c.full_name as candidate_name"
    row = conn.execute(
        f"""
        select o.id::text, o.candidate_id::text, {cand_col}, o.requisition_id::text, o.template_code,
               o.current_version_no, o.status, o.hire_id::text, o.sent_at, o.accepted_at, o.closed_at, o.created_at
          from offers o
          {cand_join}
         where o.id = %s
        """,
        (oid,),
    ).fetchone()
    if row is None:
        return None

    ver_rows = conn.execute(
        "select id::text, version_no, template_code, role_title, grade, currency, base_salary, allowance, "
        "band_min, band_max, in_band, branch_code, start_date, probation_days, notice_days, clauses, "
        "change_reason, created_at, erased_at "
        "from offer_versions where offer_id = %s order by version_no",
        (oid,),
    ).fetchall()
    dec_rows = conn.execute(
        "select version_id::text, step, decision, reason, decided_at "
        "from offer_decisions where offer_id = %s order by decided_at",
        (oid,),
    ).fetchall()
    dec_by_ver: dict[str, dict[str, dict]] = {}
    for vid, step, dec, reason, decided_at in dec_rows:
        dec_by_ver.setdefault(vid, {})[step] = {
            "step": step, "decision": dec, "reason": reason,
            "reason_label": REJECT_REASON_LABELS.get(reason, reason) if reason else None,
            "decided_at": decided_at,
        }

    versions = []
    for v in ver_rows:
        vid, vno = v[0], v[1]
        in_band = v[10]
        req_steps = approval.offer_steps(in_band)
        v_decs = dec_by_ver.get(vid, {})
        steps = [
            {
                "step": s,
                "decision": v_decs[s]["decision"] if s in v_decs else None,
                "reason": v_decs[s]["reason"] if s in v_decs else None,
                "reason_label": v_decs[s]["reason_label"] if s in v_decs else None,
                "decided_at": v_decs[s]["decided_at"] if s in v_decs else None,
            }
            for s in req_steps
        ]
        versions.append({
            "id": vid, "version_no": vno, "template_code": v[2], "role_title": v[3], "grade": v[4],
            "currency": v[5], "base_salary": v[6], "allowance": v[7],
            "band_min": v[8], "band_max": v[9], "in_band": in_band, "branch_code": v[11],
            "start_date": v[12], "probation_days": v[13], "notice_days": v[14], "clauses": v[15],
            "change_reason": v[16], "change_reason_label": CHANGE_REASON_LABELS.get(v[16], v[16]),
            "created_at": v[17], "erased_at": v[18], "steps": steps,
        })

    current = next((v for v in versions if v["version_no"] == row[5]), versions[-1])
    return {
        "id": row[0], "candidate_id": row[1],
        "candidate_name": row[2] or f"Candidate #{row[1][:8]}",
        "requisition_id": row[3], "template_code": row[4],
        "current_version_no": row[5], "status": row[6],
        "status_label": STATUS_LABELS.get(row[6], row[6]),
        "hire_id": row[7], "sent_at": row[8], "accepted_at": row[9], "closed_at": row[10], "created_at": row[11],
        "current": current, "versions": versions,
    }
