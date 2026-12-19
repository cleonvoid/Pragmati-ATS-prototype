"""The hosted demo's sign-in page, in front of both sites (CHORE-hackathon, Card 1). Not the persona picker: that is /login.

Caddy asks GET /signin/check before every request except a guest's and /signin itself (Caddyfile, forward_auth). With no
SITE_LOGIN_HASH set (a laptop, where there is no Caddy) the form is a 404 and the check lets nobody through.

The password is never stored: SITE_LOGIN_HASH in .env.prod holds its scrypt hash. Make one with
    python -m app.web.site_login
"""

import getpass
import hashlib
import hmac
import secrets
import time
from threading import Lock
from typing import Annotated
from urllib.parse import urlencode

import jwt
from fastapi import APIRouter, Form, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app import settings
from app.web.routes import templates

router = APIRouter(tags=["site login"])
COOKIE = "pragmati_site"
COOKIE_SECONDS = 24 * 3600
ALGORITHM = "HS256"
MAX_TRIES, WINDOW_SECONDS = 10, 600  # failed tries per client IP
PAGE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "same-origin", "X-Frame-Options": "DENY"}


# The password ---------------------------------------------------------------------------------------------------------


def hash_password(password: str, salt: str | None = None) -> str:
    """"scrypt:<salt>:<hash>": no $ sign, so nothing in .env.prod needs escaping. About 16 MB and 0.2 s a try."""
    salt = salt or secrets.token_hex(16)
    return f"scrypt:{salt}:{hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=5).hex()}"


def password_ok(user: str, password: str) -> bool:
    """The hash is always computed, so a wrong user name takes as long as a wrong password. A malformed stored hash: False."""
    stored = settings.site_login_hash()
    try:
        right = hmac.compare_digest(hash_password(password, stored.split(":")[1]), stored)
    except (IndexError, ValueError, TypeError):
        return False
    return hmac.compare_digest(user.encode(), settings.site_login_user().encode()) and right


# Repeated attempts ----------------------------------------------------------------------------------------------------

# shortcut: in memory, so it works for one app process (the hosted demo runs one); more than one would need a table.
_failed: dict[str, list[float]] = {}  # client IP → when each failed try was made, oldest first
_one_at_a_time = Lock()  # parallel guesses queue, so each is counted before the next, and only one hash uses memory


def try_sign_in(ip: str, user: str, password: str) -> tuple[bool, int]:
    """(signed in, seconds to wait). A blocked IP is refused even with the right password, and that try isn't counted."""
    with _one_at_a_time:
        now = time.monotonic()
        for key in list(_failed):  # forget old tries, so the dict can't grow for ever
            _failed[key] = [t for t in _failed[key] if now - t < WINDOW_SECONDS]
            if not _failed[key]:
                del _failed[key]
        tries = _failed.get(ip, [])
        if len(tries) >= MAX_TRIES:
            return False, int(WINDOW_SECONDS - (now - tries[0])) + 1
        if password_ok(user, password):
            _failed.pop(ip, None)
            return True, 0
        _failed[ip] = tries + [now]
        return False, 0


# The cookie -----------------------------------------------------------------------------------------------------------


def _key() -> bytes:
    """Made from the password hash too: a new password ends every session, and the sims, which know only DEV_JWT_SECRET,
    can't sign this cookie."""
    return hashlib.sha256(f"site-login:{settings.jwt_secret()}:{settings.site_login_hash()}".encode()).digest()


def issue_cookie() -> str:
    now = int(time.time())
    return jwt.encode({"typ": "site", "iat": now, "exp": now + COOKIE_SECONDS}, _key(), algorithm=ALGORITHM)


def signed_in(token: str | None) -> bool:
    if not token or not settings.site_login_hash():
        return False
    try:
        claims = jwt.decode(token, _key(), algorithms=[ALGORITHM], options={"require": ["typ", "iat", "exp"]})
    except (jwt.InvalidTokenError, UnicodeError):
        return False
    return claims["typ"] == "site"


# The routes -----------------------------------------------------------------------------------------------------------


def _target(site: str, path: str) -> str:
    """Where to go after signing in: always one of our two hosts, then a path. No URL is ever taken from the request."""
    host = settings.sims_host() if site == "sims" else settings.app_host()
    return f"https://{host}{path if path.startswith('/') else '/'}"


def _form(request: Request, site: str, path: str, status_code: int = 200, error: str | None = None,
          headers: dict | None = None) -> HTMLResponse:
    if not settings.site_login_hash():
        raise HTTPException(404)
    return templates.TemplateResponse(request, "signin.html", {"site": site, "path": path, "error": error},
                                      status_code=status_code, headers={**PAGE_HEADERS, **(headers or {})})


@router.get("/signin", response_class=HTMLResponse, summary="Hosted demo: the sign-in form for both sites, no auth")
def signin_page(request: Request, site: str = "app", path: str = "/"):
    return _form(request, site, path)


@router.post("/signin", status_code=303, summary="Hosted demo: check the password, set the 24 h cookie, go back to the page",
             responses={303: {"description": "Signed in"}, 401: {"description": "Wrong user name or password"},
                        429: {"description": "Too many failed tries from this IP; Retry-After says how long"}})
def signin(request: Request, username: Annotated[str, Form()] = "", password: Annotated[str, Form()] = "",
           site: Annotated[str, Form()] = "app", path: Annotated[str, Form()] = "/"):
    # The client IP is the one Caddy saw: it overwrites X-Forwarded-For, and only Caddy reaches this port in prod.
    ok, wait = try_sign_in(request.client.host, username, password)
    if wait:
        return _form(request, site, path, 429, f"Too many tries. Wait {wait // 60 + 1} minutes, then try again.",
                     {"Retry-After": str(wait)})
    if not ok:
        return _form(request, site, path, 401, "Wrong user name or password.")
    response = RedirectResponse(_target(site, path), status_code=303, headers=PAGE_HEADERS)
    response.set_cookie(COOKIE, issue_cookie(), max_age=COOKIE_SECONDS, httponly=True, samesite="lax", path="/",
                        domain=settings.cookie_domain(), secure=settings.is_prod())
    return response


@router.get("/signin/check", summary="Caddy's question before each request: 204 signed in; else 303 to the form, or 401",
            responses={204: {"description": "Signed in"}, 303: {"description": "A page load: to the form"},
                       401: {"description": "Anything else (htmx, a form post, curl)"}})
def check(request: Request, x_forwarded_method: Annotated[str, Header()] = "", x_forwarded_host: Annotated[str, Header()] = "",
          x_forwarded_uri: Annotated[str, Header()] = "/"):
    if signed_in(request.cookies.get(COOKIE)):
        return Response(status_code=204)
    page_load = x_forwarded_method == "GET" and "text/html" in request.headers.get("accept", "") and "HX-Request" not in request.headers
    if not page_load:  # htmx 4 swaps a 4xx into the panel: one line, never the whole form
        return HTMLResponse('<p class="muted">Signed out: reload the page to sign in.</p>', status_code=401, headers=PAGE_HEADERS)
    # The path only: a query string may hold a name search, and personal data never goes into a URL we build.
    query = urlencode({"site": "sims" if x_forwarded_host == settings.sims_host() else "app",
                       "path": x_forwarded_uri.split("?")[0]})
    return RedirectResponse(f"https://{settings.app_host()}/signin?{query}", status_code=303, headers=PAGE_HEADERS)


if __name__ == "__main__":
    first = getpass.getpass("New password: ")
    if len(first) < 12 or first != getpass.getpass("Again: "):
        raise SystemExit("The two must match and have at least 12 characters. Nothing was made.")
    print(f"SITE_LOGIN_HASH='{hash_password(first)}'")
