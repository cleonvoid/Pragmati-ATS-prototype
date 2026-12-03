"""Import pages (SPEC-01 API contract). C-01-002: every route is a 501 stub; C-01-008 builds the pages."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse

from app.web.auth import Persona
from app.web.routes import current_persona

router = APIRouter(tags=["import pages"])
NOT_BUILT = "not built yet (C-01-008)"


@router.get(
    "/imports",
    response_class=HTMLResponse,
    summary="Upload form and recent jobs (a queued or running job polls every 1 s)",
    responses={200: {"description": "Page"}, 401: {"description": "No valid persona cookie"}, 501: {"description": NOT_BUILT}},
)
def imports_page(persona: Annotated[Persona, Depends(current_persona)]):
    raise HTTPException(status_code=501, detail=NOT_BUILT)


@router.get(
    "/imports/{job_id}",
    response_class=HTMLResponse,
    summary="Job counts and the rows that need review (a recruiter sees only 'N rows held for HR review')",
    responses={
        200: {"description": "Page"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown job, or another tenant's"},
        501: {"description": NOT_BUILT},
    },
)
def import_job_page(job_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    raise HTTPException(status_code=501, detail=NOT_BUILT)


@router.get(
    "/imports/{job_id}/status",
    response_class=HTMLResponse,
    summary="Job row fragment for the 1 s poll (no hx-trigger once the job is finished)",
    responses={
        200: {"description": "Job row fragment"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown job, or another tenant's"},
        501: {"description": NOT_BUILT},
    },
)
def import_job_status(job_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    raise HTTPException(status_code=501, detail=NOT_BUILT)


@router.post(
    "/imports/{job_id}/rows/{row_id}/discard",
    response_class=HTMLResponse,
    summary="Discard a needs-review row (kept for audit, status 'discarded')",
    responses={
        200: {"description": "Row fragment, now 'discarded'"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown row, or another tenant's"},
        409: {"description": "Row is not in needs_review (already discarded, or imported)"},
        501: {"description": NOT_BUILT},
    },
)
def discard_row(job_id: UUID, row_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    raise HTTPException(status_code=501, detail=NOT_BUILT)
