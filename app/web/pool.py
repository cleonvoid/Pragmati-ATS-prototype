"""Pool search, profile, notes, Log contact (SPEC-01 API contract).
C-01-002: every route is a 501 stub; C-01-009, 010 and 011 build them."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query
from fastapi.responses import HTMLResponse

from app.web.auth import Persona
from app.web.routes import current_persona

router = APIRouter(tags=["pool"])
UNAUTH = {401: {"description": "No valid persona cookie"}}


@router.get(
    "/pool",
    response_class=HTMLResponse,
    summary="Search form: skill, seniority, availability, name contains",
    responses={200: {"description": "Page"}, **UNAUTH, 501: {"description": "Not built yet (C-01-009)"}},
)
def pool_page(persona: Annotated[Persona, Depends(current_persona)]):
    raise HTTPException(status_code=501, detail="not built yet (C-01-009)")


@router.get(
    "/pool/results",
    response_class=HTMLResponse,
    summary="Results fragment: the whole tenant under RLS, with the contacted flag ('by your pod' / 'by another pod')",
    responses={200: {"description": "Results fragment"}, **UNAUTH, 501: {"description": "Not built yet (C-01-009)"}},
)
def pool_results(
    persona: Annotated[Persona, Depends(current_persona)],
    skill: Annotated[str, Query()] = "",
    seniority: Annotated[str, Query()] = "",
    availability: Annotated[str, Query()] = "",
    q: Annotated[str, Query(description="Name contains")] = "",
):
    raise HTTPException(status_code=501, detail="not built yet (C-01-009)")


@router.get(
    "/candidates/{candidate_id}",
    response_class=HTMLResponse,
    summary="Profile: shared fields, consent, sources, submittals, this pod's notes only",
    responses={
        200: {"description": "Profile page"},
        **UNAUTH,
        404: {"description": "Unknown, another tenant's, or exec_band_L9 for a recruiter (all the same 404)"},
        501: {"description": "Not built yet (C-01-010)"},
    },
)
def profile_page(candidate_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    raise HTTPException(status_code=501, detail="not built yet (C-01-010)")


@router.post(
    "/candidates/{candidate_id}/notes",
    status_code=303,
    summary="Add a note visible only to your pod",
    responses={
        303: {"description": "Redirect to the profile"},
        **UNAUTH,
        404: {"description": "Candidate not visible to you"},
        422: {"description": "Body empty or over 2000 characters"},
        501: {"description": "Not built yet (C-01-010)"},
    },
)
def add_note(
    candidate_id: UUID,
    persona: Annotated[Persona, Depends(current_persona)],
    body: Annotated[str, Form(min_length=1, max_length=2000)],
):
    raise HTTPException(status_code=501, detail="not built yet (C-01-010)")


@router.post(
    "/candidates/{candidate_id}/contact",
    status_code=303,
    summary="Log contact: sets contacted_at on your pod's submittal, creating an active one if needed",
    responses={
        303: {"description": "Redirect to the profile"},
        **UNAUTH,
        404: {"description": "Candidate not visible to you"},
        501: {"description": "Not built yet (C-01-011)"},
    },
)
def log_contact(candidate_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    raise HTTPException(status_code=501, detail="not built yet (C-01-011)")
