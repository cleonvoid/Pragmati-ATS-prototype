"""Public read-only careers page (row 13, SPEC-13 FR-13-05).

No login required, zero DB connections, zero candidate PII, zero pod names. Reads live `careers` postings for the
tenant from the configured JobBoardPort adapter over HTTP. POST /v1/applications stays out of scope.
"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from app.config import tenants as tenant_config
from app.config.tenants import TENANTS
from app.ports import BoardUnavailable
from app.web.routes import templates

router = APIRouter(tags=["careers"])


@router.get("/careers/{tenant_id}", response_class=HTMLResponse,
            summary="Public read-only careers listing of live roles for a tenant (no login)")
def careers_page(request: Request, tenant_id: str):
    if tenant_id not in TENANTS:
        raise HTTPException(status_code=404, detail="Unknown careers page")
    board_port = tenant_config.adapter(tenant_id, "job_boards")
    try:
        jobs = board_port.list_careers(tenant_id)
    except BoardUnavailable:
        return templates.TemplateResponse(
            request, "careers.html",
            {"tenant_name": TENANTS[tenant_id]["name"], "jobs": [], "unavailable": True},
            status_code=503,
        )
    return templates.TemplateResponse(
        request, "careers.html",
        {"tenant_name": TENANTS[tenant_id]["name"], "jobs": jobs, "unavailable": False},
        status_code=200,
    )
