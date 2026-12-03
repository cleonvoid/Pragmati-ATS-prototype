"""REST API of the inbound adapters (SPEC-01 API contract), C-01-005.

POST /v1/candidates/import stores the file and queues it, then answers 202 at once; the worker parses it.
The checks run in the order the contract lists them: 401 (no persona), 400 (no key), 422 (bad board or empty
file), 413 (over 10 MB). Nothing is stored unless all of them pass.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile

from app.core import imports
from app.db.session import tenant_tx
from app.web.auth import Persona
from app.web.routes import current_persona, templates

router = APIRouter(tags=["import API"])

BOARDS = ("itviec", "topdev", "linkedin")
MAX_BYTES = 10 * 1024 * 1024
MAX_KEY_CHARS = 100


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
    },
)
def import_candidates(
    request: Request,
    board: Annotated[str, Form()],  # checked below, so a bad board is a 422 only after the 401 and 400 checks
    file: Annotated[UploadFile, File()],
    persona: Annotated[Persona, Depends(current_persona)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    if not idempotency_key or len(idempotency_key) > MAX_KEY_CHARS:
        raise HTTPException(status_code=400, detail="Idempotency-Key header is required (1 to 100 characters)")
    if board not in BOARDS:
        raise HTTPException(status_code=422, detail="board must be itviec, topdev or linkedin")
    data = file.file.read(MAX_BYTES + 1)
    if not data:
        raise HTTPException(status_code=422, detail="the file is empty")
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="the file is over 10 MB")

    from_htmx = "HX-Request" in request.headers
    try:
        with tenant_tx(persona) as conn:
            job = imports.create_job(
                conn, board, file.filename or "upload", data, idempotency_key,
                ui_trigger="import_form" if from_htmx else "import_api",
            )
            if from_htmx:
                row = imports.get_job(conn, job.id)
    except imports.KeyConflict:
        raise HTTPException(status_code=409, detail="this Idempotency-Key was already used for a different file")

    if from_htmx:
        return templates.TemplateResponse(request, "_job_row.html", {"job": row}, status_code=202)
    return {"job_id": job.id, "status": job.status, "status_url": f"/v1/imports/{job.id}"}


@router.get(
    "/v1/imports/{job_id}",
    summary="Status and counts of an import job (your tenant's jobs only)",
    responses={
        200: {"description": 'JSON {"job_id", "board", "status", "rows", "created", "merged", "needs_review", "error_code"}'},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown job, or another tenant's"},
    },
)
def import_status(job_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    with tenant_tx(persona) as conn:
        job = imports.get_job(conn, str(job_id))
    if job is None:
        raise HTTPException(status_code=404, detail="no such import job")
    return job
