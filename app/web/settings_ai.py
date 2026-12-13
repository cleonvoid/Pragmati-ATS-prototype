"""POST /settings/ai-screening (SPEC-16 FR-16-06, 07): pause or resume AI screening for the persona's own tenant.

Only the tenant's switch role (tenants.ai_switch_role) gets past the 403 here; the database refuses anyone else too
(migration 021's update policy), so this check is for a clear answer, not the guard. Tenant-wide: no pod needed.
"""

import html
import re
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from app.config import tenants as tenant_config
from app.core import ai_switch
from app.db.session import tenant_tx
from app.web.auth import Persona
from app.web.routes import current_persona, templates
from app.web.requisitions import switch_view
from app.web.screening import _go

router = APIRouter(tags=["settings"])
Viewer = Annotated[Persona, Depends(current_persona)]
SAFE_NEXT = re.compile(r"^/[a-zA-Z0-9/_-]*$")


def _safe_next(raw: str) -> str:
    """Allow only a relative internal path with no query string or protocol-relative // (FR-21-04)."""
    if raw and SAFE_NEXT.fullmatch(raw) and "//" not in raw:
        return raw
    return "/requisitions"


def _refused(code: str, text: str, status_code: int) -> HTMLResponse:
    return HTMLResponse(f'<p data-refused="{code}" role="alert">{html.escape(text, quote=False)}</p>', status_code=status_code)


@router.post("/settings/ai-screening",
             summary="Pause (enabled=0) or resume (enabled=1) AI screening for your company: 303 to safe next or /requisitions; 403 unless your role is the switch role")
def switch(request: Request, persona: Viewer, enabled: Annotated[str, Form()] = "",
           next: Annotated[str, Form()] = ""):
    if persona.role != tenant_config.ai_switch_role(persona.tenant_id):
        who = tenant_config.ai_switch_label(persona.tenant_id)
        return _refused("not_switch_role", f"Only {who} can pause or resume AI screening.", 403)
    if enabled not in ("0", "1"):
        return _refused("enabled_invalid", "Choose Pause or Resume.", 422)
    with tenant_tx(persona) as conn:
        ai_switch.set_enabled(conn, enabled == "1")
        ai = switch_view(conn, persona)
    if "HX-Request" in request.headers:  # the Inspector drawer swaps its switch line in place
        return templates.TemplateResponse(request, "_inspector_ai.html", {"ai": ai})
    return _go(request, _safe_next(next))
