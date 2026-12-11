"""Requisition pages (row 10, SPEC-10 FR-10-12, 13; API contract). Persona routes: an approver persona's requests run in
approver_tx (its own DB login role), everyone else's in tenant_tx; RLS keeps both to their tenant and pod, so another
pod's requisition is the same 404 as one that doesn't exist.

The rules live in app/core/requisitions.py; this layer parses forms and renders. Plain forms and 303s, no htmx. A refusal
shows a fixed text for its code (data-refused), never what was typed. Decisions show the step and the database's time,
never a person (what the table records is a login role).
"""

import uuid
from datetime import timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from app.config import tenants as tenant_config
from app.config.tenants import PERSONAS, approver_db_role
from app.core import ai_switch, postings, requisitions, screening
from app.db.session import approver_tx, tenant_tx
from app.ports import DirectoryUnavailable
from app.web.auth import Persona
from app.web.routes import current_persona, templates

def switch_view(conn, persona: Persona) -> dict:
    """The switch line (requisitions page, Inspector drawer): its state, and whether this persona holds the control."""
    return {"enabled": ai_switch.is_enabled(conn),
            "can_switch": persona.role == tenant_config.ai_switch_role(persona.tenant_id)}


router = APIRouter(tags=["requisitions"])
Viewer = Annotated[Persona, Depends(current_persona)]
ICT = timezone(timedelta(hours=7))  # the clinic's time zone; stored as timestamptz
CREATORS = ("recruiter", "hr_exec")

STATUS_LABELS = {"pending_approval": "Waiting for approval", "open": "Open", "rejected": "Rejected", "closed": "Closed"}
POSTING_REFUSED = {
    "requisition_not_open": (409, "Only an open requisition can be posted to boards."),
    "not_open": (409, "Only an open requisition can be closed."),
    "channel_invalid": (422, "Choose at least one configured channel."),
    "not_failed": (409, "Only a failed posting can be retried."),
}
REASON_LABELS = {  # the fixed list; core.events.REQUISITION_REJECT_REASONS and migration 013 hold the same codes
    "budget_not_available": "Budget not available", "headcount_freeze": "Headcount freeze",
    "duplicate_request": "Duplicate request", "role_not_justified": "Role not justified", "other": "Other",
}
CREATE_REFUSED = {
    "title_invalid": "Title must be 1 to 120 characters, with no control characters.",
    "headcount_invalid": "Headcount must be a number from 1 to 50.",
    "branch_code_missing": "Choose a branch.",
    "branch_code_unknown": "That branch is not one the HR system knows.",
}
DECIDE_REFUSED = {  # code -> (status, text)
    "not_an_approver": (403, "Your role does not approve any step."),
    "requester_cannot_decide": (403, "You can't decide on a requisition you made."),
    "step_not_allowed": (403, "That step is not yours to decide."),
    "already_decided": (409, "Your step is already decided."),
    "same_actor_twice": (409, "One approver can't approve two steps."),
    "not_pending": (409, "This requisition is no longer waiting for approval."),
    "reason_required": (422, "Choose a reason to reject."),
    "decision_invalid": (422, "Choose Approve or Reject."),
}


def tx_for(persona: Persona):
    """The transaction for this persona: an approver's own login role, or the app role."""
    return (approver_tx if approver_db_role(persona.role) else tenant_tx)(persona)


def can_create(persona: Persona) -> bool:
    return tenant_config.requisition_ui(persona.tenant_id)["create_in_app"] and persona.role in CREATORS


def _render(request: Request, persona: Persona, name: str, status_code: int = 200, **context):
    return templates.TemplateResponse(request, name, {"persona": persona, "personas": PERSONAS, **context},
                                      status_code=status_code)


def _not_found(request: Request, persona: Persona):
    return _render(request, persona, "hire_missing.html", 404)


def _shown(persona: Persona, r: dict) -> dict:
    """One requisition as the templates need it: the words, ICT times, and which step (if any) this viewer may decide."""
    approval = tenant_config.adapter(persona.tenant_id, "approval")
    labels = tenant_config.requisition_ui(persona.tenant_id)["step_labels"]
    mine = approval.step_for(persona.role)
    steps = []
    for s in r["steps"]:
        state = {"approve": "approved", "reject": "rejected"}.get(s["decision"], "waiting")
        steps.append({**s, "label": labels.get(s["step"], s["step"]), "state": state,
                      "at": s["decided_at"].astimezone(ICT) if s["decided_at"] else None,
                      "reason_text": REASON_LABELS.get(s["reason"])})
    can_decide = r["status"] == "pending_approval" and any(s["step"] == mine and s["state"] == "waiting" for s in steps)
    return {**r, "status_label": STATUS_LABELS[r["status"]], "steps": steps, "can_decide": can_decide,
            "created_at": r["created_at"].astimezone(ICT), "opened_at": r["opened_at"].astimezone(ICT) if r["opened_at"] else None}


def _list(request: Request, persona: Persona, status_code: int = 200, error: str | None = None, typed: dict | None = None):
    approval = tenant_config.adapter(persona.tenant_id, "approval")
    approver = approver_db_role(persona.role) is not None
    with tx_for(persona) as conn:
        items = requisitions.load(conn, approval)
        branches = [r[0] for r in conn.execute("select code from branches order by code")] if can_create(persona) else []
        # approvers see no switch line and hold no grant on it (decided at C-16-002)
        ai = None if approver else switch_view(conn, persona)
    return _render(request, persona, "requisitions.html", status_code, items=[_shown(persona, r) for r in items], ai=ai,
                   ui=tenant_config.requisition_ui(persona.tenant_id), can_create=can_create(persona), branches=branches,
                   error=error, typed=typed or {})


def _detail(request: Request, persona: Persona, requisition_id: str, status_code: int = 200, error: str | None = None,
            refused: str | None = None):
    try:
        requisition_id = str(uuid.UUID(requisition_id))
    except ValueError:
        return _not_found(request, persona)
    approval = tenant_config.adapter(persona.tenant_id, "approval")
    approver = approver_db_role(persona.role) is not None
    with tx_for(persona) as conn:
        found = requisitions.load(conn, approval, requisition_id)
        row = conn.execute("select criteria from requisitions where id = %s", (requisition_id,)).fetchone()
        runs = screening.list_runs(conn, requisition_id) if found and persona.role in CREATORS else []
        postings_list = postings.list_for_requisition(conn, requisition_id) if found and not approver else []
    runs = [{**run, "created_at": run["created_at"].astimezone(ICT)} for run in runs]
    if not found:
        return _not_found(request, persona)
    criteria = list(row[0] or [])
    configured_channels = tenant_config.posting_channels(persona.tenant_id)
    posted_channels = {p["channel"] for p in postings_list}
    return _render(
        request, persona, "requisition.html", status_code, r=_shown(persona, found[0]),
        ui=tenant_config.requisition_ui(persona.tenant_id),
        reasons=REASON_LABELS, error=error, refused=refused, can_screen=persona.role in CREATORS,
        can_post=persona.role in CREATORS, postings=postings_list,
        unposted_channels=[ch for ch in configured_channels if ch not in posted_channels],
        configured_channels=configured_channels,
        criteria=criteria, runs=runs, criteria_inputs=criteria + [""] * min(3, 8 - len(criteria)),
    )


@router.get("/requisitions", summary="Your pod's requisitions, with each approval step's state and time")
def requisitions_page(request: Request, persona: Viewer):
    return _list(request, persona)


@router.get("/requisitions/{requisition_id}", summary="One requisition: the timeline of decisions; 404 for another pod's")
def requisition_page(request: Request, requisition_id: str, persona: Viewer):
    return _detail(request, persona, requisition_id)


@router.post("/requisitions", summary="Create a requisition: 303 to it; 422 the form again; 403 if this persona can't create")
def create_requisition(request: Request, persona: Viewer, title: Annotated[str, Form()] = "",
                       headcount: Annotated[str, Form()] = "", branch_code: Annotated[str, Form()] = ""):
    typed = {"title": title, "headcount": headcount, "branch_code": branch_code}
    if not can_create(persona):
        return _list(request, persona, 403, error="You can't create requisitions here.")
    try:
        count = int(headcount.strip())
    except ValueError:
        count = 0  # the core refuses it as headcount_invalid
    try:
        with tenant_tx(persona) as conn:
            rid = requisitions.create(conn, tenant_config.adapter(persona.tenant_id, "approval"),
                                      tenant_config.adapter(persona.tenant_id, "hcm_directory"),
                                      title=title, headcount=count, branch_code=branch_code)
    except requisitions.Refused as exc:
        return _list(request, persona, 422, error=CREATE_REFUSED[exc.code], typed=typed)
    except DirectoryUnavailable:
        return _list(request, persona, 503, error="The HR system can't be reached right now. Try again.", typed=typed)
    return RedirectResponse(f"/requisitions/{rid}", status_code=303)


@router.post("/requisitions/{requisition_id}/decisions",
             summary="Approve or reject the viewer's own step: 303; 403 not an approver; 409 decided or not pending; 422 no reason")
def decide_requisition(request: Request, requisition_id: str, persona: Viewer, decision: Annotated[str, Form()] = "",
                       reason: Annotated[str, Form()] = ""):
    refused = None
    if decision not in ("approve", "reject"):
        refused = "decision_invalid"
    else:
        with tx_for(persona) as conn:
            try:  # caught inside the transaction, so the refusal's event is committed
                requisitions.decide(conn, tenant_config.adapter(persona.tenant_id, "approval"), requisition_id,
                                    role=persona.role, decision=decision, reason=reason or None)
            except requisitions.Refused as exc:
                refused = exc.code
    if refused == "not_found":
        return _not_found(request, persona)
    if refused:
        status_code, text = DECIDE_REFUSED[refused]
        return _detail(request, persona, requisition_id, status_code, error=text, refused=refused)
    return RedirectResponse(f"/requisitions/{requisition_id}", status_code=303)


@router.post("/requisitions/{requisition_id}/postings",
             summary="Publish an open requisition to configured job boards via the outbox")
def publish_requisition_postings(
    request: Request,
    requisition_id: str,
    persona: Viewer,
    channels: Annotated[list[str] | None, Form()] = None,
):
    if persona.role not in CREATORS:
        return _detail(request, persona, requisition_id, 403, error="Your role cannot publish job postings.")
    allowed = tenant_config.posting_channels(persona.tenant_id)
    try:
        with tenant_tx(persona) as conn:
            postings.publish(conn, requisition_id, channels or [], allowed_channels=allowed)
    except postings.Refused as exc:
        if exc.code == "not_found":
            return _not_found(request, persona)
        status_code, text = POSTING_REFUSED[exc.code]
        return _detail(request, persona, requisition_id, status_code, error=text, refused=exc.code)
    return RedirectResponse(f"/requisitions/{requisition_id}", status_code=303)


@router.post("/requisitions/{requisition_id}/postings/{posting_id}/retry",
             summary="Retry a failed job board publish or takedown")
def retry_requisition_posting(request: Request, requisition_id: str, posting_id: str, persona: Viewer):
    if persona.role not in CREATORS:
        return _detail(request, persona, requisition_id, 403, error="Your role cannot retry job postings.")
    try:
        with tenant_tx(persona) as conn:
            postings.retry_posting(conn, requisition_id, posting_id)
    except postings.Refused as exc:
        if exc.code == "not_found":
            return _not_found(request, persona)
        status_code, text = POSTING_REFUSED[exc.code]
        return _detail(request, persona, requisition_id, status_code, error=text, refused=exc.code)
    return RedirectResponse(f"/requisitions/{requisition_id}", status_code=303)


@router.post("/requisitions/{requisition_id}/close",
             summary="Close an open requisition and queue takedowns for all active board ads")
def close_requisition(request: Request, requisition_id: str, persona: Viewer):
    if persona.role not in CREATORS:
        return _detail(request, persona, requisition_id, 403, error="Your role cannot close requisitions.")
    try:
        with tenant_tx(persona) as conn:
            postings.close_requisition(conn, requisition_id)
    except postings.Refused as exc:
        if exc.code == "not_found":
            return _not_found(request, persona)
        status_code, text = POSTING_REFUSED[exc.code]
        return _detail(request, persona, requisition_id, status_code, error=text, refused=exc.code)
    return RedirectResponse(f"/requisitions/{requisition_id}", status_code=303)
