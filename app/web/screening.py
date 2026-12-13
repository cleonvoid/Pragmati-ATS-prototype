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
from urllib.parse import urlencode

from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.adapters import scoring
from app.config import tenants as tenant_config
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
    "nothing_to_retry": "Nothing to retry: no CV in this run failed or was paused.",
    "provider_stopped": ("Screening was stopped because the AI service rejected our key or ran out of credit. "
                         "Retry won't help; check the AI settings."),
}
HALT_TEXT = {
    "provider_auth": "Screening stopped: the AI service rejected the API key.",
    "provider_credit": "Screening stopped: the AI service account is out of credit.",
    "ai_paused": "Screening stopped: AI screening was paused.",
}
PAUSED_REFUSAL = "AI screening is paused for your company. Ask {who} to resume it."
DISAGREE_REASONS = (
    ("missed_experience", "Missed relevant experience"),
    ("wrong_quote", "Quoted evidence doesn't support the score"),
    ("overrated", "Score is too high"),
    ("underrated", "Score is too low"),
    ("other", "Other reason"),
)
DISAGREE_LABELS = dict(DISAGREE_REASONS)
BAND_LABELS = {
    "A": "Strong Criteria Match",
    "B": "Partial Match — Verify Gaps",
    "C": "Low Alignment — Hold",
    "D": "Manual Review Required",
    "insufficient_evidence": "Manual Review Required",
}


def failed_text(code: str | None) -> str:
    """Plain-English failure copy (SPEC-17 FR-17-10): never exposes raw snake_case codes in visible text."""
    c = code or ""
    if c == "timeout":
        return "The AI didn't answer in time. Use Retry failed CVs."
    if c == "malformed_output":
        return "The AI gave an unreadable answer. Use Retry failed CVs."
    if c == "http_429":
        return "The AI service is busy right now. Use Retry failed CVs."
    if c in ("connect_error", "connection_lost") or c.startswith("http_5"):
        return "The AI service couldn't be reached. Use Retry failed CVs."
    if c == "provider_refused" or c.startswith("http_4"):
        return "The AI service refused this request. Use Retry failed CVs."
    return "The AI couldn't score this CV. Use Retry failed CVs."


def status_text(r: dict) -> str:
    """The SPEC's fixed words for a result's state (FR-15-19, FR-16-05, FR-17-10)."""
    status, code = r["status"], r["reason_code"]
    if status == "scored":
        return f"Band {r['band']} · score {r['score']}"
    if status == "insufficient_evidence":
        return "Insufficient evidence: check this CV by hand"  # SPEC-16 FR-16-05 (Q3)
    if status == "cap_reached":
        return "Spend cap reached: not screened"
    if status == "failed":
        return failed_text(code)
    if status == "not_screened":
        if code == "confidential":
            return "Not screened: confidential candidate"
        if code == "ai_paused":
            return "Not screened: AI paused"
        if code in HALT_TEXT:
            return HALT_TEXT[code]
        return f"Not screened: personal data left in the CV after masking ({code})"
    return "Scoring…" if status == "running" else "Waiting"


def held_label(r: dict) -> str | None:
    """The short words in the run table's band column for a CV held back for a leftover contact (row 20; any not_screened
    code that status_text doesn't word separately); None for every other result (confidential and paused keep their card text)."""
    if r["status"] != "not_screened" or r["reason_code"] in ("confidential", "ai_paused") or r["reason_code"] in HALT_TEXT:
        return None
    return "Held for review: possible hidden contact"


def _ids(*values: str) -> list[str] | None:
    try:
        return [str(uuid.UUID(v)) for v in values]
    except ValueError:
        return None


def _go(request: Request, url: str):
    """Send the browser on: a 303, or HX-Redirect for an htmx form (fetch() would follow a 303 and swap the page into it)."""
    if "HX-Request" in request.headers:
        return Response(status_code=200, headers={"HX-Redirect": url})
    return RedirectResponse(url, status_code=303)


def _start_refused(persona: Persona, code: str, status_code: int = 422) -> HTMLResponse:
    if code == "ai_paused":
        text = PAUSED_REFUSAL.format(who=tenant_config.ai_switch_label(persona.tenant_id))
    else:
        text = START_REFUSED[code]
    return _fragment("data-refused", code, text, status_code)


def _fragment(attr: str, code: str, text: str, status_code: int = 422) -> HTMLResponse:
    return HTMLResponse(f'<p {attr}="{code}" role="alert">{html.escape(text, quote=False)}</p>', status_code=status_code)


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
    return _go(request, f"/requisitions/{ids[0]}")


def _plan(persona: Persona, requisition_id: str, form: dict, start: bool):
    """(plan or None, refusal code or None, run id or None, remaining budget or None), in one requester transaction."""
    scorer = scoring.select()
    with tenant_tx(persona) as conn:
        try:  # caught inside the transaction, so the refusal's event is committed
            plan = screening.plan_run(conn, requisition_id, scorer, **form)
            if plan is not None and start:
                return plan, None, screening.start_run(conn, plan, scorer), None, scorer
        except screening.Refused as exc:
            return None, exc.code, None, None, scorer
        if plan is None:
            return None, None, None, None, scorer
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
        return _start_refused(persona, refused)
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
        return _start_refused(persona, refused)
    if plan is None:
        return _not_found(request, persona)
    return _go(request, f"/requisitions/{ids[0]}/screenings/{run_id}")


def _int(value: str | None, low: int, high: int) -> int | None:
    """A whole number in low..high, else None: a bad filter value is ignored, never a 500."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if low <= n <= high else None


def _criterion_score(result: dict, n: int) -> int | None:
    """Criterion n's score as the band counts it (no valid quote = 0, FR-15-10); None if the result has no per-criterion data."""
    shown = result["per_criterion"]
    if not shown or n > len(shown):
        return None
    return shown[n - 1]["score"] if shown[n - 1]["quotes"] else 0


BAND_FILTERS = ("A", "B", "C", "D", "held")


def _norm_band(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip()
    if v.upper() in ("A", "B", "C", "D"):
        return v.upper()
    if v.lower() == "held":
        return "held"
    return None


def _matches_band(r: dict, band: str) -> bool:
    if band in ("A", "B", "C"):
        return r["status"] == "scored" and r["band"] == band
    if band == "D":
        return (r["status"] == "scored" and r["band"] == "D") or r["status"] == "insufficient_evidence"
    if band == "held":
        return r["status"] == "not_screened"
    return True


def _decorate_result(r: dict, criteria: list[str]) -> dict:
    r["text"] = status_text(r)
    r["held_label"] = held_label(r)
    if r["status"] == "scored" and r["band"]:
        r["band_key"] = r["band"]
        r["band_label"] = BAND_LABELS.get(r["band"], "")
    elif r["status"] == "insufficient_evidence":
        r["band_key"] = "D"
        r["band_label"] = BAND_LABELS["insufficient_evidence"]
    else:
        r["band_key"] = None
        r["band_label"] = None
    if r["per_criterion"]:
        r["missing_criteria"] = [
            criteria[idx]
            for idx, c in enumerate(r["per_criterion"])
            if not c.get("quotes") and idx < len(criteria)
        ]
    else:
        r["missing_criteria"] = []
    return r


def _run_url(base_url: str, *, band: str | None = None, criterion: int | None = None,
             min_score: int | None = None, sort: str | None = None) -> str:
    params = {}
    if band:
        params["band"] = band
    if criterion is not None:
        params["criterion"] = criterion
        if min_score is not None:
            params["min"] = min_score
        if sort:
            params["sort"] = sort
    qs = urlencode(params)
    return f"{base_url}?{qs}" if qs else base_url


def _screening_chips(base_url: str, criteria: list[str], all_results: list[dict], shown: dict) -> tuple[list[dict], list[dict]]:
    band_specs = [
        ("A", f"Band A · {BAND_LABELS['A']}"),
        ("B", f"Band B · {BAND_LABELS['B']}"),
        ("C", f"Band C · {BAND_LABELS['C']}"),
        ("D", f"Band D · {BAND_LABELS['D']}"),
        ("held", "Held"),
    ]
    cur_band = shown["band"]
    cur_crit = shown["criterion"]
    cur_min = shown["min"]
    cur_sort = shown["sort"]
    band_chips = [{
        "key": "band:all",
        "label": "All",
        "count": len(all_results),
        "active": cur_band is None and cur_crit is None,
        "url": base_url,
    }]
    for code, label in band_specs:
        active = cur_band == code
        next_band = None if active else code
        band_chips.append({
            "key": f"band:{code}",
            "label": label,
            "count": sum(1 for r in all_results if _matches_band(r, code)),
            "active": active,
            "url": _run_url(base_url, band=next_band, criterion=cur_crit, min_score=cur_min, sort=cur_sort),
        })
    criterion_chips = []
    for idx, text in enumerate(criteria, 1):
        active = cur_crit == idx
        criterion_chips.append({
            "key": f"criterion:{idx}",
            "label": f"{idx}. {text}",
            "active": active,
            "url": _run_url(
                base_url,
                band=cur_band,
                criterion=None if active else idx,
                min_score=None if active else cur_min,
                sort=None if active else "criterion",
            ),
        })
    if cur_crit is not None:
        min_active = cur_min == 50
        criterion_chips.append({
            "key": "min:50",
            "label": "Score ≥ 50",
            "active": min_active,
            "url": _run_url(
                base_url,
                band=cur_band,
                criterion=cur_crit,
                min_score=None if min_active else 50,
                sort=cur_sort or "criterion",
            ),
        })
    return band_chips, criterion_chips


@router.get("/requisitions/{requisition_id}/screenings/{run_id}",
            summary="A run's results (masked quotes only), ?band=A|B|C|D|held&criterion=N&min=M filters, sort=criterion sorts; 404 for another pod's run")
def run_page(request: Request, requisition_id: str, run_id: str, persona: Viewer, criterion: str | None = None,
             min: str | None = None, sort: str | None = None, band: str | None = None):
    ids = _ids(requisition_id, run_id)
    if ids is None or persona.role not in SCREENERS:
        return _not_found(request, persona)
    with tenant_tx(persona) as conn:
        run = screening.load_run(conn, *ids)
        retrying = run is not None and screening.retry_pending(conn, ids[1])
    if run is None:
        return _not_found(request, persona)
    all_results = [_decorate_result(r, run["criteria"]) for r in run["results"]]
    show_cost = tenant_config.ui_theme(persona.tenant_id)["show_recruiter_cost"]
    can_retry = (run["finished_at"] is not None and not retrying and run["halted_reason"] not in screening.HALT_CODES
                 # before the filter: any failed or paused row of the run
                 and any(r["status"] in ("failed", "cap_reached") or (r["status"], r["reason_code"]) == ("not_screened", "ai_paused")
                         for r in all_results))
    total = len(all_results)
    done = sum(r["status"] not in ("pending", "running") for r in all_results)
    chosen_band = _norm_band(band)
    n, low = _int(criterion, 1, len(run["criteria"])), _int(min, 0, 100)
    by_score = n is not None and sort == "criterion"
    filtered = list(all_results)
    if chosen_band is not None:  # stored rows only: no model call
        filtered = [r for r in filtered if _matches_band(r, chosen_band)]
    if n is not None and low is not None:
        filtered = [r for r in filtered if (_criterion_score(r, n) is not None and _criterion_score(r, n) >= low)]
    if by_score:  # stable: ties and results without per-criterion data keep the band order
        filtered.sort(key=lambda r: (_criterion_score(r, n) is None, -(_criterion_score(r, n) or 0)))
    run["results"] = filtered
    shown = {"band": chosen_band, "criterion": n, "min": low if n is not None else None,
             "sort": "criterion" if by_score else None}
    base_url = f"/requisitions/{ids[0]}/screenings/{ids[1]}"
    query = urlencode({k: v for k, v in shown.items() if v is not None})
    band_chips, criterion_chips = _screening_chips(base_url, run["criteria"], all_results, shown)
    context = {"requisition_id": ids[0], "run": run, "halt_text": HALT_TEXT.get(run["halted_reason"]), "total": total,
               "done": done, "shown": shown, "can_retry": can_retry, "retrying": retrying,
               "disagree_reasons": DISAGREE_REASONS, "disagree_labels": DISAGREE_LABELS,
               "show_cost": show_cost, "band_chips": band_chips, "criterion_chips": criterion_chips,
               "needs_criterion": n is None and (low is not None or sort == "criterion"),  # else ignored without a word
               "poll_url": base_url + (f"?{query}" if query else "")}
    if "HX-Request" in request.headers:  # a poll or chip filter: only the part that changes
        return templates.TemplateResponse(request, "_screening_results.html", context)
    return _render(request, persona, "screening_run.html", **context)


@router.get(
    "/requisitions/{requisition_id}/screenings/{run_id}/results/{candidate_id}",
    summary="One candidate's AI-EvidenceCard side-panel fragment (masked quotes only): 200 fragment; 404 other pod/tenant/L9/erased",
    responses={
        200: {"description": "Evidence panel HTML fragment"},
        401: {"description": "Not signed in"},
        404: {"description": "Run or candidate result not visible"},
    },
)
def result_panel(request: Request, requisition_id: str, run_id: str, candidate_id: str, persona: Viewer):
    ids = _ids(requisition_id, run_id, candidate_id)
    if ids is None or persona.role not in SCREENERS:
        return _not_found(request, persona)
    with tenant_tx(persona) as conn:
        run = screening.load_run(conn, ids[0], ids[1])
    if run is None:
        return _not_found(request, persona)
    match = next((row for row in run["results"] if row["candidate_id"] == ids[2]), None)
    if match is None:
        return _not_found(request, persona)
    _decorate_result(match, run["criteria"])
    show_cost = tenant_config.ui_theme(persona.tenant_id)["show_recruiter_cost"]
    return templates.TemplateResponse(request, "_evidence_panel.html", {
        "requisition_id": ids[0],
        "run": run,
        "r": match,
        "fallback_name": "Candidate",
        "disagree_reasons": DISAGREE_REASONS,
        "disagree_labels": DISAGREE_LABELS,
        "show_cost": show_cost,
    })


@router.post("/requisitions/{requisition_id}/screenings/{run_id}/retry",
             summary="Retry failed CVs: 303 to the run page; 409 refusal (ai_paused, nothing_to_retry); 404 another pod's run")
def retry(request: Request, requisition_id: str, run_id: str, persona: Viewer):
    ids = _ids(requisition_id, run_id)
    if ids is None or persona.role not in SCREENERS:
        return _not_found(request, persona)
    with tenant_tx(persona) as conn:
        try:  # caught inside the transaction, so the refusal's event is committed
            found, refused = screening.request_retry(conn, *ids), None
        except screening.Refused as exc:
            found, refused = ids[1], exc.code
    if refused:
        return _start_refused(persona, refused, 409)
    if found is None:
        return _not_found(request, persona)
    return _go(request, f"/requisitions/{ids[0]}/screenings/{ids[1]}")


@router.post(
    "/requisitions/{requisition_id}/screenings/{run_id}/results/{candidate_id}/disagree",
    summary="Disagree with a screening score using a fixed reason code: 303 back; 422 bad reason; 409 not disagreeable; 404 other pod/L9",
)
def disagree(request: Request, requisition_id: str, run_id: str, candidate_id: str, persona: Viewer,
             reason: Annotated[str, Form()] = ""):
    ids = _ids(requisition_id, run_id, candidate_id)
    if ids is None or persona.role not in SCREENERS:
        return _not_found(request, persona)
    try:
        with tenant_tx(persona) as conn:
            screening.disagree(conn, ids[0], ids[1], ids[2], reason=reason, actor_role=persona.role)
    except ValueError:
        return _fragment("data-error", "bad_reason", "Choose a reason from the list.", 422)
    except screening.NotFound:
        return _not_found(request, persona)
    except screening.Refused as exc:
        return _fragment("data-refused", exc.code,
                         "You can only disagree with a scored or insufficient-evidence result.", 409)
    return _go(request, f"/requisitions/{ids[0]}/screenings/{ids[1]}")
