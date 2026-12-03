"""FastAPI app: the recruiter workbench and (from row 02 on) the simulators."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from app.adapters.inbound import rest_api
from app.web import imports, pool, routes

app = FastAPI(title="Pragmati ATS prototype", version="0.1.0")
app.include_router(routes.router)
app.include_router(rest_api.router)
app.include_router(imports.router)
app.include_router(pool.router)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "web" / "static"), name="static")


@app.exception_handler(routes.NotLoggedIn)
def not_logged_in(request: Request, exc: routes.NotLoggedIn):
    """Fail closed: no valid persona → 401 and the picker. Never a default tenant."""
    return routes.render_picker(request, 401)
