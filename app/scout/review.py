"""Scout guest reviews close after one decision. The normal ATS allows revisions."""

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse

from app.core import shortlists
from app.web import guest, guest_auth


async def decide(request: Request, shortlist_id: str):
    """Keep the standard ATS form and API contract, with a one-decision rule for Scout."""
    token = request.cookies.get(guest.GUEST_COOKIE) or guest._bearer(request)
    if not token:
        return guest._error(request, 401)
    if guest_auth.verify(token) is None:
        return guest._error(request, 404)
    is_json = request.headers.get("content-type", "").partition(";")[0].strip() == "application/json"
    try:
        body = await request.json() if is_json else dict(await request.form())
        if not isinstance(body, dict) or not isinstance(body.get("item_id"), str):
            raise ValueError
        comment = shortlists.check_decision(body.get("decision"), body.get("reason"), body.get("comment"))
    except ValueError:
        return guest._error(request, 422)

    def record(conn, tenant_id, link_id):
        # _as_guest has checked the signed link and locked its row for this transaction.
        # Concurrent writers wait here and see the committed decision before inserting.
        sid = shortlists.guest_shortlist_id(conn)
        if shortlist_id != guest_auth.ref(link_id, sid):
            return guest._error(request, 404)
        item = guest._find(conn, link_id, body["item_id"])
        if item is None:
            return guest._error(request, 404)
        if item["decision"] is not None:
            return guest._error(request, 410)
        decision_id = shortlists.record_decision(conn, sid, item["item_id"], decision=body["decision"],
                                                 reason=body["reason"], comment=comment)
        if decision_id is None:
            return guest._error(request, 404)
        if is_json:
            response = JSONResponse({"decision_id": decision_id}, status_code=201)
        else:
            response = RedirectResponse("/guest/receipt", 303)
            response.set_cookie("scout_submitted", "1", max_age=3600, httponly=True,
                                samesite="lax", path="/guest/receipt", secure=request.url.scheme == "https")
        if request.cookies.get(guest.GUEST_COOKIE):
            response.delete_cookie(guest.GUEST_COOKIE, path="/", httponly=True, samesite="lax")
        return response

    return await run_in_threadpool(guest._as_guest, request, token, record)
