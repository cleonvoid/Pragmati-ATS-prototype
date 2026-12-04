"""PeopleCore + VN-PaySync simulator: Carbon Bank's core HR system and its monthly payroll lock (SPEC-02).

Two audiences. The page and the lock toggle are for a person: a dev JWT cookie (any persona, verified with the shared
DEV_JWT_SECRET). The /api routes are for the ATS adapters: `Authorization: Bearer PEOPLECORE_API_KEY`.

It connects to Postgres only as `sim_role`, which can touch only sim_* tables. The ATS reaches it over HTTP.
Error bodies hold a code, never the values sent (no national ID, no name).
"""

import hmac
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Form, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from psycopg import errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from app import settings
from app.web.auth import COOKIE_NAME, read_token

router = APIRouter(prefix="/sim/peoplecore", tags=["PeopleCore simulator"])
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

ICT = timezone(timedelta(hours=7))  # Vietnam has no daylight saving, so a fixed +7 is exact
LOCK_DAY = 23
LOCK_HOURS = 48
MODES = ("auto", "on", "off")
KEY_401 = {401: {"description": "No or wrong Bearer key"}}


# The payroll lock ---------------------------------------------------------------------


@dataclass(frozen=True)
class LockState:
    locked: bool
    mode: str
    window_start: datetime  # the window now in force, or the next one when not locked
    window_end: datetime


def lock_window(now: datetime) -> tuple[datetime, datetime]:
    """The 48 h window (23rd 00:00 ICT → 25th 00:00 ICT) that contains `now`, or else the next one."""
    local = now.astimezone(ICT)
    start = datetime(local.year, local.month, LOCK_DAY, tzinfo=ICT)
    if local >= start + timedelta(hours=LOCK_HOURS):  # this month's window is over: take next month's
        year, month = (local.year + 1, 1) if local.month == 12 else (local.year, local.month + 1)
        start = datetime(year, month, LOCK_DAY, tzinfo=ICT)
    return start, start + timedelta(hours=LOCK_HOURS)


def lock_state(now: datetime, override: str) -> LockState:
    """Pure: is payroll locked at `now`? `on` and `off` override the monthly window; `auto` follows it."""
    start, end = lock_window(now)
    if override == "on":
        locked = True
    elif override == "off":
        locked = False
    else:
        locked = start <= now < end
    return LockState(locked, override if override in MODES else "auto", start, end)


def state_json(state: LockState) -> dict:
    return {
        "locked": state.locked,
        "mode": state.mode,
        "window_start": state.window_start.isoformat(),
        "window_end": state.window_end.isoformat(),
    }


# Database (sim_role) ------------------------------------------------------------------


def connect() -> psycopg.Connection:
    return psycopg.connect(settings.sim_dsn())


def read_override(conn) -> str:
    row = conn.execute("select value from sim_settings where key = 'payroll_lock_override'").fetchone()
    return row[0] if row and row[0] in MODES else "auto"


def known_branches(conn) -> set[str]:
    row = conn.execute("select value from sim_settings where key = 'peoplecore_branches'").fetchone()
    return set(row[0]) if row else set()


def mask(national_id: str) -> str:
    """•••••••••925: the page never shows a whole national ID."""
    return "•" * max(len(national_id) - 3, 0) + national_id[-3:]


# Who may call -------------------------------------------------------------------------


def require_key(authorization: Annotated[str | None, Header()] = None) -> None:
    """The adapters' bearer key. Compared in constant time."""
    expected = f"Bearer {settings.peoplecore_api_key()}"
    if not authorization or not hmac.compare_digest(authorization.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="unauthorized")


def require_persona(request: Request) -> None:
    """Any persona will do: this is the outside system's own page, so the JWT only proves someone picked a persona."""
    if read_token(request.cookies.get(COOKIE_NAME)) is None:
        raise HTTPException(status_code=401, detail="pick a persona on the ATS (localhost:8000) first")


# The page and the toggle --------------------------------------------------------------


@router.get(
    "",
    response_class=HTMLResponse,
    summary="Page: payroll-lock window and state, the lock toggle, received hires (IDs masked, no names)",
    responses={200: {"description": "Page"}, 401: {"description": "No valid persona cookie"}},
    dependencies=[Depends(require_persona)],
)
def page(request: Request):
    now = datetime.now(ICT)
    with connect() as conn:
        state = lock_state(now, read_override(conn))
        rows = conn.execute(
            "select national_id, branch_code, received_at from sim_peoplecore_workers "
            "where hire_ref is not null order by received_at desc limit 20"
        ).fetchall()
    received = [{"national_id": mask(r[0]), "branch_code": r[1], "received_at": r[2].astimezone(ICT)} for r in rows]
    return templates.TemplateResponse(request, "sim_peoplecore.html", {"state": state, "now": now, "received": received, "modes": MODES})


@router.post(
    "/lock",
    status_code=303,
    summary="Set the lock mode for the demo: auto (the 23rd 00:00 to the 25th 00:00 ICT), on or off",
    responses={
        303: {"description": "Back to the page"},
        401: {"description": "No valid persona cookie"},
        422: {"description": "mode is not auto, on or off"},
    },
    dependencies=[Depends(require_persona)],
)
def set_lock(mode: Annotated[str, Form(description="auto, on or off")] = ""):
    if mode not in MODES:
        raise HTTPException(status_code=422, detail="mode must be auto, on or off")
    with connect() as conn:
        conn.execute(
            "insert into sim_settings (key, value) values ('payroll_lock_override', %s) "
            "on conflict (key) do update set value = excluded.value",
            (Jsonb(mode),),
        )
    return RedirectResponse("/sim/peoplecore", status_code=303)


# The API the adapters call ------------------------------------------------------------


@router.get(
    "/api/lock",
    summary="Lock state now, or at the instant `at` (read-only; simulator only, no adapter sends `at`)",
    responses={
        200: {"description": '{"locked", "mode", "window_start", "window_end"}'},
        **KEY_401,
        422: {"description": "`at` is not ISO 8601 with an offset"},
    },
    dependencies=[Depends(require_key)],
)
def api_lock(at: Annotated[str | None, Query(description="ISO 8601 with offset; default now")] = None):
    when = datetime.now(ICT)
    if at is not None:
        try:
            when = datetime.fromisoformat(at)
        except ValueError:
            raise HTTPException(status_code=422, detail="at_invalid")
        if when.tzinfo is None:
            raise HTTPException(status_code=422, detail="at_invalid")
    with connect() as conn:
        return state_json(lock_state(when, read_override(conn)))


class DirectoryCheck(BaseModel):
    national_id: str = ""
    branch_code: str = ""
    hire_ref: str = ""


class HandoffHire(BaseModel):
    hire_ref: str = ""
    national_id: str = ""
    full_name: str = ""
    branch_code: str = ""
    start_date: str = ""


@router.post(
    "/api/directory/check",
    summary="Directory read: is the branch known, is the national ID on another worker? Works while locked",
    responses={
        200: {"description": '{"branch_known": bool, "national_id_taken": bool}; taken is false when the record\'s hire_ref is this hire'},
        **KEY_401,
    },
    dependencies=[Depends(require_key)],
)
def api_directory_check(body: DirectoryCheck):
    with connect() as conn:
        branch_known = body.branch_code in known_branches(conn)
        # "Taken" means another worker has it. A record this very hire put there (same hire_ref) is not another worker.
        row = conn.execute(
            "select 1 from sim_peoplecore_workers where national_id = %s and hire_ref is distinct from %s::uuid",
            (body.national_id, body.hire_ref if is_uuid(body.hire_ref) else None),
        ).fetchone()
    return {"branch_known": branch_known, "national_id_taken": row is not None}


def is_uuid(text: str) -> bool:
    try:
        UUID(text)
        return True
    except ValueError:
        return False


def bad_field(body: HandoffHire, branches: set[str]) -> str | None:
    """The first bad field's name (a code, never its value), or None."""
    if not is_uuid(body.hire_ref):
        return "hire_ref"
    if not re.fullmatch(r"[0-9]{12}", body.national_id):
        return "national_id"
    if not body.full_name.strip():
        return "full_name"
    if body.branch_code not in branches:
        return "branch_code"
    try:
        date.fromisoformat(body.start_date)
    except ValueError:
        return "start_date"
    return None


def earlier_answer(conn, body: HandoffHire, key: str) -> JSONResponse | None:
    """What a request gets if PeopleCore already knows this hire_ref or this Idempotency-Key; None if it knows neither.

    The hire_ref decides first, whatever the key: the same body → 200 and the original result (no second worker);
    a different body → 409 `hire_ref_conflict`. Otherwise a key already used for another hire → 409
    `idempotency_key_reused`. Answers hold codes only, never a value sent."""
    same_hire = conn.execute(
        "select national_id, full_name, branch_code, start_date::text from sim_peoplecore_workers where hire_ref = %s",
        (body.hire_ref,),
    ).fetchone()
    if same_hire is not None:
        if same_hire == (body.national_id, body.full_name.strip(), body.branch_code, body.start_date):
            return JSONResponse({"status": "created"}, status_code=200)  # the original response, now with 200: the caller sees a replay
        return JSONResponse({"error": "hire_ref_conflict"}, status_code=409)
    if conn.execute("select 1 from sim_peoplecore_workers where idempotency_key = %s", (key,)).fetchone():
        return JSONResponse({"error": "idempotency_key_reused"}, status_code=409)  # its hire_ref differs, so the body does too
    return None


@router.post(
    "/api/hires",
    status_code=201,
    summary="Hand-off write: one record per hire_ref; a repeat with the same body replays the original result; refused with 423 while the payroll lock is on",
    responses={
        201: {"description": "Created"},
        200: {"description": "Replay: the same hire_ref with the same body, under any key (the original result). Still one record"},
        **KEY_401,
        409: {"description": "`hire_ref_conflict`: this hire_ref is already here with different details (any key). `idempotency_key_reused`: the key belongs to another hire. `national_id_taken`: the ID is on another worker"},
        422: {"description": "Bad fields"},
        423: {"description": "Payroll lock is on: writes are held, reads still work"},
    },
    dependencies=[Depends(require_key)],
)
def api_hires(body: HandoffHire, idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None):
    with connect() as conn:
        if lock_state(datetime.now(ICT), read_override(conn)).locked:
            return JSONResponse({"error": "payroll_locked"}, status_code=423)
        if not idempotency_key:
            return JSONResponse({"error": "invalid_request", "field": "idempotency_key"}, status_code=422)
        field = bad_field(body, known_branches(conn))
        if field:
            return JSONResponse({"error": "invalid_request", "field": field}, status_code=422)
        earlier = earlier_answer(conn, body, idempotency_key)
        if earlier:
            return earlier
        try:
            with conn.transaction():
                conn.execute(
                    "insert into sim_peoplecore_workers "
                    "(national_id, full_name, branch_code, hire_ref, idempotency_key, start_date, received_at) "
                    "values (%s, %s, %s, %s, %s, %s, now())",
                    (body.national_id, body.full_name.strip(), body.branch_code, body.hire_ref, idempotency_key, body.start_date),
                )
        except errors.UniqueViolation:  # caught by class: the message would quote the national ID
            # Two identical requests at the same moment: the loser finds the winner's record.
            earlier = earlier_answer(conn, body, idempotency_key)
            if earlier:
                return earlier
            return JSONResponse({"error": "national_id_taken"}, status_code=409)
    return JSONResponse({"status": "created"}, status_code=201)
