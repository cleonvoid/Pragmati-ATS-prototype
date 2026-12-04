"""PeopleCore simulator: Carbon Bank's core HR system (SPEC-02 API contract).
C-02-002: every route is a 501 stub; C-02-004 builds them.

Two audiences. The page and the lock toggle are for a person: a dev JWT cookie (any persona, verified with the shared
DEV_JWT_SECRET). The /api routes are for the ATS adapters: `Authorization: Bearer PEOPLECORE_API_KEY`.
Error bodies hold a code, never the values sent (no national ID, no name).
"""

from typing import Annotated

from fastapi import APIRouter, Form, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

router = APIRouter(prefix="/sim/peoplecore", tags=["PeopleCore simulator"])
BUILT_IN = {501: {"description": "Not built yet (C-02-004)"}}
KEY_401 = {401: {"description": "No or wrong Bearer key"}}


def not_built():
    raise HTTPException(status_code=501, detail="not built yet (C-02-004)")


class DirectoryCheck(BaseModel):
    national_id: str
    branch_code: str
    hire_ref: str


class HandoffHire(BaseModel):
    hire_ref: str
    national_id: str
    full_name: str
    branch_code: str
    start_date: str


@router.get(
    "",
    response_class=HTMLResponse,
    summary="Page: payroll-lock window and state, the lock toggle, received hires (IDs masked, no names)",
    responses={200: {"description": "Page"}, 401: {"description": "No valid persona cookie"}, **BUILT_IN},
)
def page():
    not_built()


@router.post(
    "/lock",
    status_code=303,
    summary="Set the lock mode for the demo: auto (the 23rd 00:00 to the 25th 00:00 ICT), on or off",
    responses={
        303: {"description": "Back to the page"},
        401: {"description": "No valid persona cookie"},
        422: {"description": "mode is not auto, on or off"},
        **BUILT_IN,
    },
)
def set_lock(mode: Annotated[str, Form(description="auto, on or off")] = ""):
    not_built()


@router.get(
    "/api/lock",
    summary="Lock state now, or at the instant `at` (read-only; simulator only, no adapter sends `at`)",
    responses={
        200: {"description": '{"locked", "mode", "window_start", "window_end"}'},
        **KEY_401,
        422: {"description": "`at` is not ISO 8601 with an offset"},
        **BUILT_IN,
    },
)
def api_lock(
    authorization: Annotated[str | None, Header()] = None,
    at: Annotated[str | None, Query(description="ISO 8601 with offset; default now")] = None,
):
    not_built()


@router.post(
    "/api/directory/check",
    summary="Directory read: is the branch known, is the national ID on another worker? Works while locked",
    responses={
        200: {"description": '{"branch_known": bool, "national_id_taken": bool}; taken is false when the record\'s hire_ref is this hire'},
        **KEY_401,
        **BUILT_IN,
    },
)
def api_directory_check(body: DirectoryCheck, authorization: Annotated[str | None, Header()] = None):
    not_built()


@router.post(
    "/api/hires",
    status_code=201,
    summary="Hand-off write: one record per hire_ref (idempotent); refused with 423 while the payroll lock is on",
    responses={
        201: {"description": "Created"},
        200: {"description": "Same hire_ref again: already received, still one record"},
        **KEY_401,
        409: {"description": "National ID is on another worker"},
        422: {"description": "Bad fields"},
        423: {"description": "Payroll lock is on: writes are held, reads still work"},
        **BUILT_IN,
    },
)
def api_hires(
    body: HandoffHire,
    authorization: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    not_built()
