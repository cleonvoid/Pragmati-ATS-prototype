"""Hires pages and the offer form (SPEC-02 API contract), C-02-008.

C-02-002 made every route a 501 stub; this builds them. The rules (validation, one open hire, Retry, Cancel) live in
app/core/hires.py; this layer parses the form, calls the core with the tenant's own adapters (from the config map), and
renders. Two things to remember:

- htmx 4 swaps a 4xx/5xx reply into the page, so every error is answered on purpose: the row (or the form) again, with a
  fixed message and the right status code. A message never repeats what was typed.
- The national ID arrives in a POST body only, and is never put in an address, a redirect, a log line or an error text.
  The forms are shown again filled in (the recruiter's own input), and the list shows the ID masked.

Each route is a plain `def`, so FastAPI runs it in a worker thread: the HTTP check to the HR system (2 s timeout) never
blocks the event loop.
"""

from datetime import date, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.config import tenants as tenant_config
from app.config.tenants import PERSONAS, TENANTS
from app.core import hires
from app.db.session import tenant_tx
from app.ports import DirectoryUnavailable
from app.web.auth import Persona
from app.web.routes import current_persona, templates

router = APIRouter(tags=["hires"])
UNAUTH = {401: {"description": "No valid persona cookie"}}
UNKNOWN = {404: {"description": "Unknown, or not visible to this persona (same 404)"}}

STATUS_LABELS = {"queued": "validated · queued"}  # a queued hire has passed validation; the word says so
HIRE_COLUMNS = (
    "h.id::text, h.candidate_id::text, c.full_name, h.national_id, h.branch_code, h.start_date, h.status, h.reason"
)


def flagged(persona: Persona) -> bool:
    """Only a tenant whose hand-off adapters exist (config: hire_handoff) has hires pages."""
    return bool(TENANTS[persona.tenant_id]["hire_handoff"])


def say(code: str, persona: Persona) -> str:
    """A fixed message for a reason or conflict code, with the tenant's own words filled in."""
    return hires.describe(code, **tenant_config.message_names(persona.tenant_id))


def mask(national_id: str | None) -> str:
    """•••••••••925: the list never shows a whole national ID."""
    if not national_id:
        return "–"
    return "•" * max(len(national_id) - 3, 0) + national_id[-3:]


def row_of(r: tuple, persona: Persona) -> dict:
    """One hires row (see HIRE_COLUMNS) as what the template needs."""
    hire_id, candidate_id, name, national_id, branch_code, start_date, status, reason = r
    return {
        "id": hire_id,
        "candidate_id": candidate_id,
        "name": name,
        "national_id": "",  # FIX-16: the input starts empty (an empty field keeps the ID on file); the page shows masked_id
        "masked_id": mask(national_id),
        "branch_code": branch_code or "",
        "start_date": start_date.isoformat(),
        "status": status,
        "status_label": STATUS_LABELS.get(status, status),
        "reason_text": say(reason, persona) if reason in hires.MESSAGES else None,
        "polling": status in hires.WAITING,
        "can_confirm": status in hires.CONFIRMABLE,
        "can_retry": status in hires.RETRYABLE,
        "can_cancel": status in hires.CANCELLABLE,
        "handed_off_text": say("hire_handed_off", persona) if status in hires.WAITING else None,
    }


def load_hires(conn, persona: Persona, hire_id: str | None = None) -> list[dict]:
    """The tenant's hires, newest first (RLS: this tenant's, and only those whose candidate the viewer may see)."""
    where, params = ("where h.id = %s", (hire_id,)) if hire_id else ("", ())
    rows = conn.execute(
        f"select {HIRE_COLUMNS} from hires h join candidates c on c.id = h.candidate_id {where} order by h.created_at desc",
        params,
    ).fetchall()
    return [row_of(r, persona) for r in rows]


def load_branches(conn) -> list[str]:
    return [r[0] for r in conn.execute("select code from branches order by code")]


def not_found() -> HTMLResponse:
    """A fragment, because most of these routes answer a row swap; the page routes use hire_missing.html."""
    return HTMLResponse('<p class="muted">Not found.</p>', status_code=404)


def row_response(request: Request, persona: Persona, hire_id: str, status_code: int = 200, error_code: str | None = None,
                 typed: dict | None = None) -> HTMLResponse:
    """The hire's row as it is now, in a fresh transaction. error_code is a MESSAGES key shown in the row."""
    with tenant_tx(persona) as conn:
        found = load_hires(conn, persona, hire_id)
        branches = load_branches(conn)
    if not found:
        return not_found()
    return templates.TemplateResponse(
        request,
        "_hire_row.html",
        {"h": found[0], "branches": branches, "error": say(error_code, persona) if error_code else None, "typed": typed,
         "ui": tenant_config.hire_ui(persona.tenant_id)},
        status_code=status_code,
    )


def parse_date(text: str) -> date | None:
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        return None


@router.get(
    "/hires",
    response_class=HTMLResponse,
    summary="Hires page: accepted offers with masked IDs, status and reason; polls while queued or held",
    responses={200: {"description": "Page"}, **UNAUTH, 404: {"description": "Tenant without hire_handoff"}},
)
def hires_page(request: Request, persona: Annotated[Persona, Depends(current_persona)]):
    if not flagged(persona):
        return templates.TemplateResponse(request, "hire_missing.html", {"persona": persona, "personas": PERSONAS}, status_code=404)
    with tenant_tx(persona) as conn:
        rows = load_hires(conn, persona)
        branches = load_branches(conn)
    return templates.TemplateResponse(request, "hires.html", {"persona": persona, "personas": PERSONAS, "hires": rows,
                                                             "branches": branches, "ui": tenant_config.hire_ui(persona.tenant_id)})


@router.get(
    "/hires/{hire_id}/status",
    response_class=HTMLResponse,
    summary="One hire row fragment (htmx polls it while the hire is queued or held)",
    responses={200: {"description": "Row fragment"}, **UNAUTH, **UNKNOWN},
)
def hire_status(request: Request, hire_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    if not flagged(persona):
        return not_found()
    return row_response(request, persona, str(hire_id))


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
        503: {"description": "Fragment: can't check with the HR system right now; the hire stays as it was"},
    },
)
def hire_confirm(
    request: Request,
    hire_id: UUID,
    persona: Annotated[Persona, Depends(current_persona)],
    national_id: Annotated[str, Form()] = "",
    branch_code: Annotated[str, Form()] = "",
    start_date: Annotated[str, Form(description="ISO date, YYYY-MM-DD")] = "",
):
    if not flagged(persona):
        return not_found()
    hid = str(hire_id)
    typed = {"national_id": national_id, "branch_code": branch_code, "start_date": start_date}
    day = parse_date(start_date)
    if day is None:  # nothing is saved; the row comes back with what was typed
        return row_response(request, persona, hid, 422, "start_date_invalid", typed)
    try:
        with tenant_tx(persona) as conn:  # an exception below rolls this back: the hire stays as it was
            if not national_id.strip():  # FIX-16: the form never holds the stored ID, so empty means "keep it"
                stored = conn.execute("select national_id from hires where id = %s", (hid,)).fetchone()
                national_id = (stored and stored[0]) or ""
            fields = hires.HireFields(national_id, branch_code, day)
            result = hires.confirm(
                conn, hid, fields,
                tenant_config.adapter(persona.tenant_id, "hcm_directory"),
                locks_candidate=tenant_config.locks_candidate(persona.tenant_id),
            )
    except hires.HireNotFound:
        return not_found()
    except hires.HireConflict as exc:
        return row_response(request, persona, hid, 409, exc.code)
    except DirectoryUnavailable:
        return row_response(request, persona, hid, 503, "directory_unavailable", typed)
    if result.status == "blocked":  # the candidate is placed: nothing changed but the event, committed above
        return row_response(request, persona, hid, 409, result.reason)
    return row_response(request, persona, hid)  # queued, or rejected (the reason shows, the form is filled in)


@router.post(
    "/hires/{hire_id}/retry",
    response_class=HTMLResponse,
    summary="Retry a failed hire: the same outbox row goes back to pending with attempts reset",
    responses={
        200: {"description": "Row fragment: queued"},
        **UNAUTH,
        **UNKNOWN,
        409: {"description": "The hire is not failed (including a status that changed a moment earlier)"},
    },
)
def hire_retry(request: Request, hire_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    return change_hire(request, persona, str(hire_id), hires.retry)


@router.post(
    "/hires/{hire_id}/cancel",
    response_class=HTMLResponse,
    summary="Cancel a hire that is accepted, rejected or failed (a queued or held one is already with the HR system)",
    responses={
        200: {"description": "Row fragment: cancelled"},
        **UNAUTH,
        **UNKNOWN,
        409: {"description": "The hire is not accepted, rejected or failed (including a status that changed a moment earlier)"},
    },
)
def hire_cancel(request: Request, hire_id: UUID, persona: Annotated[Persona, Depends(current_persona)]):
    return change_hire(request, persona, str(hire_id), hires.cancel)


def change_hire(request: Request, persona: Persona, hire_id: str, action) -> HTMLResponse:
    """Retry or Cancel: one conditional statement in the core; 404 / 409 come back as the row (or a note) on purpose."""
    if not flagged(persona):
        return not_found()
    try:
        with tenant_tx(persona) as conn:
            action(conn, hire_id)
    except hires.HireNotFound:
        return not_found()
    except hires.HireConflict as exc:
        return row_response(request, persona, hire_id, 409, exc.code)
    return row_response(request, persona, hire_id)


# Record accepted offer (on the candidate's page) ------------------------------------------------------------


def offer_context(conn, persona: Persona, candidate_id: str, typed: dict | None = None, error_code: str | None = None) -> dict | None:
    """What _offer_form.html needs, or None for a tenant without hires. With no `typed`, the fields start from the
    candidate's accepted or rejected hire (so a rejected one is fixed in place), else blank with a date two weeks out.
    A candidate whose hire is queued, held or failed gets a note instead of the form.
    The title, button and fields come from the tenant's hire_ui (Silico: start date only). `placed`: the candidate is
    placed (row 03), so no pod gets the form; only an error message, if any, is shown."""
    if not flagged(persona):
        return None
    availability = conn.execute("select availability from candidates where id = %s", (candidate_id,)).fetchone()
    current = conn.execute(
        "select status, national_id, branch_code, start_date from hires where candidate_id = %s and status = any(%s)",
        (candidate_id, list(hires.HIRE_IN_PROGRESS)),
    ).fetchone()
    blocked = None
    start = {"national_id": "", "branch_code": "", "start_date": (date.today() + timedelta(days=14)).isoformat()}
    if current is not None:
        status, national_id, branch_code, start_date = current
        if status in hires.CONFIRMABLE:
            # FIX-16: never the stored ID in the input; the form shows it masked and an empty field keeps it
            start = {"national_id": "", "branch_code": branch_code or "", "start_date": start_date.isoformat(),
                     "on_file": mask(national_id) if national_id else ""}
        else:
            blocked = say("hire_failed" if status == "failed" else "hire_queued_or_held", persona)
    return {
        "candidate_id": candidate_id,
        "branches": load_branches(conn),
        "typed": typed or start,
        "error": say(error_code, persona) if error_code else None,
        "blocked": blocked,
        "ui": tenant_config.hire_ui(persona.tenant_id),
        "placed": availability is not None and availability[0] == "placed",
        # FIX-10: offers need approval here (the tenant's ApprovalPort has offer steps), so the hire comes from an approved
        # offer and the page shows no direct form. shortcut: the POST route still accepts it (KL-F10-01); B-61 refuses it.
        "via_offer": bool(tenant_config.adapter(persona.tenant_id, "approval").offer_steps(True)),
    }


def journey(conn, persona: Persona, candidate_id: str) -> dict | None:
    """Where this candidate's latest hire is, for the status line on the candidate page's Hire/Placement tab.
    Reads only: the newest hire this persona can see (RLS: this tenant's, this pod's), as the hires page shows it.
    None for a tenant without hires, or when there is no hire, or the newest one was cancelled."""
    if not flagged(persona):
        return None
    row = conn.execute(
        f"select {HIRE_COLUMNS} from hires h join candidates c on c.id = h.candidate_id "
        "where h.candidate_id = %s order by h.created_at desc limit 1",
        (candidate_id,),
    ).fetchone()
    if row is None or row[6] == "cancelled":
        return None
    shown = row_of(row, persona)
    del shown["national_id"]  # the whole ID only ever goes into the Confirm form on /hires; this page shows masked_id
    return {**shown, **tenant_config.message_names(persona.tenant_id), "ui": tenant_config.hire_ui(persona.tenant_id)}


def offer_form_response(request: Request, persona: Persona, candidate_id: str, status_code: int, error_code: str,
                        typed: dict) -> HTMLResponse:
    with tenant_tx(persona) as conn:
        offer = offer_context(conn, persona, candidate_id, typed, error_code)
    return templates.TemplateResponse(request, "_offer_form.html", {"offer": offer}, status_code=status_code)


@router.post(
    "/candidates/{candidate_id}/hires",
    status_code=303,
    summary="Record an accepted offer from the profile (form body only; 303 to /hires when valid)",
    responses={
        303: {"description": "Valid: a new hire, or the candidate's existing hire corrected. Location is /hires, no ID"},
        200: {"description": "Rejected: the form fragment is re-shown filled in with the fixed message (the hire is kept as rejected)"},
        **UNAUTH,
        404: {"description": "Candidate invisible to this persona, or tenant without hire_handoff"},
        409: {"description": "The candidate's hire is queued, held or failed, or a second offer lost on the index; or (row 03) "
                              "'In progress in another pod' / 'Placed by another pod'; nothing changes but the event"},
        422: {"description": "Bad start_date: form fragment"},
        503: {"description": "The HR system can't be asked: form fragment, nothing created"},
    },
)
def record_offer(
    request: Request,
    candidate_id: UUID,
    persona: Annotated[Persona, Depends(current_persona)],
    national_id: Annotated[str, Form()] = "",
    branch_code: Annotated[str, Form()] = "",
    start_date: Annotated[str, Form(description="ISO date, YYYY-MM-DD")] = "",
):
    if not flagged(persona):
        return not_found()
    cid = str(candidate_id)
    typed = {"national_id": national_id, "branch_code": branch_code, "start_date": start_date}
    day = parse_date(start_date)
    if day is None:
        return offer_form_response(request, persona, cid, 422, "start_date_invalid", typed)
    try:
        with tenant_tx(persona) as conn:  # an exception below rolls this back: nothing is created
            if not national_id.strip():  # FIX-16: empty keeps the ID on the candidate's confirmable hire, if any
                stored = conn.execute("select national_id from hires where candidate_id = %s and status = any(%s)",
                                      (cid, list(hires.CONFIRMABLE))).fetchone()
                national_id = (stored and stored[0]) or ""
            result = hires.record_offer(
                conn, cid, hires.HireFields(national_id, branch_code, day),
                tenant_config.adapter(persona.tenant_id, "hcm_directory"),
                locks_candidate=tenant_config.locks_candidate(persona.tenant_id),
            )
    except hires.HireNotFound:
        return not_found()
    except hires.HireConflict as exc:
        return offer_form_response(request, persona, cid, 409, exc.code, typed)
    except DirectoryUnavailable:
        return offer_form_response(request, persona, cid, 503, "directory_unavailable", typed)
    if result.status == "blocked":  # placed, or another pod's hire in progress: only the event was kept
        return offer_form_response(request, persona, cid, 409, result.reason, typed)
    if result.status == "rejected":  # kept as a rejected hire; the form comes back filled in, with the reason
        return offer_form_response(request, persona, cid, 200, result.reason, typed)
    if "HX-Request" in request.headers:  # fetch() would follow a 303 and swap the whole /hires page into the form
        return Response(status_code=200, headers={"HX-Redirect": "/hires"})
    return RedirectResponse("/hires", status_code=303)  # no ID in the address
