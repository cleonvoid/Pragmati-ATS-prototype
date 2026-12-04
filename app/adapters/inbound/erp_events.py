"""Inbound adapter: `POST /v1/erp/events`, where a client's ERP tells the ATS that an engineer rolled off (SPEC-03 FR-03-03).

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
from app.core import availability
from app.core.events import EXTERNAL_REF_PATTERN
from app.db.session import integration_tx

router = APIRouter(tags=["erp events"])

EVENT_TYPE = "engineer.rolled_off"


@router.post(
    "/v1/erp/events",
    status_code=202,
    summary="A signed roll-off event from the Bench ERP: 202 at once, the work is done after the reply",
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

    event, bad_fields = read_event(request.headers.get("idempotency-key", ""), body)
    if bad_fields:
        return JSONResponse({"error": "invalid_event", "fields": bad_fields}, status_code=422)

    payload = {"source": source, "external_ref": event["erp_id"], "release_date": event["release_date"]}
    outcome = await run_in_threadpool(receive_release, tenant_id, event["key"], payload)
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


def read_event(key: str, body: bytes) -> tuple[dict, list[str]]:
    """(the event, []) if the signed body and key are a valid roll-off, else ({}, the names of the fields that are not)."""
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
    erp_id = data.get("erp_id")
    release = data.get("release_date")
    if data.get("type") != EVENT_TYPE:
        bad.append("type")
    if not isinstance(erp_id, str) or not EXTERNAL_REF_PATTERN.fullmatch(erp_id):  # "ERP-ENG-111": an id, never free text
        bad.append("erp_id")
    try:
        release = date.fromisoformat(release).isoformat()
    except (TypeError, ValueError):
        bad.append("release_date")
    return ({"key": key, "erp_id": erp_id, "release_date": release} if not bad else {}), bad


def receive_release(tenant_id: str, key: str, payload: dict) -> str:
    """One short transaction in the tenant's context. Returns "accepted", "duplicate", "requeued" or "mismatch"."""
    with integration_tx(tenant_id) as conn:
        return availability.receive(conn, f"erp-event:{key}", payload)
