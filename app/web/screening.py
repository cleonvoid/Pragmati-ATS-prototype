"""Screening routes (row 15, SPEC-15 API contract), minimal (C-15-006; C-15-007 adds the layout, filter and sort,
polling). Persona routes in tenant_tx: RLS keeps every read to the persona's tenant and pod, so another pod's
requisition or run is the same 404 as one that doesn't exist. Only a recruiter or HR exec of the pod may use them.

Refusals show a fixed text for their code (data-error / data-refused), never what was typed. The run page shows masked
text only: quotes are validated substrings of mask(purpose="model")'s output.
"""

import html
import uuid
from decimal import ROUND_CEILING, Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.adapters import scoring
from app.core import screening
from app.db.session import tenant_tx
from app.web.auth import Persona
from app.web.requisitions import _not_found, _render
from app.web.routes import current_persona, templates

router = APIRouter(tags=["screening"])
Viewer = Annotated[Persona, Depends(current_persona)]
SCREENERS = ("recruiter", "hr_exec")  # SPEC-15 FR-15-01, 02 (A13)

CRITERIA_REFUSED = {
    "too_many": "At most 8 criteria.",
    "bad_length": "Each criterion must be 3 to 120 characters.",
    "line_break": "One line per criterion.",
    "looks_personal": screening.CRITERIA_PII_MESSAGE,
}
START_REFUSED = {
    "no_criteria": "Add screening criteria to this requisition first.",
    "requisition_not_open": "Only an open requisition can be screened.",
    "no_candidates": "No candidates match these filters.",
    "too_many_candidates": "Narrow the filters to 150 or fewer.",
    "not_confirmed": "Confirm the run first.",
}
HALT_TEXT = {
    "provider_auth": "Screening stopped: the AI provider refused the API key (provider_auth).",
    "provider_credit": "Screening stopped: the AI provider account is out of credit (provider_credit).",
}
DETERMINISTIC = {"malformed_output"}  # the same input gives the same failure: no "try again" (SPEC-15 FR-15-19)


def status_text(r: dict) -> str:
    """The SPEC's fixed words for a result's state (FR-15-19)."""
    status, code = r["status"], r["reason_code"]
    if status == "scored":
        return f"Band {r['band']} · score {r['score']}"
    if status == "insufficient_evidence":
        return "Insufficient evidence"
    if status == "cap_reached":
        return "Spend cap reached: not screened"
    if status == "failed":
        return f"Screening failed: {code}" + ("" if code in DETERMINISTIC else ", try again")
    if status == "not_screened":
        if code == "confidential":
            return "Not screened: confidential candidate"
        if code in HALT_TEXT:
            return f"Not screened: {code}"
        return f"Not screened: personal data left in the CV after masking ({code})"
    return "Scoring…" if status == "running" else "Waiting"


def _ids(*values: str) -> list[str] | None:
    try:
        return [str(uuid.UUID(v)) for v in values]
    except ValueError:
        return None


def _fragment(attr: str, code: str, text: str) -> HTMLResponse:
    return HTMLResponse(f'<p {attr}="{code}" role="alert">{html.escape(text, quote=False)}</p>', status_code=422)


@router.post("/requisitions/{requisition_id}/criteria",
             summary="Save the screening criteria (0–8 lines): 303 back; 422 fragment, value not echoed; 404 another pod's")
def save_criteria(request: Request, requisition_id: str, persona: Viewer,
                  lines: Annotated[list[str] | None, Form()] = None):
    ids = _ids(requisition_id)
    if ids is None or persona.role not in SCREENERS:
        return _not_found(request, persona)
    kept = [line.strip() for line in lines or [] if line.strip()]
    code = screening.criteria_refusal(kept)
    if code:
        return _fragment("data-error", code, CRITERIA_REFUSED[code])
    with tenant_tx(persona) as conn:
        found = conn.execute("update requisitions set criteria = %s where id = %s returning id", (kept, ids[0])).fetchone()
    if found is None:
        return _not_found(request, persona)
    return RedirectResponse(f"/requisitions/{ids[0]}", status_code=303)


def _plan(persona: Persona, requisition_id: str, form: dict, start: bool):
    """(plan or None, refusal code or None, run id or None, remaining budget or None), in one requester transaction."""
    scorer = scoring.select()
    with tenant_tx(persona) as conn:
        try:  # caught inside the transaction, so the refusal's event is committed
            plan = screening.plan_run(conn, requisition_id, scorer, **form)
        except screening.Refused as exc:
            return None, exc.code, None, None, scorer
        if plan is None:
            return None, None, None, None, scorer
        if start:
            return plan, None, screening.start_run(conn, plan, scorer), None, scorer
        return plan, None, None, screening.remaining_usd(conn) if plan.live else None, scorer


FilterForm = Annotated[str, Form()]


@router.post("/requisitions/{requisition_id}/screenings/preview",
             summary="The confirm step: N candidates, the scorer, the estimate (live); creates nothing; 422 refusal")
def preview(request: Request, requisition_id: str, persona: Viewer, skill: FilterForm = "", seniority: FilterForm = "",
            availability: FilterForm = ""):
    ids = _ids(requisition_id)
    if ids is None or persona.role not in SCREENERS:
        return _not_found(request, persona)
    form = {"skill": skill, "seniority": seniority, "availability": availability}
    plan, refused, _, remaining, scorer = _plan(persona, ids[0], form, start=False)
    if refused:
        return _fragment("data-refused", refused, START_REFUSED[refused])
    if plan is None:
        return _not_found(request, persona)
    return templates.TemplateResponse(request, "_screening_confirm.html", {
        "plan": plan, "model": scorer.model_code, "remaining": remaining, "form": form,
        "est_cents": plan.est_max_usd.quantize(Decimal("0.01"), rounding=ROUND_CEILING),  # a maximum: rounded up
        "over_budget": remaining is not None and plan.est_max_usd > remaining})


@router.post("/requisitions/{requisition_id}/screenings",
             summary="Start a run (confirm=1): 303 to the run page; 422 refusal, nothing created; 404 another pod's")
def start(request: Request, requisition_id: str, persona: Viewer, skill: FilterForm = "", seniority: FilterForm = "",
          availability: FilterForm = "", confirm: FilterForm = ""):
    ids = _ids(requisition_id)
    if ids is None or persona.role not in SCREENERS:
        return _not_found(request, persona)
    if confirm != "1":
        return _fragment("data-refused", "not_confirmed", START_REFUSED["not_confirmed"])
    form = {"skill": skill, "seniority": seniority, "availability": availability}
    plan, refused, run_id, _, _ = _plan(persona, ids[0], form, start=True)
    if refused:
        return _fragment("data-refused", refused, START_REFUSED[refused])
    if plan is None:
        return _not_found(request, persona)
    return RedirectResponse(f"/requisitions/{ids[0]}/screenings/{run_id}", status_code=303)


@router.get("/requisitions/{requisition_id}/screenings/{run_id}",
            summary="A run's results (masked quotes only); 404 for another pod's or tenant's run")
def run_page(request: Request, requisition_id: str, run_id: str, persona: Viewer):
    ids = _ids(requisition_id, run_id)
    if ids is None or persona.role not in SCREENERS:
        return _not_found(request, persona)
    with tenant_tx(persona) as conn:
        run = screening.load_run(conn, *ids)
    if run is None:
        return _not_found(request, persona)
    for r in run["results"]:
        r["text"] = status_text(r)
    return _render(request, persona, "screening_run.html", requisition_id=ids[0], run=run,
                   halt_text=HALT_TEXT.get(run["halted_reason"]))
