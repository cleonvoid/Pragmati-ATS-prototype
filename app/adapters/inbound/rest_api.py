"""REST API of the inbound adapters (SPEC-01 API contract), C-01-005.

POST /v1/candidates/import stores the file and queues it, then answers 202 at once; the worker parses it.
The checks run in the order the contract lists them: 401 (no persona), 400 (no key), 422 (bad board or empty
file), 413 (over 10 MB). Nothing is stored unless all of them pass.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile

from app.config.tenants import TENANTS
from app.core import imports, postings
from app.db.session import tenant_tx
from app.web import imports as imports_pages
from app.web.auth import Persona
from app.web.routes import current_persona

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
    persona: Annotated[Persona, Depends(current_persona)],
    board: Annotated[str, Form()] = "",  # checked below, so a bad board is a 422 only after the 401 and 400 checks
    file: Annotated[UploadFile | None, File()] = None,
    source_tag: Annotated[str, Form()] = "",
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    from_htmx = "HX-Request" in request.headers

    def refuse(status_code: int, message: str):
        """curl gets JSON. htmx 4 swaps a 4xx into the page, so the page gets its upload panel back with the message."""
        if from_htmx:
            return imports_pages.panel_response(request, error=message, status_code=status_code)
        raise HTTPException(status_code=status_code, detail=message)

    if not idempotency_key or len(idempotency_key) > MAX_KEY_CHARS:
        return refuse(400, "Idempotency-Key header is required (1 to 100 characters)")
    if board not in BOARDS:
        return refuse(422, "board must be itviec, topdev or linkedin")
    cleaned_tag = source_tag.strip().lower() or None
    if cleaned_tag is not None and not postings.source_tag_ok(cleaned_tag):
        return refuse(422, "source_tag must be 3 to 48 lowercase letters, digits, - or _ with no 8+ digit runs")
    data = file.file.read(MAX_BYTES + 1) if file is not None else b""
    if not data:
        return refuse(422, "the file is empty" if file is not None else "choose a file to upload")
    if len(data) > MAX_BYTES:
        return refuse(413, "the file is over 10 MB")

    try:
        with tenant_tx(persona) as conn:
            job = imports.create_job(
                conn, board, file.filename or "upload", data, idempotency_key,
                ui_trigger="import_form" if from_htmx else "import_api",
                source_tag=cleaned_tag,
            )
            shown = imports_pages.load_jobs(conn, job_id=job.id)[0] if from_htmx else None
            pod_postings = postings.list_for_pod(conn) if from_htmx else []
    except imports.KeyConflict:
        return refuse(409, "this Idempotency-Key was already used for a different file")

    if from_htmx:
        return imports_pages.panel_response(request, job=shown, postings=pod_postings, status_code=202)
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


@router.get(
    "/v1/hires/{hire_id}",
    summary="Status of a hand-off: hire status, reason code, outbox status and attempts (your tenant's hires only)",
    responses={
        200: {"description": '{"hire_id", "status", "reason", "outbox_status", "attempts"}'},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown, or not visible to this persona (same 404)"},
    },
)
def hire_status(hire_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    """Five fields and nothing else: no name, no national ID. The outbox row is the one for the hire's current round."""
    if not TENANTS[persona.tenant_id]["hire_handoff"]:
        raise HTTPException(status_code=404, detail="no such hire")
    with tenant_tx(persona) as conn:
        row = conn.execute(
            "select h.id::text, h.status, h.reason, o.status, o.attempts "
            "from hires h left join outbox o on o.idempotency_key = 'handoff:' || h.id::text || ':' || h.round::text "
            "where h.id = %s",
            (str(hire_id),),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such hire")
    return {"hire_id": row[0], "status": row[1], "reason": row[2], "outbox_status": row[3], "attempts": row[4] or 0}
