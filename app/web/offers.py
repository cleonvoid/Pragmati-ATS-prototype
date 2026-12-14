"""Internal offer drafting, counter-offer versioning, dual sign-off and acceptance routes (row 12, SPEC-12).

All routes are plain `def` (run in FastAPI's threadpool — never blocking the event loop, tests/test_async_routes.py).
Approver personas connect via `approver_tx` (pragmati_approver) and never see candidate names/contacts/CV;
recruiters and HR execs connect via `tenant_tx`. Delivery lead write routes are refused with 403 by `needs_pod`.
"""

from datetime import timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.config import tenants as tenant_config
from app.config.tenants import PERSONAS, approver_db_role
from app.core import hires, offers
from app.db.session import approver_tx, tenant_tx
from app.ports import DirectoryUnavailable
from app.web.auth import Persona
from app.web.routes import current_persona, templates

router = APIRouter(tags=["offers"])
Viewer = Annotated[Persona, Depends(current_persona)]
ICT = timezone(timedelta(hours=7))

REFUSED_STATUS = {
    "template_unknown": (422, "Pick a valid offer template."),
    "salary_invalid": (422, "Enter a valid positive integer salary."),
    "allowance_invalid": (422, "Enter a valid non-negative allowance."),
    "title_invalid": (422, "Role title must be 1 to 120 characters."),
    "start_date_invalid": (422, "Enter a valid start date (YYYY-MM-DD)."),
    "probation_invalid": (422, "Probation days must be between 0 and 180."),
    "notice_invalid": (422, "Notice days must be between 0 and 90."),
    "clauses_invalid": (422, "Clauses must be 1 to 1000 characters."),
    "change_reason_invalid": (422, "Pick a valid revision reason."),
    "branch_code_missing": (422, "Choose a branch."),
    "branch_code_unknown": (422, "That branch is not one the HR system knows."),
    "decision_invalid": (422, "Choose Approve or Reject."),
    "reason_required": (422, "Choose a reason to reject."),
    "status_invalid": (422, "Pick Declined or Withdrawn."),
    "not_an_approver": (403, "Your role does not approve offer steps."),
    "requester_cannot_decide": (403, "You cannot decide on an offer version you drafted."),
    "step_not_allowed": (403, "That approval step is not yours to decide."),
    "already_decided": (409, "Your approval step is already decided on this version."),
    "same_actor_twice": (409, "One approver cannot approve two steps."),
    "not_pending": (409, "This offer is not waiting for approval."),
    "not_approved": (409, "This offer version does not have every required approval yet."),
    "not_sent": (409, "Send the approved offer to the candidate before recording acceptance or decline."),
    "already_accepted": (409, "This offer was already accepted and linked to a hire."),
    "offer_closed": (409, "This offer is already closed."),
    "active_offer_exists": (409, "This candidate already has an active offer in your pod."),
    "too_many_versions": (409, "This offer has 50 versions: withdraw it and draft a new one."),
}


def _tx(persona: Persona):
    return approver_tx if approver_db_role(persona.role) else tenant_tx


def _is_approver(persona: Persona) -> bool:
    return approver_db_role(persona.role) is not None


def _require_recruiter(persona: Persona) -> None:
    if _is_approver(persona):
        raise HTTPException(403, "Approvers can only review and decide on offers.")


def _decorate_offer(persona: Persona, view: dict) -> dict:
    ui = tenant_config.offer_ui(persona.tenant_id)
    step_labels = ui["step_labels"]
    approval = tenant_config.adapter(persona.tenant_id, "approval")
    mine = approval.step_for(persona.role)
    for v in view["versions"]:
        v["created_ict"] = v["created_at"].astimezone(ICT) if v.get("created_at") else None
        for s in v["steps"]:
            s["label"] = step_labels.get(s["step"], s["step"])
            s["state"] = {"approve": "approved", "reject": "rejected"}.get(s["decision"], "waiting")
            s["at_ict"] = s["decided_at"].astimezone(ICT) if s.get("decided_at") else None
    cur = view["current"]
    view["can_decide"] = (
        view["status"] == "pending_approval"
        and any(s["step"] == mine and s["state"] == "waiting" for s in cur["steps"])
    )
    view["branch_field"] = ui["branch_field"]
    return view


def _render_detail(request: Request, persona: Persona, conn, offer_id: str,
                   left: int | None = None, right: int | None = None,
                   error: str | None = None, refused: str | None = None, status_code: int = 200) -> HTMLResponse:
    approval = tenant_config.adapter(persona.tenant_id, "approval")
    is_app = _is_approver(persona)
    view = offers.get_offer(conn, approval, offer_id, is_approver=is_app)
    if view is None:
        raise HTTPException(404, "Offer not found.")
    _decorate_offer(persona, view)
    versions = view["versions"]
    vnos = [v["version_no"] for v in versions]
    r_no = right if right in vnos else vnos[-1]
    l_no = left if left in vnos else (vnos[-2] if len(vnos) >= 2 else vnos[0])
    diff_rows = offers.compare_versions(versions, l_no, r_no) if len(versions) >= 2 else []
    branches = []
    if not is_app and view["branch_field"]:
        branches = [r[0] for r in conn.execute("select code from branches order by code").fetchall()]
    return templates.TemplateResponse(request, "offer.html", {
        "personas": PERSONAS, "persona": persona, "view": view, "viewer_is_approver": is_app,
        "left_no": l_no, "right_no": r_no, "diff_rows": diff_rows, "branches": branches,
        "change_reasons": {k: v for k, v in offers.CHANGE_REASON_LABELS.items() if k != "initial"},
        "reject_reasons": offers.REJECT_REASON_LABELS,
        "hire_fields": tenant_config.hire_ui(persona.tenant_id)["fields"],
        "error": error, "refused": refused,
    }, status_code=status_code)


@router.get("/offers", response_class=HTMLResponse, summary="List offers in your pod")
def list_offers_page(request: Request, persona: Viewer, status: str = "", candidate_id: str = ""):
    approval = tenant_config.adapter(persona.tenant_id, "approval")
    is_app = _is_approver(persona)
    ui = tenant_config.offer_ui(persona.tenant_id)
    with _tx(persona)(persona) as conn:
        items = offers.list_offers(conn, approval, is_approver=is_app, status=status or None)
        tpls = offers.list_templates(conn, persona.tenant_id)
        candidates, branches = [], []
        if not is_app and persona.pod_id:
            candidates = [
                {"id": r[0], "full_name": r[1]}
                for r in conn.execute("select id::text, full_name from candidates order by full_name limit 100").fetchall()
            ]
            if ui["branch_field"]:
                branches = [r[0] for r in conn.execute("select code from branches order by code").fetchall()]
    return templates.TemplateResponse(request, "offers.html", {
        "personas": PERSONAS, "persona": persona, "offers": items, "viewer_is_approver": is_app,
        "templates_list": tpls, "candidates": candidates, "branches": branches,
        "branch_field": ui["branch_field"], "status_filter": status,
        "status_labels": offers.STATUS_LABELS, "prefill_candidate_id": candidate_id, "error": None,
    })


@router.post("/offers", status_code=303, summary="Create an offer from a template")
def create_offer_route(
    request: Request,
    persona: Viewer,
    candidate_id: str = Form(""),
    template_code: str = Form(""),
    role_title: str = Form(""),
    base_salary: str = Form(""),
    allowance: str = Form(""),
    branch_code: str = Form(""),
    start_date: str = Form(""),
    probation_days: str = Form(""),
    notice_days: str = Form(""),
    clauses: str = Form(""),
    requisition_id: str = Form(""),
):
    _require_recruiter(persona)
    approval = tenant_config.adapter(persona.tenant_id, "approval")
    directory = tenant_config.adapter(persona.tenant_id, "hcm_directory")
    with tenant_tx(persona) as conn:
        try:
            oid = offers.create(
                conn, approval, directory, candidate_id=candidate_id, template_code=template_code,
                role_title=role_title or None, base_salary=base_salary,
                allowance=allowance if allowance != "" else None,
                branch_code=branch_code or None, start_date=start_date,
                probation_days=probation_days if probation_days != "" else None,
                notice_days=notice_days if notice_days != "" else None,
                clauses=clauses or None, requisition_id=requisition_id or None,
            )
        except offers.OfferNotFound:
            raise HTTPException(404, "Candidate or requisition not found.")
        except DirectoryUnavailable:
            raise HTTPException(503, hires.describe("directory_unavailable", **tenant_config.message_names(persona.tenant_id)))
        except offers.OfferRefused as exc:
            st, msg = REFUSED_STATUS.get(exc.code, (422, exc.code))
            raise HTTPException(st, msg)
    return RedirectResponse(f"/offers/{oid}", status_code=303)


@router.get("/offers/{offer_id}", response_class=HTMLResponse, summary="Offer detail, version comparison and letter preview")
def offer_detail_page(request: Request, offer_id: str, persona: Viewer, left: int | None = None, right: int | None = None):
    with _tx(persona)(persona) as conn:
        return _render_detail(request, persona, conn, offer_id, left=left, right=right)


@router.post("/offers/{offer_id}/versions", status_code=303, summary="Create a counter-offer / revised version")
def revise_offer_route(
    request: Request,
    offer_id: str,
    persona: Viewer,
    base_salary: str = Form(""),
    allowance: str = Form(""),
    role_title: str = Form(""),
    branch_code: str = Form(""),
    start_date: str = Form(""),
    probation_days: str = Form(""),
    notice_days: str = Form(""),
    clauses: str = Form(""),
    change_reason: str = Form("candidate_counter"),
):
    _require_recruiter(persona)
    approval = tenant_config.adapter(persona.tenant_id, "approval")
    directory = tenant_config.adapter(persona.tenant_id, "hcm_directory")
    with tenant_tx(persona) as conn:
        try:
            offers.revise(
                conn, approval, directory, offer_id, base_salary=base_salary,
                allowance=allowance if allowance != "" else None,
                role_title=role_title or None,
                branch_code=branch_code if branch_code != "" else None,
                start_date=start_date,
                probation_days=probation_days if probation_days != "" else None,
                notice_days=notice_days if notice_days != "" else None,
                clauses=clauses or None, change_reason=change_reason,
            )
        except offers.OfferNotFound:
            raise HTTPException(404, "Offer not found.")
        except DirectoryUnavailable:
            raise HTTPException(503, hires.describe("directory_unavailable", **tenant_config.message_names(persona.tenant_id)))
        except offers.OfferRefused as exc:
            st, msg = REFUSED_STATUS.get(exc.code, (422, exc.code))
            return _render_detail(request, persona, conn, offer_id, error=msg, refused=exc.code, status_code=st)
    return RedirectResponse(f"/offers/{offer_id}", status_code=303)


@router.post("/offers/{offer_id}/decisions", status_code=303, summary="Approve or reject the current offer version")
def decide_offer_route(
    request: Request,
    offer_id: str,
    persona: Viewer,
    decision: str = Form(""),
    reason: str = Form(""),
):
    approval = tenant_config.adapter(persona.tenant_id, "approval")
    with _tx(persona)(persona) as conn:
        try:
            offers.decide(conn, approval, offer_id, role=persona.role, decision=decision, reason=reason or None)
        except offers.OfferNotFound:
            raise HTTPException(404, "Offer not found.")
        except offers.OfferRefused as exc:
            st, msg = REFUSED_STATUS.get(exc.code, (422, exc.code))
            return _render_detail(request, persona, conn, offer_id, error=msg, refused=exc.code, status_code=st)
    return RedirectResponse(f"/offers/{offer_id}", status_code=303)


@router.post("/offers/{offer_id}/send", status_code=303, summary="Send an approved offer to the candidate")
def send_offer_route(request: Request, offer_id: str, persona: Viewer):
    _require_recruiter(persona)
    approval = tenant_config.adapter(persona.tenant_id, "approval")
    with tenant_tx(persona) as conn:
        try:
            offers.send(conn, approval, offer_id)
        except offers.OfferNotFound:
            raise HTTPException(404, "Offer not found.")
        except offers.OfferRefused as exc:
            st, msg = REFUSED_STATUS.get(exc.code, (409, exc.code))
            return _render_detail(request, persona, conn, offer_id, error=msg, refused=exc.code, status_code=st)
    return RedirectResponse(f"/offers/{offer_id}", status_code=303)


@router.post("/offers/{offer_id}/accept", status_code=303, summary="Accept a sent offer and create one hire via hires core")
def accept_offer_route(request: Request, offer_id: str, persona: Viewer, national_id: str = Form("")):
    _require_recruiter(persona)
    directory = tenant_config.adapter(persona.tenant_id, "hcm_directory")
    names = tenant_config.message_names(persona.tenant_id)
    with tenant_tx(persona) as conn:
        try:
            res = offers.accept(
                conn, directory, offer_id,
                national_id=national_id or None,
                locks_candidate=tenant_config.locks_candidate(persona.tenant_id),
            )
        except offers.OfferNotFound:
            raise HTTPException(404, "Offer not found.")
        except DirectoryUnavailable:
            raise HTTPException(503, hires.describe("directory_unavailable", **names))
        except hires.HireConflict as exc:
            return _render_detail(request, persona, conn, offer_id,
                                  error=hires.describe(exc.code, **names), refused=exc.code, status_code=409)
        except offers.OfferRefused as exc:
            st, msg = REFUSED_STATUS.get(exc.code, (409, exc.code))
            return _render_detail(request, persona, conn, offer_id, error=msg, refused=exc.code, status_code=st)
        if res.status in ("rejected", "blocked") and res.reason:
            st = 409 if res.status == "blocked" else 422
            return _render_detail(request, persona, conn, offer_id,
                                  error=hires.describe(res.reason, **names), refused=res.reason, status_code=st)
    return RedirectResponse(f"/offers/{offer_id}", status_code=303)


@router.post("/offers/{offer_id}/close", status_code=303, summary="Mark an offer declined or withdrawn")
def close_offer_route(request: Request, offer_id: str, persona: Viewer, status: str = Form("")):
    _require_recruiter(persona)
    with tenant_tx(persona) as conn:
        try:
            offers.close(conn, offer_id, status=status)
        except offers.OfferNotFound:
            raise HTTPException(404, "Offer not found.")
        except offers.OfferRefused as exc:
            st, msg = REFUSED_STATUS.get(exc.code, (409, exc.code))
            return _render_detail(request, persona, conn, offer_id, error=msg, refused=exc.code, status_code=st)
    return RedirectResponse(f"/offers/{offer_id}", status_code=303)
