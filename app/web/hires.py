"""Hires pages and the offer form (SPEC-02 API contract).
C-02-002: every route is a 501 stub; C-02-008 builds them. Each stub keeps the persona dependency (no persona = 401)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import HTMLResponse

from app.web.auth import Persona
from app.web.routes import current_persona

router = APIRouter(tags=["hires"])
UNAUTH = {401: {"description": "No valid persona cookie"}}
UNKNOWN = {404: {"description": "Unknown, or not visible to this persona (same 404)"}}
BUILT_IN = {501: {"description": "Not built yet (C-02-008)"}}


def not_built():
    raise HTTPException(status_code=501, detail="not built yet (C-02-008)")


@router.get(
    "/hires",
    response_class=HTMLResponse,
    summary="Hires page: accepted offers with masked IDs, status and reason; polls while queued or held",
    responses={200: {"description": "Page"}, **UNAUTH, 404: {"description": "Tenant without hire_handoff"}, **BUILT_IN},
)
def hires_page(persona: Annotated[Persona, Depends(current_persona)]):
    not_built()


@router.get(
    "/hires/{hire_id}/status",
    response_class=HTMLResponse,
    summary="One hire row fragment (htmx polls it while the hire is queued or held)",
    responses={200: {"description": "Row fragment"}, **UNAUTH, **UNKNOWN, **BUILT_IN},
)
def hire_status(hire_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    not_built()


@router.post(
    "/hires/{hire_id}/confirm",
    response_class=HTMLResponse,
    summary="Confirm an accepted offer: save the fields, ask the directory, then queue it or reject it with a reason",
    responses={
        200: {"description": "Row fragment: queued, or rejected with a fixed reason"},
        **UNAUTH,
        **UNKNOWN,
        409: {"description": "Hire is queued, held, sent, failed or cancelled"},
        422: {"description": "Bad start_date"},
        503: {"description": "Fragment: can't check with PeopleCore right now; the hire stays as it was"},
        **BUILT_IN,
    },
)
def hire_confirm(
    hire_id: UUID,
    persona: Annotated[Persona, Depends(current_persona)],
    national_id: Annotated[str, Form()] = "",
    branch_code: Annotated[str, Form()] = "",
    start_date: Annotated[str, Form(description="ISO date, YYYY-MM-DD")] = "",
):
    not_built()


@router.post(
    "/hires/{hire_id}/retry",
    response_class=HTMLResponse,
    summary="Retry a failed hire: the same outbox row goes back to pending with attempts reset",
    responses={
        200: {"description": "Row fragment: queued"},
        **UNAUTH,
        **UNKNOWN,
        409: {"description": "The hire is not failed (including a status that changed a moment earlier)"},
        **BUILT_IN,
    },
)
def hire_retry(hire_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    not_built()


@router.post(
    "/hires/{hire_id}/cancel",
    response_class=HTMLResponse,
    summary="Cancel a hire that is accepted, rejected or failed (a queued or held one is already with payroll)",
    responses={
        200: {"description": "Row fragment: cancelled"},
        **UNAUTH,
        **UNKNOWN,
        409: {"description": "The hire is not accepted, rejected or failed (including a status that changed a moment earlier)"},
        **BUILT_IN,
    },
)
def hire_cancel(hire_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    not_built()


@router.post(
    "/candidates/{candidate_id}/hires",
    status_code=303,
    summary="Record an accepted offer from the profile (form body only; 303 to /hires when valid)",
    responses={
        303: {"description": "Valid: a new hire, or the candidate's existing hire corrected. Location is /hires, no ID"},
        200: {"description": "Rejected: the form fragment is re-shown filled in with the fixed message (the hire is kept as rejected)"},
        **UNAUTH,
        404: {"description": "Candidate invisible to this persona, or tenant without hire_handoff"},
        409: {"description": "The candidate's hire is queued, held or sent, or a second offer lost on the index; nothing changes"},
        422: {"description": "Bad start_date: form fragment"},
        503: {"description": "PeopleCore unreachable: form fragment, nothing created"},
        **BUILT_IN,
    },
)
def record_offer(
    candidate_id: UUID,
    persona: Annotated[Persona, Depends(current_persona)],
    national_id: Annotated[str, Form()] = "",
    branch_code: Annotated[str, Form()] = "",
    start_date: Annotated[str, Form(description="ISO date, YYYY-MM-DD")] = "",
):
    not_built()
