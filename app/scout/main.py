"""Loopback rehearsal entry point. No normal ATS admin, placement or mailbox endpoints."""

import asyncio
import os
from contextlib import asynccontextmanager, suppress
from datetime import date
from html import escape
from pathlib import Path
import re
import secrets
import time
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import settings
from app.adapters.inbound import erp_events
from app.core import shortlists, placements, screening
from app.db.session import tenant_tx
from app.web import auth, guest
from app.web.access_log import add_access_log
from app.scout import decisions, ledger, presentation, requirements, review, workflow
from app.scout.matching import SKILLS, LEVELS
from app.scout.ledger import Conflict, add_request, edit, event, read, refresh, snapshot
from app.scout.scenario import CLIENTS, PRIVACY, RECRUITER, SEAT, enabled, new_state

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "views")
last_check = 0
SESSION_COOKIE = "scout_session"

# Optional, preconfigured HTTPS origin serving only guest routes. Never infer it from Host.
REVIEW_ORIGIN = os.getenv("SCOUT_REVIEW_ORIGIN", "").rstrip("/")
if REVIEW_ORIGIN and not re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)+", REVIEW_ORIGIN):
    raise RuntimeError("Use an HTTPS guest hostname without a path, credentials or port.")
REVIEW_HOST = urlsplit(REVIEW_ORIGIN).hostname
LOCAL = ["127.0.0.1","localhost","testserver","ats-scout-app"]
if REVIEW_HOST in LOCAL:
    raise RuntimeError("The guest hostname must be separate from the app.")


def simulator_up():
    try:
        return httpx.get(settings.sims_url()+"/healthz", timeout=0.8, trust_env=False).status_code == 200
    except httpx.HTTPError:
        return False


def simulator(path, expected):
    try:
        response = httpx.post(settings.sims_url() + path, cookies={auth.COOKIE_NAME: auth.issue_token(SEAT)},
                              timeout=4, trust_env=False)
        return response.status_code == expected
    except httpx.HTTPError:
        return False


def reset(empty=False, only_if_missing=False, expected_run=None):
    with edit() as (conn, state):
        if expected_run is not None:
            workflow.required(state.get("run") == expected_run)
        if state and only_if_missing:
            # Re-evaluate persisted assignments once when upgrading a running rehearsal.
            refresh(conn, state, True)
            return
        if state:
            ledger.lock_reviews(conn, state)
            for r in state["requests"]:
                if r["proposal"]:
                    ledger.revoke(conn, r["proposal"])
        start = date.fromisoformat(os.getenv("SCOUT_START") or "2026-12-28")
        version = state.get("version", 0)
        state.clear()
        state.update(new_state(conn, start))
        state["version"] = version
        if not empty:
            for key in CLIENTS:
                add_request(state, key)
        refresh(conn, state, True)
        run = state["run"]
    # A simulator outage must not prevent the local rehearsal from starting.
    simulator(f"/sim/scout/{run}/{start}", 200)


def check():
    global last_check
    with edit() as (conn, state):
        refresh(conn, state)
    last_check = time.monotonic()


async def monitor():
    while True:
        try:
            await asyncio.to_thread(check)
        except Exception as exc:
            print(f"Scout sync failed ({type(exc).__name__})", flush=True)
        await asyncio.sleep(0.4)


@asynccontextmanager
async def lifespan(app):
    if not enabled():
        raise RuntimeError("Requires the isolated Scout database")
    await asyncio.to_thread(reset, only_if_missing=True)
    task = asyncio.create_task(monitor())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
guest.add_guest_headers(app)
# Expose only the review pages used by this single-profile rehearsal.
app.get("/g/{token}")(guest.open_link)
app.get("/guest")(guest.guest_list)
app.get("/guest/items/{item_id}")(guest.guest_item)
app.include_router(erp_events.router)
app.mount("/static", StaticFiles(directory=HERE.parent / "web" / "static"), name="static")
app.mount("/assets", StaticFiles(directory=HERE / "assets"), name="assets")


@app.middleware("http")
async def local_only(request, call_next):
    if not enabled():
        return HTMLResponse("Demo disabled", 404)
    if REVIEW_HOST and request.url.hostname == REVIEW_HOST:
        request.state.guest_host = True
        if not (request.url.path.startswith(guest.GUEST_PATHS + ("/static/",)) and request.url.scheme == "https"):
            return HTMLResponse("Unavailable", 404)
    if request.method == "POST" and request.url.path.startswith("/scout"):
        if (request.headers.get("sec-fetch-site", "same-origin") != "same-origin" or
                request.headers.get("origin", str(request.base_url).rstrip("/")) != str(request.base_url).rstrip("/")):
            return HTMLResponse("Use the local desk", 403)
    return await call_next(request)


# Reject invalid hosts before the request gates. Apply no-store and log a route
# template even on an early refusal, never a raw URL, cookie or query string.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL + ([REVIEW_HOST] if REVIEW_HOST else []))


@app.middleware("http")
async def response_headers(request, call_next):
    response = await call_next(request)
    response.headers.update({"Cache-Control": "no-store", "X-Frame-Options":"DENY"})
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if getattr(request.state, "guest_host", False):
        # Each Set-Cookie field is separate, including deletion and receipt cookies.
        for i, (key, value) in enumerate(response.raw_headers):
            if key.lower() == b"set-cookie" and b"secure" not in (v.strip().lower() for v in value.split(b";")):
                response.raw_headers[i] = (key, value + b"; Secure")
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


add_access_log(app)


@app.post("/v1/shortlists/{shortlist_id}/approve")
async def submit_review(request: Request, shortlist_id: str):
    response = await review.decide(request, shortlist_id)
    if response.status_code in (201, 303):
        # The guest transaction has committed and released its link lock. Reconcile
        # under the recruiter's normal lock order before sending the confirmation.
        try:
            await run_in_threadpool(check)
        except Exception as exc:
            # A committed choice is final even during a transient monitor outage.
            print(f"Scout review sync deferred ({type(exc).__name__})", flush=True)
    return response


@app.get("/guest/receipt")
def receipt(request: Request):
    # A display flag only. It grants no access and this page contains no review data.
    if request.cookies.get("scout_submitted") != "1":
        raise HTTPException(404)
    return templates.TemplateResponse(request, "receipt.html", {})


def recruiter(request: Request):
    persona = auth.read_token(request.cookies.get(SESSION_COOKIE))
    if not persona:
        raise HTTPException(401)
    if persona != RECRUITER:
        raise HTTPException(403)
    return persona


@app.exception_handler(Conflict)
def conflict(request, exc):
    if request.headers.get("content-type", "").startswith("application/json"):
        return JSONResponse({"detail": str(exc)}, 409)
    target = "operator" if getattr(request.state, "operator", False) else "desk"
    return HTMLResponse(
        '<!doctype html><meta charset="utf-8"><title>Bench Scout · Review action</title>'
        '<link rel="stylesheet" href="/assets/desk.css"><main><h1>Review this action</h1>'
        f'<p>{escape(str(exc))}</p><a href="/scout/{target}">Return to the {target}</a></main>', 409
    )


@app.get("/healthz")
def health():
    return {"monitor":monitor_active(), "erp_simulator":simulator_up()}


def monitor_active():
    return bool(last_check and time.monotonic() - last_check < 3)


@app.get("/")
def home():
    return RedirectResponse("/scout")


@app.post("/scout/enter")
def enter(view: str = "operator"):
    dest = {"board":"/scout", "desk":"/scout/desk"}.get(view, "/scout/operator")
    response = RedirectResponse(dest, 303)
    response.set_cookie(SESSION_COOKIE, auth.issue_token(SEAT), path="/scout", httponly=True,
                        samesite="strict", max_age=auth.TOKEN_SECONDS)
    stage_cookie(response)
    return response


def stage_cookie(response):
    response.set_cookie(presentation.COOKIE, secrets.token_urlsafe(24), path="/scout", httponly=True,
                        samesite="strict", max_age=auth.TOKEN_SECONDS)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    if request.url.path.startswith("/scout/"):
        return JSONResponse({"detail": "Unsupported input. Check the selected fields."}, 422)
    return await request_validation_exception_handler(request, exc)


@app.post("/scout/preview")
def what_if(patch: decisions.Patch, persona=Depends(recruiter)):
    with tenant_tx(persona) as conn:
        state = read(conn)
    requests = decisions.active(state)
    return dict(**decisions.preview(requests, state["pool"], patch), version=state["version"],
                presets=decisions.presets(requests, state["pool"], patch.key))


@app.post("/scout/challenge")
def challenge(request: Request, command: presentation.Command, persona=Depends(recruiter)):
    with tenant_tx(persona) as conn:
        state = read(conn)
    return presentation.run(request, state, command)


@app.get("/scout/state")
def data(request: Request, persona=Depends(recruiter), since: int = 0):
    with tenant_tx(persona) as conn:
        state = read(conn)
        result = snapshot(state)
    result["presentation"] = presentation.screen(request, state)
    result["events"] = [e for e in result["events"] if e["seq"] > since]
    return {**result, "monitor":monitor_active()}


@app.get("/scout")
@app.get("/scout/desk")
@app.get("/scout/operator")
def show(request: Request):
    path = request.url.path
    persona = auth.read_token(request.cookies.get(SESSION_COOKIE))
    if persona != RECRUITER:
        view = "board" if path == "/scout" else path.split("/")[-1]
        return templates.TemplateResponse(request, "enter.html", {"view":view}, status_code=403 if persona else 401)
    if path == "/scout":
        response = templates.TemplateResponse(request, "board.html", {"skills": SKILLS})
        if not request.cookies.get(presentation.COOKIE):
            stage_cookie(response)
        return response
    with tenant_tx(persona) as conn:
        state = read(conn)
    response = templates.TemplateResponse(request, "desk.html", {"s":state,"d":snapshot(state),"clients":CLIENTS,
                                                              "operator":path.endswith("/operator"), "skills":SKILLS, "levels":LEVELS,
                                                              "privacy":PRIVACY, "remote":bool(REVIEW_HOST), "monitor":monitor_active()})
    if not request.cookies.get(presentation.COOKIE):
        stage_cookie(response)
    return response


def release(expected_run):
    with tenant_tx(RECRUITER) as conn:
        s = read(conn)
    run = s["run"]
    workflow.required(run == expected_run)
    if not simulator(f"/sim/scout/{run}/{s['start']}", 200) or not simulator(
            f"/sim/bench-erp/engineers/SCOUT-{run}-D/roll-off", 303):
        raise Conflict("Simulator unreachable. Retry release or use the labelled local input.")
    with edit() as (conn, state):
        if state["run"] == run and not state.get("requested"):
            state["requested"] = True
            event(state, "Roll-off requested", "Release requested for Engineer D", source="Operator", status="Requested")


@app.post("/scout/action/{action}")
async def action(request: Request, action: str, key: str = "", persona=Depends(recruiter)):
    form = await request.form()
    request.state.operator = form.get("operator") == "1"
    try:
        return await run_in_threadpool(perform, request, action, key, persona, form)
    except (shortlists.NotFound, shortlists.Refused, placements.NeedsAcknowledgement,
            screening.NeedsBandJustification, shortlists.NeedsShortlistAcknowledgements):
        raise Conflict("The profile is no longer shareable. Check the bench and review again.") from None


def perform(request, action, key, persona, form):
    token = None
    if action in ("empty", "reset"):
        reset(action == "empty", expected_run=form.get("run",""))
    elif action == "release":
        release(form.get("run"))
    else:
        with edit(persona) as (conn, state):
            refresh(conn, state)
            workflow.required(state["run"] == form.get("run"))
            if action == "add" and key in CLIENTS:
                add_request(state, key)
            elif action == "create" and key in CLIENTS:
                original = form.get("original", "").strip()
                thread = form.get("thread", "").strip()
                workflow.required(0 < len(original) <= 1200 and 0 < len(thread) <= 120, "Enter a demo message and a conversation reference.")
                add_request(state, key, "Recruiter", original=original, thread=thread, **workflow.constraints(form))
            elif action == "recheck":
                event(state, "Manual check", "Bench rechecked", source="Recruiter")
            else:
                token = workflow.apply(conn, state, action, key, form)
            refresh(conn, state, True, already_checked=True)
    if token:
        proposal = workflow.get_request(state, key)["proposal"]
        return templates.TemplateResponse(request, "handoff.html", {
            "link":f"{REVIEW_ORIGIN}/g/{token}", "client":CLIENTS[key],
            "remote":bool(REVIEW_HOST), "proposal":proposal,
        })
    return RedirectResponse("/scout/operator" if form.get("operator") else "/scout/desk", 303)


@app.post("/scout/requirements/preview")
def propose(request: Request, proposal: requirements.Proposal, persona=Depends(recruiter)):
    with tenant_tx(persona) as conn:
        state = read(conn)
    return requirements.prepare(request, state, proposal)


@app.post("/scout/requirements/discard")
def dismiss(request: Request, ref: requirements.Reference, persona=Depends(recruiter)):
    with tenant_tx(persona) as conn:
        state = read(conn)
    return requirements.discard(request, state, ref)


@app.post("/scout/requirements/confirm")
def confirm(request: Request, ref: requirements.Confirmation, persona=Depends(recruiter)):
    return requirements.confirm(request, persona, ref)
