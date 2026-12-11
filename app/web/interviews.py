"""Internal interview scheduling and blind scorecard routes (row 11, SPEC-11).

All routes are plain `def` (run in FastAPI's threadpool — never blocking the event loop, tests/test_async_routes.py).
Panelist personas connect via `panelist_tx` (DB login role pragmati_panelist_1/2); recruiters and HR execs connect via
`tenant_tx`. Delivery lead write routes are refused with 403 by the app-wide `needs_pod` dependency.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.config.tenants import PERSONAS, interview_ui, panelist_db_role
from app.core import interviews
from app.db.session import panelist_tx, tenant_tx
from app.web.auth import Persona
from app.web.routes import current_persona, templates

router = APIRouter(tags=["interviews"])
Viewer = Annotated[Persona, Depends(current_persona)]


def _tx(persona: Persona):
    return panelist_tx if panelist_db_role(persona.role) else tenant_tx


def _is_panelist(persona: Persona) -> bool:
    return bool(panelist_db_role(persona.role))


def _require_scheduler(persona: Persona) -> None:
    if _is_panelist(persona):
        raise HTTPException(403, "Panelists can only view assigned interviews and submit scorecards.")


def _default_tz(persona: Persona, tz: str) -> str:
    fallback = interview_ui(persona.tenant_id)["default_timezone"] if not _is_panelist(persona) else "Asia/Ho_Chi_Minh"
    try:
        return interviews.parse_tz(tz, fallback=fallback).key
    except interviews.InvalidInput:
        return fallback


def _render_detail(request: Request, persona: Persona, conn, interview_id: str, tz_name: str,
                   error: str | None = None, status_code: int = 200) -> HTMLResponse:
    is_p = _is_panelist(persona)
    view = interviews.get_interview(conn, interview_id, is_panelist=is_p, tz_name=tz_name,
                                    panelist_role=persona.role if is_p else None)
    if view is None:
        raise HTTPException(404, "Interview not found.")
    return templates.TemplateResponse(request, "interview.html", {
        "personas": PERSONAS, "persona": persona, "view": view, "viewer_is_panelist": is_p,
        "timezones": interviews.COMMON_TIMEZONES, "reasons": interviews.REASON_LABELS,
        "recommendations": interviews.RECOMMENDATION_LABELS, "error": error,
    }, status_code=status_code)


@router.get("/interviews", response_class=HTMLResponse, summary="List interviews in your pod (or assigned to you)")
def list_interviews_page(
    request: Request,
    persona: Viewer,
    status: str = "",
    tz: str = "",
    candidate_id: str = "",
    shortlist_item_id: str = "",
):
    is_p = _is_panelist(persona)
    tz_name = _default_tz(persona, tz)
    with _tx(persona)(persona) as conn:
        items = interviews.list_interviews(conn, is_panelist=is_p, tz_name=tz_name, status=status or None)
        panelist_options = [] if is_p else interviews.list_panelists(conn, persona.tenant_id)
        candidates = []
        if not is_p and persona.pod_id:
            candidates = [
                {"id": r[0], "full_name": r[1]}
                for r in conn.execute("select id::text, full_name from candidates order by full_name limit 100").fetchall()
            ]
    return templates.TemplateResponse(request, "interviews.html", {
        "personas": PERSONAS, "persona": persona, "interviews": items, "viewer_is_panelist": is_p,
        "status_filter": status, "tz": tz_name, "timezones": interviews.COMMON_TIMEZONES,
        "panelist_options": panelist_options, "candidates": candidates,
        "prefill_candidate_id": candidate_id, "prefill_shortlist_item_id": shortlist_item_id,
        "default_tz": interview_ui(persona.tenant_id)["default_timezone"],
        "error": None,
    })


@router.post("/interviews", status_code=303, summary="Create an interview")
def create_interview_route(
    request: Request,
    persona: Viewer,
    candidate_id: str = Form(""),
    title: str = Form(""),
    shortlist_item_id: str = Form(""),
    requisition_id: str = Form(""),
    panelist_keys: list[str] = Form(default=[]),
    default_timezone: str = Form(""),
):
    _require_scheduler(persona)
    tz_name = default_timezone.strip() or interview_ui(persona.tenant_id)["default_timezone"]
    with tenant_tx(persona) as conn:
        try:
            created = interviews.create_interview(
                conn, tenant_id=persona.tenant_id, pod_id=persona.pod_id,
                candidate_id=candidate_id, title=title,
                shortlist_item_id=shortlist_item_id or None,
                requisition_id=requisition_id or None,
                panelist_keys=panelist_keys,
                default_timezone=tz_name,
            )
        except interviews.InterviewNotFound as exc:
            raise HTTPException(404, str(exc) or "Candidate or shortlist item not found.")
        except interviews.InvalidInput as exc:
            raise HTTPException(422, str(exc))
    return RedirectResponse(f"/interviews/{created['id']}", status_code=303)


@router.get("/interviews/{interview_id}", response_class=HTMLResponse, summary="Interview detail, slots and scorecards")
def interview_detail_page(request: Request, interview_id: str, persona: Viewer, tz: str = ""):
    tz_name = _default_tz(persona, tz)
    with _tx(persona)(persona) as conn:
        return _render_detail(request, persona, conn, interview_id, tz_name)


@router.post("/interviews/{interview_id}/slots", status_code=303, summary="Offer an interview slot")
def offer_slot_route(
    request: Request,
    interview_id: str,
    persona: Viewer,
    starts_at: str = Form(""),
    ends_at: str = Form(""),
    timezone: str = Form("Asia/Ho_Chi_Minh"),
):
    _require_scheduler(persona)
    with tenant_tx(persona) as conn:
        try:
            interviews.offer_slot(
                conn, tenant_id=persona.tenant_id, interview_id=interview_id,
                starts_at=starts_at, ends_at=ends_at, tz_name=timezone, offered_by_role=persona.role,
            )
        except interviews.InterviewNotFound:
            raise HTTPException(404, "Interview not found.")
        except (interviews.InvalidInput, interviews.InvalidState) as exc:
            return _render_detail(request, persona, conn, interview_id, _default_tz(persona, timezone),
                                  error=str(exc), status_code=422)
    return RedirectResponse(f"/interviews/{interview_id}", status_code=303)


@router.post("/interviews/{interview_id}/slots/{slot_id}/pick", status_code=303, summary="Confirm and pick an offered slot")
def pick_slot_route(request: Request, interview_id: str, slot_id: str, persona: Viewer, tz: str = Form("")):
    _require_scheduler(persona)
    tz_name = _default_tz(persona, tz)
    with tenant_tx(persona) as conn:
        try:
            interviews.pick_slot(conn, tenant_id=persona.tenant_id, interview_id=interview_id,
                                 slot_id=slot_id, actor="recruiter", decided_by_role=persona.role)
        except interviews.InterviewNotFound:
            raise HTTPException(404, "Interview or slot not found.")
        except interviews.SlotConflict as exc:
            # Return 409 inside the transaction so interview_slot_conflict commits cleanly!
            return _render_detail(request, persona, conn, interview_id, tz_name, error=str(exc), status_code=409)
    return RedirectResponse(f"/interviews/{interview_id}", status_code=303)


@router.post("/interviews/{interview_id}/reschedule", status_code=303, summary="Reschedule a scheduled interview")
def reschedule_route(
    request: Request,
    interview_id: str,
    persona: Viewer,
    reason_code: str = Form(""),
    tz: str = Form(""),
):
    _require_scheduler(persona)
    tz_name = _default_tz(persona, tz)
    with tenant_tx(persona) as conn:
        try:
            interviews.reschedule(conn, tenant_id=persona.tenant_id, interview_id=interview_id,
                                  reason_code=reason_code, actor="recruiter")
        except interviews.InterviewNotFound:
            raise HTTPException(404, "Interview not found.")
        except interviews.InvalidInput as exc:
            return _render_detail(request, persona, conn, interview_id, tz_name, error=str(exc), status_code=422)
        except interviews.InvalidState as exc:
            return _render_detail(request, persona, conn, interview_id, tz_name, error=str(exc), status_code=409)
    return RedirectResponse(f"/interviews/{interview_id}", status_code=303)


@router.post("/interviews/{interview_id}/status", status_code=303, summary="Mark interview completed, no-show or cancelled")
def status_route(
    request: Request,
    interview_id: str,
    persona: Viewer,
    status: str = Form(""),
    reason_code: str = Form(""),
    tz: str = Form(""),
):
    _require_scheduler(persona)
    tz_name = _default_tz(persona, tz)
    with tenant_tx(persona) as conn:
        try:
            interviews.set_status(conn, tenant_id=persona.tenant_id, interview_id=interview_id,
                                  status=status, reason_code=reason_code or None, actor="recruiter")
        except interviews.InterviewNotFound:
            raise HTTPException(404, "Interview not found.")
        except interviews.InvalidInput as exc:
            return _render_detail(request, persona, conn, interview_id, tz_name, error=str(exc), status_code=422)
        except interviews.InvalidState as exc:
            return _render_detail(request, persona, conn, interview_id, tz_name, error=str(exc), status_code=409)
    return RedirectResponse(f"/interviews/{interview_id}", status_code=303)


@router.post("/interviews/{interview_id}/scorecards", status_code=303, summary="Submit a blind panelist scorecard")
def submit_scorecard_route(
    request: Request,
    interview_id: str,
    persona: Viewer,
    role_fit: str = Form(""),
    problem_solving: str = Form(""),
    communication: str = Form(""),
    recommendation: str = Form(""),
    comment: str = Form(""),
    tz: str = Form(""),
):
    if not _is_panelist(persona):
        raise HTTPException(403, "Only assigned panelists can submit scorecards.")
    tz_name = _default_tz(persona, tz)
    with panelist_tx(persona) as conn:
        try:
            interviews.submit_scorecard(
                conn, tenant_id=persona.tenant_id, pod_id=persona.pod_id, interview_id=interview_id,
                panelist_key=persona.role, role_fit=role_fit, problem_solving=problem_solving,
                communication=communication, recommendation=recommendation, comment=comment,
            )
        except interviews.InterviewNotFound:
            raise HTTPException(404, "Interview not found.")
        except interviews.InvalidInput as exc:
            return _render_detail(request, persona, conn, interview_id, tz_name, error=str(exc), status_code=422)
        except interviews.DuplicateScorecard as exc:
            return _render_detail(request, persona, conn, interview_id, tz_name, error=str(exc), status_code=409)
    return RedirectResponse(f"/interviews/{interview_id}", status_code=303)
