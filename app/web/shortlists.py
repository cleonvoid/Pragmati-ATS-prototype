"""The sharer's shortlist pages (row 09, SPEC-09 FR-09-01, 02, 08; API contract). Persona routes, each in tenant_tx, so RLS
keeps them to the sharer's tenant and pod: another pod's shortlist is the same 404 as one that doesn't exist.

The rules (caps, tiers, the lock order) live in app/core/shortlists.py; this layer parses forms, mints the guest token for
a new link (the core only ever sees its SHA-256) and renders. Plain forms and 303s, no htmx. A refusal shows a fixed text
for its code (data-refused), never what was typed.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from app.config.tenants import PERSONAS, masking_profile, share_ui
from app.core import placements, screening, shortlists
from app.db.session import tenant_tx
from app.web import guest_auth
from app.web.auth import Persona
from app.web.routes import current_persona, templates

router = APIRouter(tags=["shortlists"])
Sharer = Annotated[Persona, Depends(current_persona)]
LIFETIMES = {"24h": 24, "72h": 72}
REFUSED = {
    "restricted": "This candidate can't be shared.",
    "placed": "This candidate is placed, so they can't be shared.",
    "duplicate": "This candidate is already on the shortlist.",
    "full": "This shortlist already has 20 candidates, the most it can hold.",
    "withheld": "This CV couldn't be masked safely, so it can't be shared.",
    "links_full": "This shortlist already has 10 active links. Revoke one first.",
}
LINK_HEADERS = {  # the link-created page shows the token once: never cached, never sent on as a referrer (FR-09-02)
    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow",
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
}


def _render(request: Request, persona: Persona, name: str, status_code: int = 200, **context):
    return templates.TemplateResponse(request, name, {"persona": persona, "personas": PERSONAS, **context},
                                      status_code=status_code)


def _not_found(request: Request, persona: Persona):
    return _render(request, persona, "hire_missing.html", 404)


def _page(request: Request, persona: Persona, shortlist_id: str, status_code: int = 200, refused: str | None = None,
          error: str | None = None, added: str | None = None, new_link: dict | None = None):
    """The shortlist page in a fresh transaction (after a refusal, the change's own transaction has ended)."""
    try:
        with tenant_tx(persona) as conn:
            view = shortlists.shortlist_view(conn, shortlist_id)
    except shortlists.NotFound:
        return _not_found(request, persona)
    return _render(request, persona, "shortlist.html", status_code, view=view, refused=refused,
                   refused_text=REFUSED.get(refused), error=error, added=added, new_link=new_link,
                   share=share_ui(persona.tenant_id))


def _list(request: Request, persona: Persona, status_code: int = 200, add: str | None = None, error: str | None = None,
          collision: dict | None = None, band_info: dict | None = None, run_id: str | None = None):
    with tenant_tx(persona) as conn:
        rows = conn.execute("select s.id::text, s.title, s.updated_at, (select count(*) from shortlist_items i "
                            "where i.shortlist_id = s.id and i.removed_at is null) from shortlists s "
                            "order by s.updated_at desc").fetchall()
        if add and (collision is None or band_info is None):
            cand = conn.execute("select availability from candidates where id = %s", (add,)).fetchone()
            if cand is not None and not placements.is_placed(cand[0]):
                if collision is None:
                    other_pods, age_days, needs_ack = placements.collision_info(conn, add)
                    if other_pods:
                        collision = {
                            "age": placements.age_phrase(age_days),
                            "mode": "ask" if needs_ack else "info",
                            "is_409": False,
                            "problem": None,
                        }
                if band_info is None:
                    found_run_id, band, needs_band = screening.low_band_info(conn, add, run_id=run_id)
                    if needs_band:
                        band_info = {
                            "run_id": found_run_id,
                            "band": band,
                            "is_409": False,
                            "problem": None,
                        }
    return _render(request, persona, "shortlists.html", status_code, shortlists=rows, add=add, error=error,
                   collision=collision, band_info=band_info)


@router.get("/shortlists", summary="Your pod's shortlists; ?add=<candidate id> offers to add that candidate")
def shortlists_page(request: Request, persona: Sharer, add: str | None = None, run_id: str | None = None):
    try:
        add = str(uuid.UUID(add)) if add else None
    except ValueError:
        add = None
    try:
        run_id = str(uuid.UUID(run_id)) if run_id else None
    except ValueError:
        run_id = None
    return _list(request, persona, add=add, run_id=run_id)


@router.post("/shortlists", summary="Create a shortlist: 303 to it; 422 for an empty or long title")
def create_shortlist(request: Request, persona: Sharer, title: Annotated[str, Form()] = ""):
    try:
        with tenant_tx(persona) as conn:
            sid = shortlists.create_shortlist(conn, title)
    except ValueError:
        return _list(request, persona, 422, error=f"A title is 1 to {shortlists.TITLE_MAX} characters.")
    return RedirectResponse(f"/shortlists/{sid}", status_code=303)


@router.get("/shortlists/{shortlist_id}", summary="A shortlist: items with internal contacts, links with state, decisions with history")
def shortlist_page(request: Request, persona: Sharer, shortlist_id: str, added: str | None = None):
    try:
        added = str(uuid.UUID(added)) if added else None
    except ValueError:
        added = None
    return _page(request, persona, shortlist_id, added=added)


@router.post(
    "/shortlists/{shortlist_id}/items",
    summary="Add a candidate: 303 with ?added=<item_id>; 404; 409 with refusal code, needs_acknowledgement, or band_justification_required",
    responses={
        303: {"description": "Redirect to shortlist with ?added=<item_id>"},
        401: {"description": "No valid persona cookie"},
        404: {"description": "Shortlist or candidate not visible to you"},
        409: {"description": "Refusal code (restricted, placed, duplicate, full, withheld), needs_acknowledgement, or band_justification_required"},
    },
)
def add_item(
    request: Request,
    persona: Sharer,
    shortlist_id: str,
    candidate_id: Annotated[str, Form()] = "",
    acknowledge: Annotated[str, Form()] = "",
    ack_reason: Annotated[str, Form()] = "",
    band_reason: Annotated[str, Form()] = "",
    run_id: Annotated[str, Form()] = "",
):
    refused = None
    item_id = None
    try:
        with tenant_tx(persona) as conn:
            try:
                item_id = shortlists.add_item(
                    conn,
                    shortlist_id,
                    candidate_id,
                    profile=masking_profile(persona.tenant_id),
                    acknowledge=acknowledge,
                    reason=ack_reason,
                    band_reason=band_reason,
                    run_id=run_id or None,
                    actor_role=persona.role,
                )
            except shortlists.Refused as exc:  # caught inside the transaction, so the refusal's event is committed
                refused = exc.code
    except shortlists.NotFound:
        return _not_found(request, persona)
    except shortlists.NeedsShortlistAcknowledgements as exc:
        return _list(
            request,
            persona,
            409,
            add=candidate_id,
            run_id=exc.band.run_id,
            collision={
                "age": placements.age_phrase(exc.collision.age_days),
                "mode": "ask",
                "is_409": True,
                "problem": exc.collision.problem,
            },
            band_info={
                "run_id": exc.band.run_id,
                "band": exc.band.band,
                "is_409": True,
                "problem": exc.band.problem,
            },
        )
    except placements.NeedsAcknowledgement as exc:
        return _list(
            request,
            persona,
            409,
            add=candidate_id,
            run_id=run_id or None,
            collision={
                "age": placements.age_phrase(exc.age_days),
                "mode": "ask",
                "is_409": True,
                "problem": exc.problem,
            },
        )
    except screening.NeedsBandJustification as exc:
        return _list(
            request,
            persona,
            409,
            add=candidate_id,
            run_id=exc.run_id,
            band_info={
                "run_id": exc.run_id,
                "band": exc.band,
                "is_409": True,
                "problem": exc.problem,
            },
        )
    if refused:
        return _page(request, persona, shortlist_id, 409, refused=refused)
    return RedirectResponse(f"/shortlists/{shortlist_id}?added={item_id}", status_code=303)


@router.post("/shortlists/{shortlist_id}/items/{item_id}/remove", summary="Remove an item: 303; 404")
def remove_item(request: Request, persona: Sharer, shortlist_id: str, item_id: str):
    try:
        with tenant_tx(persona) as conn:
            shortlists.remove_item(conn, shortlist_id, item_id)
    except shortlists.NotFound:
        return _not_found(request, persona)
    return RedirectResponse(f"/shortlists/{shortlist_id}", status_code=303)


@router.post("/shortlists/{shortlist_id}/links", summary="Create a guest link: 200 shortlist page with one-time URL callout; 404; 409; 422")
def create_link(request: Request, persona: Sharer, shortlist_id: str, reviewer_label: Annotated[str, Form()] = "",
                lifetime: Annotated[str, Form()] = "72h"):
    hours = LIFETIMES.get(lifetime)
    if hours is None:
        return _page(request, persona, shortlist_id, 422, error="A link lasts 24 or 72 hours.")
    label = (reviewer_label or "").strip() or share_ui(persona.tenant_id)["default_label"]
    link_id = str(uuid.uuid4())
    token, sha = guest_auth.mint(persona.tenant_id, link_id, hours)
    try:
        with tenant_tx(persona) as conn:
            shortlists.create_link(conn, shortlist_id, link_id=link_id, token_sha256=sha, reviewer_label=label,
                                   hours=hours)
    except shortlists.NotFound:
        return _not_found(request, persona)
    except shortlists.Refused as exc:
        return _page(request, persona, shortlist_id, 409, refused=exc.code)
    except ValueError:
        return _page(request, persona, shortlist_id, 422,
                     error=f"A reviewer label is 1 to {shortlists.LABEL_MAX} characters.")
    response = _page(request, persona, shortlist_id, 200,
                     new_link={"url": f"{request.base_url}g/{token}", "hours": hours})
    response.headers.update(LINK_HEADERS)
    return response


@router.post("/shortlists/{shortlist_id}/links/{link_id}/revoke", summary="Revoke a link: 303 (also when already revoked); 404")
def revoke_link(request: Request, persona: Sharer, shortlist_id: str, link_id: str):
    try:
        with tenant_tx(persona) as conn:
            shortlists.revoke_link(conn, shortlist_id, link_id)
    except shortlists.NotFound:
        return _not_found(request, persona)
    return RedirectResponse(f"/shortlists/{shortlist_id}", status_code=303)
