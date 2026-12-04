"""Pool search, profile, notes, Log contact (SPEC-01 API contract).
C-01-002: every route was a 501 stub. C-01-009 built search; 010 and 011 still build the rest."""

import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from app.config.tenants import PERSONAS, TENANTS
from app.core import pool
from app.core.events import emit
from app.db.session import tenant_tx
from app.web.auth import Persona
from app.web.routes import current_persona, templates

router = APIRouter(tags=["pool"])
UNAUTH = {401: {"description": "No valid persona cookie"}}


@router.get(
    "/pool",
    response_class=HTMLResponse,
    summary="Search form: skill, seniority, availability, name contains",
    responses={200: {"description": "Page"}, **UNAUTH},
)
def pool_page(request: Request, persona: Annotated[Persona, Depends(current_persona)]):
    return templates.TemplateResponse(request, "pool.html", {"persona": persona, "personas": PERSONAS})


@router.get(
    "/pool/results",
    response_class=HTMLResponse,
    summary="Results fragment: the whole tenant under RLS, with the contacted flag ('by your pod' / 'by another pod')",
    responses={200: {"description": "Results fragment"}, **UNAUTH},
)
def pool_results(
    request: Request,
    persona: Annotated[Persona, Depends(current_persona)],
    skill: Annotated[str, Query()] = "",
    seniority: Annotated[str, Query()] = "",
    availability: Annotated[str, Query()] = "",
    q: Annotated[str, Query(description="Name contains")] = "",
):
    started = time.perf_counter()
    with tenant_tx(persona) as conn:
        hits = pool.search(conn, persona.pod_id, skill, seniority, availability, q)
        latency_ms = round((time.perf_counter() - started) * 1000)
        # pods_covered: how many pods the search spans (the tenant's pod list). Read here, in the web layer,
        # so the core never looks at which client this is.
        emit(conn, "pool_search", "search_form",
             {"latency_ms": latency_ms, "pods_covered": len(TENANTS[persona.tenant_id]["pods"]), "results": len(hits)})
    return templates.TemplateResponse(
        request, "_pool_results.html", {"hits": hits, "capped": len(hits) == pool.SEARCH_LIMIT}
    )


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
