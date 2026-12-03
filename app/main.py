"""FastAPI app: the recruiter workbench and (from row 02 on) the simulators."""

from fastapi import FastAPI, Request

from app.web import routes

app = FastAPI(title="Pragmati ATS prototype", version="0.1.0")
app.include_router(routes.router)


@app.exception_handler(routes.NotLoggedIn)
def not_logged_in(request: Request, exc: routes.NotLoggedIn):
    """Fail closed: no valid persona → 401 and the picker. Never a default tenant."""
    return routes.render_picker(request, 401)
