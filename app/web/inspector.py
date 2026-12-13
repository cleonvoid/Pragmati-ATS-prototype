"""FDE Inspector (SPEC-16 FR-16-11, 12): the drawer's data and GET/POST /inspector/faults.

Only with DEMO_INSPECTOR=1: every route here is 404 without it (the router's dependency runs before the persona check), and
drawer() returns None so base.html renders today's console. Approvers get the console only, and current_persona already
answers 403 to them on any path but /requisitions*. The fault plan lives in the sims; the app calls it over the compose
network (SIMS_URL), so the browser never sees a sims URL.
"""

import html
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from app import settings
from app.config.tenants import approver_db_role, can_see_spend_pill, panelist_db_role
from app.core.events import FAULT_KINDS, emit
from app.db.session import tenant_tx
from app.web.auth import Persona
from app.web.routes import current_persona, spend_summary, templates
from app.web.requisitions import switch_view

UNREACHABLE = "Simulator unreachable: fault not set"


def inspector_on() -> None:
    """Route dependency: 404 unless DEMO_INSPECTOR=1 (also Load sample on the Import page)."""
    if not settings.demo_inspector():
        raise HTTPException(404)


router = APIRouter(tags=["inspector"], dependencies=[Depends(inspector_on)])
Viewer = Annotated[Persona, Depends(current_persona)]


def scorer_label() -> str:
    """The scorer the worker picks (app.adapters.scoring.select reads the same settings)."""
    if settings.ai_scoring_live():  # select() checks live first too
        return "live"
    return "sim" if settings.ai_scoring() == "sim" else "stand-in"


def drawer(persona: Persona | None) -> dict | None:
    """What base.html's drawer shows; None = no drawer (flag off, signed out, or an approver: console only)."""
    if not settings.demo_inspector() or persona is None or approver_db_role(persona.role) or panelist_db_role(persona.role):
        return None
    with tenant_tx(persona) as conn:
        ai = switch_view(conn, persona)
        # The platform total includes other clients' spend: the box follows the pill's rule (row 21, FR-21-01; Hoang Dec 13)
        spend_info = spend_summary(conn) if can_see_spend_pill(persona.tenant_id, persona.role, True) else None
    return {"ai": ai, "spend": spend_info, "scorer": scorer_label(), "fault_kinds": sorted(FAULT_KINDS - {"none"})}


templates.env.globals["inspector_drawer"] = drawer


def _alert(text: str, status_code: int) -> HTMLResponse:
    return HTMLResponse(f'<p role="alert">{html.escape(text, quote=False)}</p>', status_code=status_code)


def _status(request: Request, plan: dict) -> HTMLResponse:
    return templates.TemplateResponse(request, "_fault_status.html", {"plan": plan})


@router.get("/inspector/faults", response_class=HTMLResponse,
            summary="Fault status fragment (polled while the drawer is open): the kind and the calls it still applies to")
def fault_status(request: Request, persona: Viewer):
    try:
        r = httpx.get(f"{settings.sims_url()}/sim/openrouter/faults", timeout=2)
        r.raise_for_status()
    except httpx.HTTPError:
        return _alert("Simulator unreachable", 503)
    return _status(request, r.json())


@router.post("/inspector/faults", response_class=HTMLResponse,
             summary="Set the sims fault plan for the next N model calls (kind none clears it): fragment; 422 bad kind or count; 503 sims down")
def set_fault(request: Request, persona: Viewer, kind: Annotated[str, Form()] = "", count: Annotated[str, Form()] = ""):
    if kind == "none":
        n = 0
    elif kind in FAULT_KINDS and count.isdigit() and 1 <= int(count) <= 30:
        n = int(count)
    else:
        return _alert("Pick a fault and 1 to 30 calls.", 422)
    try:
        # The sims want 1-30 even to clear; kind none ignores it and sets 0.
        r = httpx.post(f"{settings.sims_url()}/sim/openrouter/faults", json={"kind": kind, "count": n or 1}, timeout=2)
        r.raise_for_status()
    except httpx.HTTPError:
        return _alert(UNREACHABLE, 503)
    with tenant_tx(persona) as conn:  # the event lands in the actor's tenant; the plan itself is global
        emit(conn, "sim_fault_set", "inspector_faults", {"kind": kind, "count": n})
    return _status(request, r.json())
