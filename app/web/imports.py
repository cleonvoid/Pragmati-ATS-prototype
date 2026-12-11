"""Import pages (SPEC-01 FR-01-06), C-01-008: upload, the 1 s poll, the job page, Discard; and (row 05, SPEC-05) Edit
and import on a review row, with its own 1 s poll.

htmx 4 facts these pages rely on (checked against the docs and the vendored 4.0.2 source):
- a form posts a file only with hx-encoding="multipart/form-data" (otherwise the body is turned into url-encoded text);
- 4xx and 5xx responses are swapped into the page like any other, so every route an htmx request can reach answers
  with a small fragment on purpose, never with JSON or the whole picker page;
- attributes are not inherited: hx-headers, hx-target and hx-swap sit on the element that fires.

Pod names: a job belongs to the tenant (any pod may open it) but a file name can name a client, so the file name is
shown only to the pod that uploaded it. Pod ids never reach a template.
"""

import uuid
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app import settings
from app.adapters.inbound import boards
from app.core import imports, postings
from app.core.identity import phone_unrecognised
from app.core.events import emit
from app.core.locks import lock_for_update
from app.db.session import tenant_tx
from app.web.auth import Persona
from app.web.inspector import inspector_on
from app.web.routes import current_persona, templates

router = APIRouter(tags=["import pages"])

BOARDS = ("itviec", "topdev", "linkedin")
TRICKY_CSV = Path(__file__).resolve().parents[2] / "fixtures" / "demo" / "tricky_cvs.csv"  # SPEC-16 FR-16-13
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


def panel_response(request: Request, job: dict | None = None, error: str | None = None,
                   postings_list: list[dict] | None = None, *, postings: list[dict] | None = None,
                   status_code: int = 200):
    """The upload panel: the form (with a key that is new on every render), a message, and the job just queued.
    The form's reply replaces the whole panel, which is how the key is renewed after every upload."""
    return templates.TemplateResponse(
        request, "_import_panel.html",
        {"key": str(uuid.uuid4()), "boards": BOARDS, "job": job, "error": error,
         "postings": postings if postings is not None else (postings_list or [])},
        status_code=status_code,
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
        pod_postings = postings.list_for_pod(conn)
    return templates.TemplateResponse(
        request, "imports.html",
        {"persona": persona, "personas": _personas(), "key": str(uuid.uuid4()), "boards": BOARDS, "job": None,
         "error": None, "jobs": jobs, "postings": pod_postings, "tricky": settings.demo_inspector()},
    )


@router.post(
    "/imports/sample/tricky",
    response_class=HTMLResponse,
    status_code=202,
    dependencies=[Depends(inspector_on)],
    summary="Load sample: tricky CVs (DEMO_INSPECTOR=1 only): the same import as an upload of fixtures/demo/tricky_cvs.csv",
    responses={202: {"description": "The upload panel with the queued job"}, 404: {"description": "DEMO_INSPECTOR is off"}},
)
def load_tricky_sample(request: Request, persona: Annotated[Persona, Depends(current_persona)]):
    with tenant_tx(persona) as conn:  # a fresh key every click: a new job, which merges into the first one's candidates
        job = imports.create_job(conn, "topdev", TRICKY_CSV.name, TRICKY_CSV.read_bytes(), str(uuid.uuid4()),
                                 ui_trigger="load_sample")
        shown = load_jobs(conn, job_id=job.id)[0]
    return panel_response(request, job=shown, status_code=202)


def _personas():
    from app.config.tenants import PERSONAS

    return PERSONAS


# Review rows (row 01) and fixing them (row 05, SPEC-05) --------------------------------------------------------------

REVIEW_STATUSES = ("needs_review", "discarded", "fix_queued", "imported_after_edit")
ROW_SELECT = """
    select r.id::text, r.row_no, r.status, r.reason, r.raw, r.edited, r.candidate_id::text, r.fix_outcome,
           j.board, j.uploaded_by_pod,
           r.candidate_id is not null and not exists (select 1 from candidates c where c.id = r.candidate_id) as hidden
      from import_rows r join import_jobs j on j.id = r.job_id
"""
# hidden: the row went to a candidate this viewer's RLS hides (an HR exec's fix merged into exec_band_L9): shown as held.
ROW_KEYS = ("id", "row_no", "status", "reason", "raw", "edited", "candidate_id", "fix_outcome", "board", "uploaded_by_pod",
            "hidden")
FIELD_MAX, SKILLS_MAX = 200, 500  # characters, per field of the Edit and import form (FR-05-11)
PHONE_NOT_RECOGNISED = "Phone not recognised: check the number"  # never followed by the value (FIX-03)
# The 409 note when a fix can't be queued, by the row's status now (SPEC-05 API contract).
CONFLICT_NOTES = {
    "fix_queued": "Already being imported.",
    "imported": "Already imported.",
    "merged": "Already imported.",
    "imported_after_edit": "Already imported.",
    "discarded": "Discarded.",
}


def load_row(conn, job_id: str, row_id: str) -> dict | None:
    """One import row with its job's board and uploading pod, or None (unknown, another job's, or hidden by RLS)."""
    found = conn.execute(ROW_SELECT + " where r.id = %s and r.job_id = %s", (row_id, job_id)).fetchone()
    return dict(zip(ROW_KEYS, found)) if found else None


def can_edit(row: dict) -> bool:
    """Edit and import is offered only on a needs-review row whose reason a recruiter can fix (FR-05-01, 02): never on
    restricted_match (HR only), discarded, imported or queued rows. Rows are listed only to the uploading pod."""
    return row["status"] == "needs_review" and row["reason"] in imports.EDITABLE_REASONS


def _shown(fields: dict | None) -> list[tuple[str, str]]:
    """(name, text) for each field, a long one cut (a CV is pages long)."""
    shown = []
    for name, value in (fields or {}).items():
        text = value if isinstance(value, str) else ", ".join(map(str, value)) if isinstance(value, list) else str(value)
        if len(text) > FIELD_CHARS:
            text = text[:FIELD_CHARS] + "…"
        shown.append((name, text))
    return shown


def review_view(row: dict, typed: dict | None = None) -> dict:
    """What _review_row.html shows. `typed`: the form as just submitted (a 422 re-shows it, filled in)."""
    view = {k: row[k] for k in ("id", "row_no", "status", "reason", "candidate_id", "fix_outcome", "hidden")}
    if row["hidden"]:
        return view  # rendered as a held row: nothing else of it is shown
    view["fields"] = _shown(row["raw"])
    view["editable"] = can_edit(row)
    view["form"], view["edited_fields"] = [], []
    if view["editable"]:  # prefilled from the last edit if there is one, else the raw fields
        view["form"] = boards.form_values(row["board"], {**(row["edited"] or row["raw"]), **(typed or {})})
    elif row["edited"]:  # kept for audit (e.g. the HR exec looking at a fix held for HR, KL-05-01)
        view["edited_fields"] = [(label, text) for _, label, text in boards.form_values(row["board"], row["edited"])]
    return view


def review_response(request: Request, job_id, row: dict, note=None, error=None, typed=None, status_code=200):
    return templates.TemplateResponse(
        request, "_review_row.html",
        {"row": review_view(row, typed), "job_id": str(job_id), "note": note, "error": error}, status_code=status_code,
    )


def fix_status_response(request: Request, job_id, row_id, status: str, row_no=None):
    return templates.TemplateResponse(
        request, "_fix_status.html", {"job_id": str(job_id), "row_id": str(row_id), "status": status, "row_no": row_no}
    )


@router.get(
    "/imports/{job_id}",
    response_class=HTMLResponse,
    summary="Job counts, and for the uploading pod the rows to review and fix (a recruiter sees only 'N rows held for HR review')",
    responses={
        200: {"description": "Page. Other pods see the counts only (SPEC-05 FR-05-14)"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown job, or another tenant's"},
    },
)
def import_job_page(request: Request, job_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    rows, fixed = [], None
    with tenant_tx(persona) as conn:
        jobs = load_jobs(conn, job_id=str(job_id))
        if jobs and jobs[0]["mine"]:
            # Only the pod that uploaded the job sees its rows: another pod could otherwise watch a fixed row vanish
            # (held for HR) and link it to the row's contacts. RLS: a row held for HR is not returned to a recruiter.
            rows = [dict(zip(ROW_KEYS, r)) for r in conn.execute(
                ROW_SELECT + " where r.job_id = %s and r.status = any(%s) order by r.row_no",
                (str(job_id), list(REVIEW_STATUSES)),
            )]
            # "Fixed later": from the pod-private status table, so a row held for HR is counted without being shown.
            # A fix merged into a candidate this viewer can't see counts as held, as its row shows (B-30).
            imported, held, total = conn.execute(
                "select count(*) filter (where s.status = 'imported_after_edit' and not coalesce(h.hidden, false)),"
                " count(*) filter (where s.status = 'held_for_hr' or coalesce(h.hidden, false)), count(*)"
                " from import_row_status s left join lateral (select r.candidate_id is not null and not exists"
                " (select 1 from candidates c where c.id = r.candidate_id) as hidden from import_rows r where r.id = s.row_id) h"
                " on true where s.job_id = %s",
                (str(job_id),),
            ).fetchone()
            fixed = {"imported": imported, "held": held} if total else None
    if not jobs:
        return templates.TemplateResponse(
            request, "job_missing.html", {"persona": persona, "personas": _personas()}, status_code=404
        )
    shown = [
        {"queued": True, "id": r["id"], "row_no": r["row_no"]} if r["status"] == "fix_queued" else review_view(r)
        for r in rows
    ]
    return templates.TemplateResponse(
        request, "job.html",
        {"persona": persona, "personas": _personas(), "job": jobs[0], "rows": shown, "fixed": fixed},
    )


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
        row = load_row(conn, str(job_id), str(row_id))
        # Only the pod that uploaded the job may change its rows (SPEC-05 FR-05-13). RLS refuses the update too; this
        # check makes another pod's answer the same 404 as an unknown row, rather than a 200 that changed nothing.
        if row is None or row["uploaded_by_pod"] != persona.pod_id:
            return fragment_404("This row is not available.")
        if row["status"] != "needs_review":
            note = {
                "discarded": "Already discarded.",
                "fix_queued": "Already being imported.",
            }.get(row["status"], "This row was imported; there is nothing to discard.")
            return review_response(request, job_id, row, note=note, status_code=409)
        conn.execute("update import_rows set status = 'discarded', discarded_at = now() where id = %s", (str(row_id),))
        emit(conn, "import_row_discarded", "discard_row", {"job_id": str(job_id), "row_id": str(row_id)})
        row["status"] = "discarded"
    return review_response(request, job_id, row)


async def form_fields(request: Request) -> dict:
    """The submitted form as a plain dict. A dependency, so the route itself stays a plain function like the others.
    The field names are the board's own (e.g. "First Name"), so they can't be declared as Form() parameters."""
    return dict(await request.form())


def too_long(board: str, form: dict) -> str | None:
    """The message for the first editable field over its limit, naming the field and never repeating its value."""
    for field in boards.EDITABLE_FIELDS[board]:
        limit = SKILLS_MAX if field in boards.SKILLS_FIELDS else FIELD_MAX
        if len(form.get(field) or "") > limit:
            return f"{boards.FIELD_LABELS[field]} is too long ({limit} characters at most)"
    return None


def unreadable_phone(board: str, form: dict) -> str | None:
    """The message when the typed phone can't be read (FIX-03): accepted, it would be stored unread and never used to
    spot a duplicate. An empty phone is fine; so is a valid number of another country written with + and its code."""
    for field in boards.EDITABLE_FIELDS[board]:
        if field in boards.PHONE_FIELDS and phone_unrecognised(form.get(field)):
            return PHONE_NOT_RECOGNISED
    return None


@router.post(
    "/imports/{job_id}/rows/{row_id}/fix",
    response_class=HTMLResponse,
    summary="Save the edited fields of a needs-review row and queue it for the worker to import (never imports here)",
    responses={
        200: {"description": "Row fragment showing 'Importing…'; it polls the row's status every 1 s"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Unknown row, another tenant's or another pod's, or one RLS hides from you"},
        409: {"description": "Row can't be edited now (being imported, imported, discarded, or a reason not editable)"},
        422: {"description": "A field is too long, or the phone can't be read: the form again, filled in, naming the field "
                              "(never its value)"},
    },
)
def fix_row(
    request: Request,
    job_id: UUID,
    row_id: UUID,
    persona: Annotated[Persona, Depends(current_persona)],
    form: Annotated[dict, Depends(form_fields)],
):
    with tenant_tx(persona) as conn:
        row = load_row(conn, str(job_id), str(row_id))
        if row is None or row["uploaded_by_pod"] != persona.pod_id:
            return fragment_404("This row is not available.")
        board = row["board"]
        error = (too_long(board, form) or unreadable_phone(board, form)) if can_edit(row) else None
        if error:  # nothing is written; the form comes back as typed
            typed_text = {field: form.get(field) or "" for field in boards.EDITABLE_FIELDS[board]}
            return review_response(request, job_id, row, error=error, typed=typed_text, status_code=422)
        result = imports.queue_fix(conn, str(job_id), str(row_id), boards.typed_from_form(board, form))
        if result.outcome == imports.CONFLICT:
            now = load_row(conn, str(job_id), str(row_id))
            note = CONFLICT_NOTES.get(now["status"], "This row can't be edited.")
            return review_response(request, job_id, now, note=note, status_code=409)
    if result.outcome == imports.NOT_FOUND:
        return fragment_404("This row is not available.")
    return fix_status_response(request, job_id, row_id, "fix_queued", row["row_no"])


@router.get(
    "/imports/{job_id}/rows/{row_id}/status",
    response_class=HTMLResponse,
    summary="Fixed row's fragment for the 1 s poll, from the pod-private import_row_status",
    responses={
        200: {"description": "Row fragment: still importing (polls), imported after edit, back in review, or held for HR"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Your pod has no status for this row (another pod's, unknown, or never fixed)"},
    },
)
def fix_row_status(request: Request, job_id: UUID, row_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    row = None
    with tenant_tx(persona) as conn:
        found = conn.execute(
            "select status from import_row_status where row_id = %s and job_id = %s", (str(row_id), str(job_id))
        ).fetchone()
        if found and found[0] in ("imported_after_edit", "still_needs_review"):
            row = load_row(conn, str(job_id), str(row_id))
    if found is None:
        return fragment_404("This row is not available.")
    if found[0] in ("fix_queued", "held_for_hr"):  # held: no row, no reason, nothing typed (FR-05-08)
        return fix_status_response(request, job_id, row_id, found[0])
    if row is None:
        return fragment_404("This row is not available.")
    if row["hidden"]:  # merged into a candidate this viewer can't see: the same answer as a held row (B-30)
        return fix_status_response(request, job_id, row_id, "held_for_hr")
    return review_response(request, job_id, row)
