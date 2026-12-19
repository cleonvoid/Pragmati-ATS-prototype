"""FastAPI app: the recruiter workbench and (from row 02 on) the simulators."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app import settings
from app.adapters import scoring
from app.adapters.inbound import erp_events, rest_api
from app.db.migrate import status_line
from app.web import (careers, erasure, guest, hires, impact, imports, inspector, interviews, offers, pool, requisitions, routes, screening,
                     settings_ai, shortlists, site_login)
from app.web.access_log import add_access_log

@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.refuse_placeholder_secrets()  # prod with a placeholder or dev secret stops the app from starting (FIX-07)
    scoring.check_mode()  # live without both caps, or a bad AI_SCORING, stops the app from starting (SPEC-22 FR-22-01)
    print(status_line(settings.app_dsn()), flush=True)  # the migration ceiling, visible in docker compose logs
    yield


app = FastAPI(title="Pragmati ATS prototype", version="0.1.0", lifespan=lifespan,
              dependencies=[Depends(routes.needs_pod)])  # row 14: no pod action for a pod-less persona
add_access_log(app)
guest.add_guest_headers(app)  # added after the access log, so it wraps it: a guest 500 is logged, then gets the fixed page
app.include_router(routes.router)
app.include_router(rest_api.router)
app.include_router(erp_events.router)
app.include_router(imports.router)
app.include_router(pool.router)
app.include_router(hires.router)
app.include_router(impact.router)
app.include_router(guest.router)
app.include_router(shortlists.router)
app.include_router(requisitions.router)
app.include_router(interviews.router)
app.include_router(offers.router)
app.include_router(careers.router)
app.include_router(screening.router)
app.include_router(erasure.router)
app.include_router(settings_ai.router)
app.include_router(inspector.router)
app.include_router(site_login.router)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "web" / "static"), name="static")


@app.exception_handler(routes.NotLoggedIn)
def not_logged_in(request: Request, exc: routes.NotLoggedIn):
    """Fail closed: no valid persona → 401 and the picker. Never a default tenant.
    An htmx request gets one line instead: htmx 4 swaps a 4xx into the page, and the whole picker must not land
    inside a job row or an upload panel."""
    if "HX-Request" in request.headers:
        return HTMLResponse('<p class="muted">Signed out: pick a persona.</p>', status_code=401)
    return routes.render_picker(request, 401)
