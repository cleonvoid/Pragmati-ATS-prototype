"""Pages and the dev-login picker. API contract from SPEC-00 (stubs until C-00-006 / C-00-009)."""

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

router = APIRouter()

NOT_YET = "not built yet (SPEC-00 contract stub)"


@router.get("/healthz", summary="Liveness check, no auth")
def healthz() -> dict:
    raise HTTPException(501, NOT_YET)


@router.get("/login", response_class=HTMLResponse, summary="Persona picker page, no auth")
def login_page():
    raise HTTPException(501, NOT_YET)


@router.post(
    "/login",
    status_code=303,
    summary="Pick a persona: sets the dev JWT cookie and redirects to /",
    responses={303: {"description": "Cookie set, redirect to /"}, 400: {"description": "Unknown persona"}},
)
def login():
    raise HTTPException(501, NOT_YET)


@router.post(
    "/logout",
    status_code=303,
    summary="Clear the cookie and redirect to /login",
    responses={303: {"description": "Redirect to /login"}},
)
def logout():
    raise HTTPException(501, NOT_YET)


@router.get(
    "/",
    response_class=HTMLResponse,
    summary="Home: who you are, the pod notes and candidates RLS lets you see",
    responses={401: {"description": "No valid persona cookie; body is the picker"}},
)
def home():
    raise HTTPException(501, NOT_YET)
