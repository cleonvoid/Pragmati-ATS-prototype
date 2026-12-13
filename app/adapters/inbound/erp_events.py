"""Inbound adapter: `POST /v1/erp/events`, where a client's ERP tells the ATS that an engineer rolled off (SPEC-03 FR-03-03)
or that it opened a seat in a pod (row 10, SPEC-10 FR-10-09). The body's `type` picks which.

No JWT: the signature is the auth. The route does only what must happen before the reply (Week 2 risk R6, under 500 ms):
read the raw bytes, verify the signature, check the body, put one row in the outbox, answer 202. The worker does the rest
(`app/core/availability.py`). Error bodies hold a code and field names, never a value that was sent.
"""

import json
import uuid
from datetime import date

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app import settings
from app.adapters import signing
from app.config import tenants as tenant_config
from app.core import availability, requisitions
from app.core.events import EXTERNAL_REF_PATTERN, SEAT_REF_PATTERN
from app.db.session import integration_tx

router = APIRouter(tags=["erp events"])

EVENT_TYPE = "engineer.rolled_off"
SEAT_TYPE = "seat.opened"


@router.post(
    "/v1/erp/events",
    status_code=202,
    summary="A signed roll-off or seat event from the Bench ERP: 202 at once, the work is done after the reply",
    responses={
        202: {"description": '{"status": "accepted"}; {"status": "duplicate"} (an event id already received, and not dead); '
                                 'or {"status": "requeued"} (a Resend of an event whose work had failed for good: it runs again)'},
        401: {"description": '{"error": "bad_signature"} (missing headers, or no tenant\'s secret verifies) or {"error": "clock_skew"} (> 300 s)'},
        409: {"description": '{"error": "event_mismatch"}: a Resend of a failed event id, with a different body than the first time'},
        422: {"description": '{"error": "invalid_event", "fields": [...]}: signed, but the body or key is not a valid roll-off (no values echoed)'},
    },
)
async def erp_event(request: Request):
    body = await request.body()  # the raw bytes: the signature covers exactly these

    tenant_id, source, failure = find_tenant(request.headers, body)
    if tenant_id is None:
        return JSONResponse({"error": failure}, status_code=401)

    event, bad_fields = read_event(request.headers.get("idempotency-key", ""), body, tenant_config.TENANTS[tenant_id]["pods"])
    if bad_fields:
        return JSONResponse({"error": "invalid_event", "fields": bad_fields}, status_code=422)

    if event["type"] == SEAT_TYPE:
        payload = {k: event[k] for k in ("seat_id", "pod_id", "title", "headcount")}
        outcome = await run_in_threadpool(receive, requisitions.receive_seat, tenant_id, event["key"], payload)
    else:
        payload = {"source": source, "external_ref": event["erp_id"], "release_date": event["release_date"]}
        outcome = await run_in_threadpool(receive, availability.receive, tenant_id, event["key"], payload)
    if outcome == availability.MISMATCH:
        return JSONResponse({"error": "event_mismatch"}, status_code=409)
    return JSONResponse({"status": outcome}, status_code=202)


def find_tenant(headers, body: bytes) -> tuple[str | None, str | None, str | None]:
    """(tenant_id, availability_source, None) for the tenant whose secret signed this request, else (None, None, code).
    Only tenants that receive roll-off events are tried (tenants.py); a secret that isn't set never matches."""
    failure = signing.BAD_SIGNATURE
    for tenant_id, source, secret_env in tenant_config.erp_event_tenants():
        secret = settings.secret(secret_env)
        if secret is None:
            continue
        code = signing.verify(secret, headers, body)
        if code is None:
            return tenant_id, source, None
        if code == signing.CLOCK_SKEW:
            failure = code
    return None, None, failure


def read_event(key: str, body: bytes, pods: list[str]) -> tuple[dict, list[str]]:
    """(the event, []) if the signed body and key are a valid event of a known type, else ({}, the names of the fields
    that are not). `pods` are the signing tenant's: a seat for any other pod is refused here, so the worker never sees it."""
    bad: list[str] = []
    try:
        key = str(uuid.UUID(key))
    except ValueError:
        key = ""
        bad.append("idempotency_key")
    try:
        data = json.loads(body)
    except ValueError:
        return {}, bad + ["body"]
    if not isinstance(data, dict):
        return {}, bad + ["body"]
    kind = data.get("type")
    if kind == SEAT_TYPE:
        event = read_seat(data, pods, bad)
    elif kind == EVENT_TYPE:
        event = read_rolloff(data, bad)
    else:
        bad.append("type")
        event = {}
    return ({"key": key, "type": kind, **event} if not bad else {}), bad


def read_rolloff(data: dict, bad: list[str]) -> dict:
    erp_id = data.get("erp_id")
    release = data.get("release_date")
    if not isinstance(erp_id, str) or not EXTERNAL_REF_PATTERN.fullmatch(erp_id):  # "ERP-ENG-111": an id, never free text
        bad.append("erp_id")
    try:
        release = date.fromisoformat(release).isoformat()
    except (TypeError, ValueError):
        bad.append("release_date")
    return {"erp_id": erp_id, "release_date": release}


def read_seat(data: dict, pods: list[str], bad: list[str]) -> dict:
    seat_id, pod_id, title, headcount = (data.get(k) for k in ("seat_id", "pod_id", "title", "headcount"))
    if not isinstance(seat_id, str) or not SEAT_REF_PATTERN.fullmatch(seat_id):
        bad.append("seat_id")
    if pod_id not in pods:
        bad.append("pod_id")
    if not requisitions.title_ok(title):
        bad.append("title")
    if not requisitions.headcount_ok(headcount):
        bad.append("headcount")
    return {"seat_id": seat_id, "pod_id": pod_id, "title": title.strip() if isinstance(title, str) else title,
            "headcount": headcount}


def receive(core_receive, tenant_id: str, key: str, payload: dict) -> str:
    """One short transaction in the tenant's context. Returns "accepted", "duplicate", "requeued" or "mismatch"."""
    with integration_tx(tenant_id) as conn:
        return core_receive(conn, f"erp-event:{key}", payload)
