"""Import pages (SPEC-01 FR-01-06), C-01-008: upload, the 1 s poll, the job page, Discard.

htmx 4 facts these pages rely on (checked against the docs and the vendored 4.0.2 source):
- a form posts a file only with hx-encoding="multipart/form-data" (otherwise the body is turned into url-encoded text);
- 4xx and 5xx responses are swapped into the page like any other, so every route an htmx request can reach answers
  with a small fragment on purpose, never with JSON or the whole picker page;
- attributes are not inherited: hx-headers, hx-target and hx-swap sit on the element that fires.

Pod names: a job belongs to the tenant (any pod may open it) but a file name can name a client, so the file name is
shown only to the pod that uploaded it. Pod ids never reach a template.
"""

import uuid
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.core.events import emit
from app.core.locks import lock_for_update
from app.db.session import tenant_tx
from app.web.auth import Persona
from app.web.routes import current_persona, templates

router = APIRouter(tags=["import pages"])

BOARDS = ("itviec", "topdev", "linkedin")
FIELD_CHARS = 200  # a raw field longer than this is cut when shown (a CV is pages long)

JOB_SELECT = """
    select id, board, file_name, status, rows, created, merged, needs_review, held_for_hr, error_code,
           to_char(created_at at time zone 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD HH24:MI') as created_at,
           uploaded_by_pod = current_setting('app.pod_id', true) as mine
      from import_jobs
"""
JOB_KEYS = ("id", "board", "file_name", "status", "rows", "created", "merged", "needs_review", "held_for_hr",
            "error_code", "created_at", "mine")


def load_jobs(conn, job_id=None, limit=10) -> list[dict]:
    """Jobs of the viewer's tenant (RLS), newest first. `mine` says whether the viewer's pod uploaded it."""
    if job_id is None:
        rows = conn.execute(JOB_SELECT + " order by import_jobs.created_at desc limit %s", (limit,)).fetchall()
    else:
        rows = conn.execute(JOB_SELECT + " where id = %s", (job_id,)).fetchall()
    jobs = [dict(zip(JOB_KEYS, row)) for row in rows]
    for job in jobs:
        job["id"] = str(job["id"])
    return jobs


def panel_response(request: Request, job: dict | None = None, error: str | None = None, status_code: int = 200):
    """The upload panel: the form (with a key that is new on every render), a message, and the job just queued.
    The form's reply replaces the whole panel, which is how the key is renewed after every upload."""
    return templates.TemplateResponse(
        request, "_import_panel.html",
        {"key": str(uuid.uuid4()), "boards": BOARDS, "job": job, "error": error}, status_code=status_code,
    )


def fragment_404(what: str) -> HTMLResponse:
    return HTMLResponse(f'<div class="job error">{what}</div>', status_code=404)


@router.get(
    "/imports",
    response_class=HTMLResponse,
    summary="Upload form and recent jobs (a queued or running job polls every 1 s)",
    responses={200: {"description": "Page"}, 401: {"description": "No valid persona cookie"}},
)
def imports_page(request: Request, persona: Annotated[Persona, Depends(current_persona)]):
    with tenant_tx(persona) as conn:
        jobs = load_jobs(conn)
    return templates.TemplateResponse(
        request, "imports.html",
        {"persona": persona, "personas": _personas(), "key": str(uuid.uuid4()), "boards": BOARDS, "job": None,
         "error": None, "jobs": jobs},
    )


def _personas():
    from app.config.tenants import PERSONAS

    return PERSONAS


@router.get(
    "/imports/{job_id}",
    response_class=HTMLResponse,
    summary="Job counts and the rows that need review (a recruiter sees only 'N rows held for HR review')",
    responses={
        200: {"description": "Page"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown job, or another tenant's"},
    },
)
def import_job_page(request: Request, job_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    with tenant_tx(persona) as conn:
        jobs = load_jobs(conn, job_id=str(job_id))
        # RLS: a row held for HR is not returned to a recruiter, so it can't be listed or counted from here.
        review = conn.execute(
            "select id, row_no, status, reason, raw from import_rows"
            " where job_id = %s and status in ('needs_review', 'discarded') order by row_no",
            (str(job_id),),
        ).fetchall() if jobs else []
    if not jobs:
        return templates.TemplateResponse(
            request, "job_missing.html", {"persona": persona, "personas": _personas()}, status_code=404
        )
    return templates.TemplateResponse(
        request, "job.html",
        {"persona": persona, "personas": _personas(), "job": jobs[0], "rows": [_review_row(r) for r in review]},
    )


def _review_row(row) -> dict:
    row_id, row_no, status, reason, raw = row
    fields = []
    for name, value in (raw or {}).items():
        text = value if isinstance(value, str) else ", ".join(map(str, value)) if isinstance(value, list) else str(value)
        if len(text) > FIELD_CHARS:
            text = text[:FIELD_CHARS] + "…"
        fields.append((name, text))
    return {"id": str(row_id), "row_no": row_no, "status": status, "reason": reason, "fields": fields}


@router.get(
    "/imports/{job_id}/status",
    response_class=HTMLResponse,
    summary="Job row fragment for the 1 s poll (no hx-trigger once the job is finished)",
    responses={
        200: {"description": "Job row fragment"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown job, or another tenant's"},
    },
)
def import_job_status(request: Request, job_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    with tenant_tx(persona) as conn:
        jobs = load_jobs(conn, job_id=str(job_id))
    if not jobs:
        return fragment_404("This import job is not available.")
    return templates.TemplateResponse(request, "_job_row.html", {"job": jobs[0]})


@router.post(
    "/imports/{job_id}/rows/{row_id}/discard",
    response_class=HTMLResponse,
    summary="Discard a needs-review row (kept for audit, status 'discarded')",
    responses={
        200: {"description": "Row fragment, now 'discarded'"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown row, another tenant's or another pod's, or one RLS hides from you"},
        409: {"description": "Row is not in needs_review (being imported, discarded, or imported); the fragment says so"},
    },
)
def discard_row(request: Request, job_id: UUID, row_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    with tenant_tx(persona) as conn:
        # The lock goes through the one helper (lock order, CLAUDE.md). Two people discarding the same row at once, or a
        # Discard racing a fix: the second waits here, then reads the new status below and gets 409.
        lock_for_update(conn, import_row_id=str(row_id))
        found = conn.execute(
            "select r.id, r.row_no, r.status, r.reason, r.raw, j.uploaded_by_pod"
            "  from import_rows r join import_jobs j on j.id = r.job_id"
            " where r.id = %s and r.job_id = %s",
            (str(row_id), str(job_id)),
        ).fetchone()
        # Only the pod that uploaded the job may change its rows (SPEC-05 FR-05-13). RLS refuses the update too; this
        # check makes another pod's answer the same 404 as an unknown row, rather than a 200 that changed nothing.
        if found is None or found[5] != persona.pod_id:
            return fragment_404("This row is not available.")
        if found[2] != "needs_review":
            row = _review_row(found[:5])
            note = {
                "discarded": "Already discarded.",
                "fix_queued": "Already being imported.",
            }.get(found[2], "This row was imported; there is nothing to discard.")
            return templates.TemplateResponse(
                request, "_review_row.html", {"row": row, "job_id": str(job_id), "note": note}, status_code=409
            )
        conn.execute("update import_rows set status = 'discarded', discarded_at = now() where id = %s", (str(row_id),))
        emit(conn, "import_row_discarded", "discard_row", {"job_id": str(job_id), "row_id": str(row_id)})
        row = _review_row((found[0], found[1], "discarded", found[3], found[4]))
    return templates.TemplateResponse(request, "_review_row.html", {"row": row, "job_id": str(job_id), "note": None})


# Row 05 (SPEC-05): the two routes exist in the OpenAPI before their handlers. C-05-005 builds them.


@router.post(
    "/imports/{job_id}/rows/{row_id}/fix",
    response_class=HTMLResponse,
    summary="Save the edited fields of a needs-review row and queue it for the worker to import (not built yet: 501)",
    responses={
        200: {"description": "Row fragment showing 'Importing…'; it polls the row's status every 1 s"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown row, another tenant's or another pod's, or one RLS hides from you"},
        409: {"description": "Row can't be edited now (being imported, imported, discarded, or a reason not editable)"},
        422: {"description": "A field is too long: the form again, filled in, naming the field (never its value)"},
        501: {"description": "Not built yet (C-05-005)"},
    },
)
def fix_row(request: Request, job_id: UUID, row_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    return HTMLResponse('<div class="job error">Edit and import is not built yet.</div>', status_code=501)


@router.get(
    "/imports/{job_id}/rows/{row_id}/status",
    response_class=HTMLResponse,
    summary="Fixed row's fragment for the 1 s poll, from import_row_status (not built yet: 501)",
    responses={
        200: {"description": "Row fragment: still importing, imported after edit, back in review, or held for HR"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Your pod has no status for this row (another pod's, unknown, or never fixed)"},
        501: {"description": "Not built yet (C-05-005)"},
    },
)
def fix_row_status(request: Request, job_id: UUID, row_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    return HTMLResponse('<div class="job error">Edit and import is not built yet.</div>', status_code=501)
