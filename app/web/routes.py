"""Pages and the dev-login picker (SPEC-00 API contract)."""

from pathlib import Path
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.config.tenants import PERSONAS
from app.db.session import tenant_tx
from app.web.auth import COOKIE_NAME, TOKEN_SECONDS, Persona, issue_token, read_token

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


class NotLoggedIn(Exception):
    """No valid persona cookie. Turned into a 401 picker page by app.main."""


def current_persona(request: Request) -> Persona:
    """FastAPI dependency: the persona from the cookie, or 401. Runs before any DB access."""
    persona = read_token(request.cookies.get(COOKIE_NAME))
    if persona is None:
        raise NotLoggedIn()
    return persona


def render_picker(request: Request, status_code: int, error: str | None = None) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "login.html",
        {"personas": PERSONAS, "persona": None, "error": error},
        status_code=status_code,
    )


@router.get("/healthz", summary="Liveness check, no auth")
def healthz() -> dict:
    return {"ok": True}


@router.get("/login", response_class=HTMLResponse, summary="Persona picker page, no auth")
def login_page(request: Request):
    return render_picker(request, 200)


@router.post(
    "/login",
    status_code=303,
    summary="Pick a persona: sets the dev JWT cookie and redirects to /",
    responses={303: {"description": "Cookie set, redirect to /"}, 400: {"description": "Unknown persona"}},
)
async def login(request: Request):
    # A plain urlencoded form; parsed by hand so we don't need python-multipart.
    form = parse_qs((await request.body()).decode("utf-8"))
    key = form.get("persona", [""])[0]
    if key not in PERSONAS:
        return render_picker(request, 400, error="Unknown persona.")
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        issue_token(key),
        max_age=TOKEN_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


@router.post(
    "/logout",
    status_code=303,
    summary="Clear the cookie and redirect to /login",
    responses={303: {"description": "Redirect to /login"}},
)
def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


@router.get(
    "/",
    response_class=HTMLResponse,
    summary="Home: who you are, the pod notes and candidates RLS lets you see",
    responses={401: {"description": "No valid persona cookie; body is the picker"}},
)
def home(request: Request, persona: Persona = Depends(current_persona)):
    # No WHERE tenant_id / pod_id / role here on purpose: RLS does all the filtering.
    with tenant_tx(persona) as conn:
        notes = conn.execute("select pod_id, body from pod_notes order by created_at").fetchall()
        candidates = conn.execute(
            "select full_name, skills, seniority, availability from candidates"
            " where confidentiality_tier = 'standard' order by full_name"
        ).fetchall()
        restricted = conn.execute(
            "select full_name, confidentiality_tier from candidates"
            " where confidentiality_tier <> 'standard' order by full_name"
        ).fetchall()
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "personas": PERSONAS,
            "persona": persona,
            "notes": notes,
            "candidates": candidates,
            "restricted": restricted,
            "visible_count": len(candidates) + len(restricted),
        },
    )
