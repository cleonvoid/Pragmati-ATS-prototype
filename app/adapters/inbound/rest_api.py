"""REST API of the inbound adapters (SPEC-01 API contract). C-01-002: every route is a 501 stub.

The paths, parameters and documented responses are the contract; C-01-005 fills in the bodies.
Every stub keeps the persona dependency, so a request with no valid persona is already 401.
"""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile

from app.web.auth import Persona
from app.web.routes import current_persona

router = APIRouter(tags=["import API"])


@router.post(
    "/v1/candidates/import",
    status_code=202,
    summary="Upload a board export; returns a job id at once, the worker parses it",
    responses={
        202: {"description": 'JSON {"job_id", "status": "queued", "status_url"}; a repeat key + same file returns the same job_id'},
        400: {"description": "Missing Idempotency-Key header"},
        401: {"description": "No valid persona cookie"},
        409: {"description": "Same Idempotency-Key, different file"},
        413: {"description": "File over 10 MB"},
        422: {"description": "Unknown board or empty file"},
        501: {"description": "Not built yet (C-01-005)"},
    },
)
def import_candidates(
    board: Annotated[Literal["itviec", "topdev", "linkedin"], Form()],
    file: Annotated[UploadFile, File()],
    persona: Annotated[Persona, Depends(current_persona)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=100)] = None,
):
    raise HTTPException(status_code=501, detail="not built yet (C-01-005)")


@router.get(
    "/v1/imports/{job_id}",
    summary="Status and counts of an import job (your tenant's jobs only)",
    responses={
        200: {"description": 'JSON {"job_id", "board", "status", "rows", "created", "merged", "needs_review", "error_code"}'},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown job, or another tenant's"},
        501: {"description": "Not built yet (C-01-005)"},
    },
)
def import_status(job_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    raise HTTPException(status_code=501, detail="not built yet (C-01-005)")
