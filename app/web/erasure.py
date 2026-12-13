"""Erasing one candidate (row 14, SPEC-14 FR-14-02, 06; API contract): DELETE /v1/candidates/{id} and the erase page.

Who may erase is decided here, from the session's persona and tenants.py `erasure_roles`; the core gets the decision
(it is only called when allowed), never a role from the request. The order of answers: not visible to this persona
(unknown, another tenant, exec_band_L9 for a non-hr_exec, already erased) → 404; visible but not an erasing role → 403;
then the core: refused or busy → 409, done → 200. Plain `def` routes: the erasure may wait on row locks.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse

from app.config.tenants import PERSONAS, erasure_roles, system_name, ui_theme
from app.core import erasure
from app.db.session import tenant_tx
from app.web.auth import Persona
from app.web.pool import as_uuid, missing_page
from app.web.routes import current_persona, templates

router = APIRouter(tags=["erasure"])
NOT_ALLOWED = "Only HR can erase a candidate."


def check(persona: Persona, candidate_id: str) -> tuple[str | None, str | None]:
    """(candidate id, None) when this persona may erase it, else (id or None, "not_found" | "not_allowed")."""
    cid = as_uuid(candidate_id)
    if cid is None:
        return None, "not_found"
    with tenant_tx(persona) as conn:  # the persona's own RLS decides what it can see
        visible = conn.execute("select 1 from candidates where id = %s", (cid,)).fetchone() is not None
    if not visible:
        return cid, "not_found"
    if persona.role not in erasure_roles(persona.tenant_id):
        return cid, "not_allowed"
    return cid, None


def run(persona: Persona, cid: str, trigger: str) -> tuple[int, dict]:
    """Call the core; (status, body) as the API contract says."""
    try:
        done = erasure.erase(persona.tenant_id, cid, trigger=trigger, actor_pod=persona.pod_id, actor_role=persona.role)
    except erasure.NotFound:
        return 404, {"error": "not_found"}
    except erasure.Refused as refused:
        message = erasure.REFUSAL_MESSAGES[refused.code].format(system=system_name(persona.tenant_id))
        return 409, {"error": refused.code, "message": message}
    except erasure.Busy:
        return 409, {"error": "busy", "message": erasure.BUSY_MESSAGE}
    return 200, {"erased": True, **done}


@router.delete(
    "/v1/candidates/{candidate_id}",
    summary="Erase one candidate's personal data (HR exec / Delivery lead only; all or nothing)",
    responses={
        200: {"description": '{"erased": true, "erasure_id": "<uuid>", "rows": {"<table>": <count>}}'},
        401: {"description": "No valid persona cookie"},
        403: {"description": '{"error": "not_allowed"}: a role that may not erase, on a candidate it can see'},
        404: {"description": '{"error": "not_found"}: unknown, another tenant, hidden from you, or already erased'},
        409: {"description": '{"error": "hire_exists" | "bench_managed" | "screening_in_progress" | "import_in_progress" | "busy", '
                             '"message": "..."}: nothing was changed'},
    },
)
def erase_api(candidate_id: str, persona: Annotated[Persona, Depends(current_persona)]):
    cid, error = check(persona, candidate_id)
    if error:
        return JSONResponse({"error": error}, status_code=404 if error == "not_found" else 403)
    status, body = run(persona, cid, "erase_api")
    return JSONResponse(body, status_code=status)


def page(request: Request, persona: Persona, cid: str, state: dict, status_code: int = 200) -> HTMLResponse:
    """The whole confirm page, or only its panel for an htmx request (htmx 4 swaps a 409 in too: that is the point)."""
    name = "_erase_panel.html" if "HX-Request" in request.headers else "erase_confirm.html"
    return templates.TemplateResponse(request, name, {"persona": persona, "personas": PERSONAS, "cid": cid, "theme": ui_theme(persona.tenant_id), **state},
                                      status_code=status_code)


@router.get(
    "/candidates/{candidate_id}/erase",
    response_class=HTMLResponse,
    summary="Confirm page: what erasure removes and what stays",
    responses={200: {"description": "Page"}, 401: {"description": "No valid persona cookie"},
               403: {"description": NOT_ALLOWED}, 404: {"description": "Candidate not visible to you"}},
)
def erase_confirm(request: Request, candidate_id: str, persona: Annotated[Persona, Depends(current_persona)]):
    cid, error = check(persona, candidate_id)
    if error == "not_found":
        return missing_page(request, persona)
    if error:
        return page(request, persona, cid, {"state": "not_allowed", "message": NOT_ALLOWED}, 403)
    return page(request, persona, cid, {"state": "confirm"})


@router.post(
    "/candidates/{candidate_id}/erase",
    response_class=HTMLResponse,
    summary="Erase: 'Personal data erased.' with the erasure id, or the refusal in place (409)",
    responses={200: {"description": "Erased"}, 401: {"description": "No valid persona cookie"},
               403: {"description": NOT_ALLOWED}, 404: {"description": "Candidate not visible to you"},
               409: {"description": "Refused or busy: nothing was changed"}},
)
def erase_submit(request: Request, candidate_id: str, persona: Annotated[Persona, Depends(current_persona)]):
    cid, error = check(persona, candidate_id)
    if error == "not_found":
        return missing_page(request, persona)
    if error:
        return page(request, persona, cid, {"state": "not_allowed", "message": NOT_ALLOWED}, 403)
    status, body = run(persona, cid, "erase_button")
    if status == 404:
        return missing_page(request, persona)
    if status == 409:
        return page(request, persona, cid, {"state": "refused", "code": body["error"], "message": body["message"]}, 409)
    return page(request, persona, cid, {"state": "erased", "erasure_id": body["erasure_id"]})
