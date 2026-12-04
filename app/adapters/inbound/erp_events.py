"""Inbound adapter: `POST /v1/erp/events`, where a client's ERP tells the ATS that an engineer rolled off (SPEC-03 FR-03-03).

No JWT: the signature is the auth. C-03-002 publishes the contract (a 501 stub); C-03-004 builds it.
"""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter(tags=["erp events"])


@router.post(
    "/v1/erp/events",
    status_code=202,
    summary="A signed roll-off event from the Bench ERP: 202 at once, the work is done after the reply",
    responses={
        202: {"description": '{"status": "accepted"} or {"status": "duplicate"} (an event id already received)'},
        401: {"description": '{"error": "bad_signature"} (missing headers, or no tenant\'s secret verifies) or {"error": "clock_skew"} (> 300 s)'},
        422: {"description": '{"error": "invalid_event", "fields": [...]}: signed, but the body or key is not a valid roll-off (no values echoed)'},
    },
)
def erp_event():
    return JSONResponse({"error": "not_built"}, status_code=501)
