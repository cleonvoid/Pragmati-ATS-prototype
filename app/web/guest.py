"""The guest's routes (row 09, SPEC-09 FR-09-04, 06, 07, 11, 12, 15): what a reviewer's browser sees, and nothing else.

Every request: the token (the guest cookie, or a Bearer header on the decision API) is verified before any database work
(a bad one is a 404 with no query and no event); then a guest transaction (DB role pragmati_guest) runs check_link,
whose refusals are 404, 410 (the cookie is cleared) or 429. The route returns after that transaction commits, so a
refusal's event is kept. Internal routes never read the guest cookie, and these routes never read the persona cookie.

No FastAPI validation on these routes: path parameters are plain strings and bodies are read by hand, because FastAPI's
own 422 body echoes the input. Every error is one of the fixed pages below; none names the check that failed or shows
the token. No htmx: plain forms and 303s, so htmx 4's error swapping never applies.
"""

import json

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool


from app import settings
from app.config.tenants import interview_ui, masking_profile, ui_theme
from app.core import interviews, masking, shortlists
from app.core.events import DECISION_REASONS, INTERVIEW_RECOMMENDATIONS
from app.db.session import guest_tx
from app.web import guest_auth
from app.web.routes import templates

router = APIRouter()
GUEST_COOKIE = "pragmati_guest"
GUEST_PATHS = ("/g/", "/guest", "/v1/shortlists/")
GUEST_HEADERS = {
    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow",
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
}
ERRORS = {  # the only texts an error shows
    401: "Open the review link you were sent.",
    404: "This link isn't valid",
    409: "That slot is no longer available. Refresh the page and pick another slot.",
    410: "This link has expired or was withdrawn. Ask the person who sent it for a new one.",
    422: "Check the form: pick valid options; a comment can be at most 500 characters.",
    429: "Too many requests on this link. Try again in a few minutes.",
    500: "Something went wrong. Try again in a moment.",
}
REFUSED = {"missing": 404, "mismatch": 404, "gone": 410, "throttled": 429}


def add_guest_headers(app: FastAPI) -> None:
    """The five headers on every guest response, errors included (FR-09-11). An exception becomes the fixed 500 page
    here, with the headers; only its type is logged, never the request's path (it can hold the token)."""
    @app.middleware("http")
    async def guest_headers(request: Request, call_next):
        if not request.url.path.startswith(GUEST_PATHS):
            return await call_next(request)
        try:
            response = await call_next(request)
        except Exception as exc:
            print(f"guest route error: {type(exc).__name__}", flush=True)
            response = _error(request, 500)
        response.headers.update(GUEST_HEADERS)
        return response


def _error(request: Request, status: int) -> Response:
    response = templates.TemplateResponse(
        request, "guest_error.html", {"message": ERRORS[status], "theme": ui_theme(None)}, status_code=status
    )
    if status == 410:
        response.delete_cookie(GUEST_COOKIE, path="/")
    return response


def _guest_chrome(conn, tenant_id: str) -> dict:
    """Tenant-driven white-label theme and SQL-computed compliance strip metadata (row 19, FR-19-07, 08, 09)."""
    theme = ui_theme(tenant_id)
    meta = shortlists.guest_link_meta(conn)
    profile = masking_profile(tenant_id)
    masked = ["Legal Name", "Email", "Phone"]
    if profile.get("salary"):
        masked.append("Compensation")
    if profile.get("employers"):
        masked.append("Employers")
    masked_summary = ", ".join(masked[:-1]) + f" & {masked[-1]} Masked"
    return {
        "theme": theme,
        "compliance": {
            "expiry": f"Expires in {meta['hours']}h {meta['minutes']}m",
            "masked_summary": masked_summary,
        },
    }


def _bearer(request: Request) -> str | None:
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    return value.strip() or None if scheme.lower() == "bearer" else None


def _as_guest(request: Request, token: str | None, work):
    """Verify the token, then run check_link and, if it says ok, work(conn, tenant_id, link_id) in one guest transaction."""
    if not token:
        return _error(request, 401)
    found = guest_auth.verify(token)
    if found is None:
        return _error(request, 404)  # before any database connection: a forged token has no tenant, so no event
    tenant_id, link_id = found
    with guest_tx(tenant_id, link_id) as conn:
        outcome = shortlists.check_link(conn, guest_auth.sha256(token))
        response = work(conn, tenant_id, link_id) if outcome == "ok" else None
    return response if outcome == "ok" else _error(request, REFUSED[outcome])


def _items(conn, link_id: str) -> list[dict]:
    """The link's items as the guest sees them: number, ref (the item's id as this link names it), latest decision. Never
    the item, shortlist or candidate id."""
    return [{"number": i["number"], "ref": guest_auth.ref(link_id, i["item_id"]), "item_id": i["item_id"],
             "decision": i["decision"], "reason": i["reason"]} for i in shortlists.guest_items(conn)]


def _find(conn, link_id: str, ref) -> dict | None:
    return next((i for i in _items(conn, link_id) if i["ref"] == ref), None)


@router.get("/g/{token}", include_in_schema=False)
def open_link(request: Request, token: str):
    def work(conn, tenant_id, link_id):
        response = RedirectResponse("/guest", status_code=303)
        response.set_cookie(GUEST_COOKIE, token, max_age=shortlists.open_link(conn), httponly=True, samesite="lax", path="/",
                            secure=settings.is_prod())  # the token itself: HTTPS only on the hosted demo (FIX-05)
        return response

    return _as_guest(request, token, work)


@router.get("/guest", include_in_schema=False)
def guest_list(request: Request):
    return _as_guest(
        request,
        request.cookies.get(GUEST_COOKIE),
        lambda conn, tenant_id, link_id: templates.TemplateResponse(
            request, "guest_list.html", {"items": _items(conn, link_id), **_guest_chrome(conn, tenant_id)}
        ),
    )


@router.get("/guest/items/{item_id}", include_in_schema=False)
def guest_item(request: Request, item_id: str, tz: str = ""):  # item_id is the link's ref for the item (guest_auth.ref)
    def work(conn, tenant_id, link_id):
        item = _find(conn, link_id, item_id)
        result = item and shortlists.guest_item(conn, item["item_id"], profile=masking_profile(tenant_id))
        if result is None:
            return _error(request, 404)
        default_tz = interview_ui(tenant_id)["default_timezone"]
        try:
            chosen_tz = interviews.parse_tz(tz, fallback=default_tz).key
        except interviews.InvalidInput:
            chosen_tz = default_tz
        item_interviews = interviews.guest_interviews_for_item(conn, item["item_id"], tz_name=chosen_tz)
        for iv in item_interviews:  # FIX-16: the page names interviews and slots by this link's ref, never by id
            iv["id"] = guest_auth.ref(link_id, iv["id"])
            for slot in iv["slots"]:
                slot["id"] = guest_auth.ref(link_id, slot["id"])
        return templates.TemplateResponse(request, "guest_item.html", {
            "result": result, "masked": isinstance(result, masking.Masked), "item_ref": item_id, "number": item["number"],
            "shortlist_ref": guest_auth.ref(link_id, shortlists.guest_shortlist_id(conn)), "reasons": DECISION_REASONS,
            "interviews": item_interviews, "tz": chosen_tz, "timezones": interviews.COMMON_TIMEZONES,
            "recommendations": interviews.RECOMMENDATION_LABELS, **_guest_chrome(conn, tenant_id)})

    return _as_guest(request, request.cookies.get(GUEST_COOKIE), work)


def _guest_item_interview(conn, link_id: str, item_ref: str) -> tuple[dict, str] | None:
    item = _find(conn, link_id, item_ref)
    if item is None:
        return None
    row = conn.execute(
        "select id::text from interviews where shortlist_item_id = %s order by created_at desc limit 1",
        (item["item_id"],),
    ).fetchone()
    return (item, row[0]) if row else None


@router.post("/guest/items/{item_id}/slots/{slot_id}/pick", include_in_schema=False)
async def guest_pick_slot(request: Request, item_id: str, slot_id: str):
    token = request.cookies.get(GUEST_COOKIE)
    form = dict(await request.form())
    tz = str(form.get("tz") or "").strip()

    def work(conn, tenant_id, link_id):
        found = _guest_item_interview(conn, link_id, item_id)
        if found is None:
            return _error(request, 404)
        _, interview_id = found
        slot = next((s for (s,) in conn.execute("select id::text from interview_slots where interview_id = %s",
                                                (interview_id,)) if guest_auth.ref(link_id, s) == slot_id), None)
        if slot is None:  # FIX-16: slot_id is the link's ref for the slot; a raw id matches nothing
            return _error(request, 404)
        try:
            interviews.pick_slot(conn, tenant_id=tenant_id, interview_id=interview_id, slot_id=slot, actor="guest")
        except interviews.InterviewNotFound:
            return _error(request, 404)
        except interviews.SlotConflict:
            return _error(request, 409)
        suffix = f"?tz={tz}" if tz else ""
        return RedirectResponse(f"/guest/items/{item_id}{suffix}", status_code=303)

    return await run_in_threadpool(_as_guest, request, token, work)


@router.post("/guest/items/{item_id}/reschedule", include_in_schema=False)
async def guest_reschedule(request: Request, item_id: str):
    token = request.cookies.get(GUEST_COOKIE)
    form = dict(await request.form())
    tz = str(form.get("tz") or "").strip()

    def work(conn, tenant_id, link_id):
        found = _guest_item_interview(conn, link_id, item_id)
        if found is None:
            return _error(request, 404)
        _, interview_id = found
        try:
            interviews.reschedule(conn, tenant_id=tenant_id, interview_id=interview_id,
                                  reason_code="client_rescheduled", actor="guest")
        except interviews.InterviewNotFound:
            return _error(request, 404)
        except interviews.InvalidState:
            return _error(request, 409)
        suffix = f"?tz={tz}" if tz else ""
        return RedirectResponse(f"/guest/items/{item_id}{suffix}", status_code=303)

    return await run_in_threadpool(_as_guest, request, token, work)


@router.post("/guest/items/{item_id}/feedback", include_in_schema=False)
async def guest_feedback(request: Request, item_id: str):
    token = request.cookies.get(GUEST_COOKIE)
    form = dict(await request.form())
    tz = str(form.get("tz") or "").strip()

    def work(conn, tenant_id, link_id):
        found = _guest_item_interview(conn, link_id, item_id)
        if found is None:
            return _error(request, 404)
        _, interview_id = found
        pod_id = conn.execute("select current_setting('app.pod_id', true)").fetchone()[0]
        try:
            interviews.submit_client_feedback(
                conn, tenant_id=tenant_id, pod_id=pod_id, interview_id=interview_id, link_id=link_id,
                role_fit=form.get("role_fit"), problem_solving=form.get("problem_solving"),
                communication=form.get("communication"), recommendation=str(form.get("recommendation") or ""),
                comment=str(form.get("comment") or ""),
            )
        except interviews.InterviewNotFound:
            return _error(request, 404)
        except interviews.InvalidInput:
            return _error(request, 422)
        suffix = f"?tz={tz}" if tz else ""
        return RedirectResponse(f"/guest/items/{item_id}{suffix}", status_code=303)

    return await run_in_threadpool(_as_guest, request, token, work)


@router.post("/v1/shortlists/{shortlist_id}/approve", include_in_schema=False)
async def approve(request: Request, shortlist_id: str):
    """One decision (FR-09-07): form → 303 back to the item, JSON → 201 {"decision_id"}. Cookie or Bearer. The path's id
    and the body's item_id are the link's refs (guest_auth.ref), never the internal ids."""
    token = request.cookies.get(GUEST_COOKIE) or _bearer(request)
    if not token:
        return _error(request, 401)
    if guest_auth.verify(token) is None:
        return _error(request, 404)
    is_json = request.headers.get("content-type", "").split(";")[0].strip() == "application/json"
    try:
        body = json.loads(await request.body()) if is_json else dict(await request.form())
        if not isinstance(body, dict):
            raise ValueError("body must be an object")
        item_id = body.get("item_id")
        comment = shortlists.check_decision(body.get("decision"), body.get("reason"), body.get("comment"))
        if not isinstance(item_id, str):
            raise ValueError("item_id must be text")
    except ValueError:  # json.JSONDecodeError is a ValueError too
        return _error(request, 422)

    def work(conn, tenant_id, link_id):
        internal_sid = shortlists.guest_shortlist_id(conn)
        item = _find(conn, link_id, item_id) if shortlist_id == guest_auth.ref(link_id, internal_sid) else None
        decision_id = item and shortlists.record_decision(conn, internal_sid, item["item_id"], decision=body["decision"],
                                                          reason=body["reason"], comment=comment)
        if decision_id is None:
            return _error(request, 404)
        if is_json:
            return JSONResponse({"decision_id": decision_id}, status_code=201)
        return RedirectResponse(f"/guest/items/{item_id}", status_code=303)

    # async (it reads the body), so the blocking guest transaction runs in the threadpool: waiting on the link row lock
    # must never stall the event loop, and with it every other request (found by proof_09's revoke race).
    return await run_in_threadpool(_as_guest, request, token, work)
