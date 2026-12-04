"""The Bench ERP simulator (SPEC-03 FR-03-01, 02, 12): Silico's Bench-Allocation ERP, on the `sims` service.

It sends signed roll-off events to the ATS and receives signed placements from it. It has its OWN HMAC code (SPEC-03): a
bug in the ATS's signing can't pass by agreeing with itself. C-03-002 publishes the routes (501 stubs); C-03-003 builds them.
"""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/sim/bench-erp", tags=["Bench ERP simulator"])


@router.get("", summary="Page: engineers (no names), Roll off / Resend, the fail toggle, received placements (no pods)")
def page():
    return JSONResponse({"error": "not_built"}, status_code=501)


@router.post("/engineers/{erp_id}/roll-off", summary="Roll off (or Resend): send a signed engineer.rolled_off event to the ATS")
def roll_off(erp_id: str):
    return JSONResponse({"error": "not_built"}, status_code=501)


@router.post("/fail-next", summary="Fail the next 3 placement calls with 503 (mode=on), or clear it (mode=off)")
def fail_next():
    return JSONResponse({"error": "not_built"}, status_code=501)


@router.post("/api/placements", summary="A signed placement from the ATS: 201, 200 (repeat), 401, 409, 422 or 503")
def api_placements():
    return JSONResponse({"error": "not_built"}, status_code=501)
