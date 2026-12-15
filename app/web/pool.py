"""Pool search, profile, notes, Log contact (SPEC-01 API contract).
C-01-002: every route was a 501 stub. C-01-009 built search, 010 the profile and notes, 011 Log contact and the contacted flag."""

import time
from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.config.tenants import (PERSONAS, TENANTS, erasure_roles, locks_candidate, masking_profile, ui_theme,
                                withdrawn_banner_days, withdrawn_row_text)
from app.core import erasure, masking, placements, pool
from app.core.events import emit
from app.db.session import tenant_tx
from app.web.auth import Persona
from app.web import hires as hires_web
from app.web.routes import current_persona, templates

router = APIRouter(tags=["pool"])
UNAUTH = {401: {"description": "No valid persona cookie"}}
STATUS_LABELS = {
    "hired": "Hired",
    "offer_in_progress": "Offer in progress",
    "placed": "Placed",
    "shortlisted": "Shortlisted",
    "submitted": "Submitted",
    "submitted_elsewhere": "Submitted in another pod",
    "in_pool": "In pool",
}


def status_labels(tenant_id: str) -> dict[str, str]:
    """STATUS_LABELS with the tenant's own word for the pool (Carbon Bank "In pool", Silico "In internal bench (rolling off)")."""
    return {**STATUS_LABELS, "in_pool": f"In {ui_theme(tenant_id)['terms']['bench'].lower()}"}


POOL_SENIORITIES = ("junior", "mid", "senior")
POOL_AVAILABILITIES = ("available", "assigned")


def _pool_filters(skill: str = "", seniority: str = "", availability: str = "", q: str = "") -> dict[str, str]:
    s_norm = seniority.strip().lower()
    a_norm = availability.strip().lower()
    return {
        "skill": skill.strip(),
        "seniority": s_norm if s_norm in POOL_SENIORITIES else "",
        "availability": a_norm if a_norm in POOL_AVAILABILITIES else "",
        "q": q.strip(),
    }


def _pool_query(filters: dict[str, str], *, initial: bool = False) -> str:
    # q is a name fragment: personal data never goes into a URL the server builds (address bar, history, chip links).
    params = [(k, v) for k, v in filters.items() if v and k != "q"]
    if initial:
        params.append(("initial", "1"))
    return urlencode(params)


def _pool_url(base: str, filters: dict[str, str], *, initial: bool = False) -> str:
    qs = _pool_query(filters, initial=initial)
    return f"{base}?{qs}" if qs else base


def _pool_chips(filters: dict[str, str]) -> list[dict]:
    """Quick filter chips strictly for server-supported Pool filters (row 21, FR-21-05)."""
    specs = [
        ("all", "All", None, None),
        ("availability:available", "Available", "availability", "available"),
        ("availability:assigned", "Assigned", "availability", "assigned"),
        ("seniority:senior", "Senior", "seniority", "senior"),
        ("seniority:mid", "Mid", "seniority", "mid"),
        ("seniority:junior", "Junior", "seniority", "junior"),
    ]
    chips: list[dict] = []
    for key, label, field, value in specs:
        if field is None:
            active = not any(filters.values())
            next_filters = _pool_filters()
        else:
            active = filters.get(field) == value
            next_filters = {**filters, field: "" if active else value}
        chips.append({
            "key": key,
            "label": label,
            "active": active,
            "page_url": _pool_url("/pool", next_filters),
            "results_url": _pool_url("/pool/results", next_filters),
        })
    return chips


def _results_ctx(persona: Persona, hits: list[pool.PoolHit], *, chips: list[dict] | None = None,
                 oob_chips: bool = False) -> dict:
    locks = locks_candidate(persona.tenant_id)
    return {
        "hits": hits,
        "capped": len(hits) == pool.SEARCH_LIMIT,
        "podless": not persona.pod_id,
        "theme": ui_theme(persona.tenant_id),  # the fragment has no base.html to set it
        "status_labels": status_labels(persona.tenant_id),
        "view_offer_label": "View placement" if locks else "View offer",
        "chips": chips or [],
        "oob_chips": oob_chips,
    }


@router.get(
    "/pool",
    response_class=HTMLResponse,
    summary="Search form: skill, seniority, availability, name contains",
    responses={200: {"description": "Page"}, **UNAUTH},
)
def pool_page(
    request: Request,
    persona: Annotated[Persona, Depends(current_persona)],
    skill: Annotated[str, Query()] = "",
    seniority: Annotated[str, Query()] = "",
    availability: Annotated[str, Query()] = "",
):
    # Row 06: the withdrawn banner is rendered here, on page load. The window comes from tenant config only; this route
    # takes no parameter, so nothing in the request can change it (or the pod: that is the session's app.pod_id).
    # Row 17 + Row 21: #pool-results auto-loads via htmx (GET /pool/results?initial=1&...) so /pool keeps row 06's
    # zero-id HTML while preserving URL filters on reload or shared links.
    filters = _pool_filters(skill, seniority, availability)
    days = withdrawn_banner_days(persona.tenant_id)
    with tenant_tx(persona) as conn:
        recent_count, _rows, _capped = placements.withdrawn_for_my_pod(conn, days)
    return templates.TemplateResponse(
        request, "pool.html",
        {
            "persona": persona,
            "personas": PERSONAS,
            "withdrawn_count": recent_count,
            "withdrawn_days": days,
            "filters": filters,
            "chips": _pool_chips(filters),
            "initial_results_url": _pool_url("/pool/results", filters, initial=True),
        },
    )


@router.get(
    "/pool/withdrawn",
    response_class=HTMLResponse,
    summary="Your pod's withdrawn submittals, newest first, at most 200 (row 06; the banner on /pool links here)",
    responses={200: {"description": "Page"}, **UNAUTH},
)
def withdrawn_page(request: Request, persona: Annotated[Persona, Depends(current_persona)]):
    # No query parameter: the pod is the session's, the window is not used (the list keeps everything).
    with tenant_tx(persona) as conn:
        _recent_count, rows, capped = placements.withdrawn_for_my_pod(conn, withdrawn_banner_days(persona.tenant_id))
    return templates.TemplateResponse(
        request, "pool_withdrawn.html",
        {"persona": persona, "personas": PERSONAS, "rows": rows, "capped": capped,
         "limit": placements.WITHDRAWN_LIST_LIMIT, "why": withdrawn_row_text(persona.tenant_id)},
    )


@router.get(
    "/pool/results",
    response_class=HTMLResponse,
    summary="Results fragment: the whole tenant under RLS, with the contacted flag ('by a recruiter in your pod' / 'in another pod')",
    responses={200: {"description": "Results fragment"}, **UNAUTH},
)
def pool_results(
    request: Request,
    persona: Annotated[Persona, Depends(current_persona)],
    skill: Annotated[str, Query()] = "",
    seniority: Annotated[str, Query()] = "",
    availability: Annotated[str, Query()] = "",
    q: Annotated[str, Query(description="Name contains")] = "",
    initial: Annotated[str, Query()] = "",
):
    started = time.perf_counter()
    locks = locks_candidate(persona.tenant_id)
    with tenant_tx(persona) as conn:
        hits = pool.search(conn, persona.pod_id, skill, seniority, availability, q, placement_locks_candidate=locks)
        latency_ms = round((time.perf_counter() - started) * 1000)
        # pods_covered: how many pods the search spans (the tenant's pod list). Read here, in the web layer,
        # so the core never looks at which client this is. Initial auto-load (initial=1) writes no synthetic search event.
        if initial != "1":
            emit(conn, "pool_search", "search_form",
                 {"latency_ms": latency_ms, "pods_covered": len(TENANTS[persona.tenant_id]["pods"]), "results": len(hits)})
    filters = _pool_filters(skill, seniority, availability, q)
    is_hx_filter = "HX-Request" in request.headers and initial != "1"
    response = templates.TemplateResponse(
        request,
        "_pool_results.html",
        _results_ctx(persona, hits, chips=_pool_chips(filters) if is_hx_filter else None, oob_chips=is_hx_filter),
    )
    if is_hx_filter:
        response.headers["HX-Push-Url"] = _pool_url("/pool", filters)
    return response


def as_uuid(text: str) -> str | None:
    """A candidate id from the URL, or None when it isn't a UUID (the caller answers 404, as for an id that is missing)."""
    try:
        return str(UUID(text))
    except ValueError:
        return None


def missing_page(request: Request, persona: Persona) -> HTMLResponse:
    """The one 404 for a candidate: unknown, another tenant's, exec_band_L9 for a recruiter, or not even an id."""
    return templates.TemplateResponse(
        request, "candidate_missing.html", {"persona": persona, "personas": PERSONAS}, status_code=404
    )


PROFILE_TABS = ("notes", "cv", "sources", "hire")  # "hire" only for a tenant with hires (its label: hire_ui "tab")


@router.get(
    "/candidates/{candidate_id}",
    response_class=HTMLResponse,
    summary="Profile: shared fields, consent, sources, submittals, this pod's notes only",
    responses={
        200: {"description": "Profile page"},
        **UNAUTH,
        404: {"description": "Unknown, another tenant's, or exec_band_L9 for a recruiter (all the same 404)"},
    },
)
def profile_page(request: Request, candidate_id: str, persona: Annotated[Persona, Depends(current_persona)],
                 tab: str = "notes"):
    cid = as_uuid(candidate_id)
    if cid is None:
        return missing_page(request, persona)
    locks = locks_candidate(persona.tenant_id)
    with tenant_tx(persona) as conn:
        found = pool.get_profile(conn, cid, persona.pod_id, placement_locks_candidate=locks)
        # None for a tenant without hires, and for a pod-less persona (row 14): hires are pod-private, it records none
        offer = hires_web.offer_context(conn, persona, cid) if found is not None and persona.pod_id else None
        journey = hires_web.journey(conn, persona, cid) if found is not None and persona.pod_id else None
    if found is None:
        return missing_page(request, persona)
    # Tabs are plain links (?tab=cv). Every panel is in the page; the others are hidden. An unknown tab shows the notes.
    tabs = PROFILE_TABS if offer is not None else PROFILE_TABS[:-1]
    if tab not in tabs:
        tab = "notes"
    return templates.TemplateResponse(
        request, "candidate.html",
        {"persona": persona, "personas": PERSONAS, "p": found, "offer": offer, "journey": journey, "tab": tab,
         "multi_pod": len(TENANTS[persona.tenant_id]["pods"]) > 1, "status_labels": status_labels(persona.tenant_id),
         "collision_age": placements.age_phrase(found.collision_age_days) if found.collision_age_days is not None else None,
         # row 14: the button only for an erasing role, and never on a client system's own record (always refused)
         "can_erase": persona.role in erasure_roles(persona.tenant_id)
                      and all(s["board"] in erasure.ERASABLE_SOURCES for s in found.sources)},
    )


@router.get(
    "/candidates/{candidate_id}/blind",
    response_class=HTMLResponse,
    summary="Blind CV: what a guest will see (row 08, the guest view stub); masked text or the withheld message",
    responses={
        200: {"description": "Masked CV, or the withheld message (data-mask tells which)"},
        **UNAUTH,
        404: {"description": "Exactly when the CV tab gives 404"},
    },
)
def blind_cv(request: Request, candidate_id: str, persona: Annotated[Persona, Depends(current_persona)]):
    cid = as_uuid(candidate_id)
    if cid is None:
        return missing_page(request, persona)
    with tenant_tx(persona) as conn:
        # The CV tab's read check first (option (a)), so both routes answer 404 for exactly the same candidates.
        if pool.get_profile(conn, cid, persona.pod_id) is None:
            return missing_page(request, persona)
        try:
            # The profile comes from the session's tenant, never from the request (Hoang, Dec 7).
            result = masking.mask(conn, str(cid), purpose="preview", profile=masking_profile(persona.tenant_id))
        except masking.CandidateNotVisible:
            return missing_page(request, persona)
    return templates.TemplateResponse(
        request, "blind_cv.html",
        {"persona": persona, "personas": PERSONAS, "candidate_id": cid, "result": result,
         "masked": isinstance(result, masking.Masked)},
    )


@router.post(
    "/candidates/{candidate_id}/notes",
    status_code=303,
    summary="Add a note visible only to your pod",
    responses={
        303: {"description": "Redirect to the profile"},
        **UNAUTH,
        404: {"description": "Candidate not visible to you"},
        422: {"description": "Body empty or over 2000 characters"},
    },
)
def add_note(
    request: Request,
    candidate_id: str,
    persona: Annotated[Persona, Depends(current_persona)],
    body: Annotated[str, Form(min_length=1, max_length=2000)],
):
    cid = as_uuid(candidate_id)
    if cid is None:
        return missing_page(request, persona)
    text = body.strip()
    if not text:
        raise HTTPException(status_code=422, detail="the note is empty")
    with tenant_tx(persona) as conn:
        if not pool.add_note(conn, cid, text):
            return missing_page(request, persona)
        emit(conn, "pod_note_added", "note_form", {"candidate_id": cid})
    return RedirectResponse(f"/candidates/{cid}", status_code=303)


@router.post(
    "/candidates/{candidate_id}/contact",
    status_code=303,
    summary="Log contact: sets contacted_at on your pod's submittal, creating an active one if needed",
    responses={
        303: {"description": "Redirect to the profile"},
        **UNAUTH,
        404: {"description": "Candidate not visible to you"},
        409: {
            "description": (
                "The candidate is placed (row 03): 'Placed by another pod: can't be submitted'; or cross-pod soft lock "
                "(row 18): needs_acknowledgement HTML fragment (<section data-needs-acknowledgement data-code=\"needs_acknowledgement\">)"
            )
        },
    },
)
def log_contact(
    request: Request,
    candidate_id: str,
    persona: Annotated[Persona, Depends(current_persona)],
    acknowledge: Annotated[str, Form()] = "",
    ack_reason: Annotated[str, Form()] = "",
):
    cid = as_uuid(candidate_id)
    if cid is None:
        return missing_page(request, persona)
    try:
        with tenant_tx(persona) as conn:
            outcome = pool.log_contact(conn, cid, acknowledge=acknowledge, reason=ack_reason)
            if outcome == pool.CONTACT_MISSING:
                return missing_page(request, persona)
            if outcome == pool.CONTACT_BLOCKED:  # the refusal's event commits with this transaction; nothing else changed
                mine = pool.get_profile(conn, cid, persona.pod_id).placed_by_my_pod
            else:
                emit(conn, "contact_logged", "log_contact_button", {"candidate_id": cid, "pod_id": persona.pod_id})
    except placements.NeedsAcknowledgement as exc:
        return templates.TemplateResponse(
            request,
            "_collision_warning.html",
            {
                "candidate_id": cid,
                "collision_age": placements.age_phrase(exc.age_days),
                "collision_mode": "ask",
                "is_409": True,
                "problem": exc.problem,
                "standalone_contact_form": True,
            },
            status_code=409,
        )
    if outcome == pool.CONTACT_BLOCKED:
        text = "Placed by your pod" if mine else "Placed by another pod: can't be submitted"
        return HTMLResponse(f'<p class="error" id="contact-blocked">{text}</p>', status_code=409)
    if "HX-Request" in request.headers:
        return Response(status_code=200, headers={"HX-Redirect": f"/candidates/{cid}"})
    return RedirectResponse(f"/candidates/{cid}", status_code=303)
