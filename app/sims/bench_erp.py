"""The Bench ERP simulator (SPEC-03 FR-03-01, 02, 12): Silico's Bench-Allocation ERP, on the `sims` service.

Two directions, one signature scheme (CLAUDE.md, decided Dec 4 at SPEC-03):

    X-Pragmati-Timestamp: unix seconds
    X-Pragmati-Signature: "sha256=" + hex(HMAC-SHA256(secret, f"{timestamp}.{idempotency_key}.{raw_body}"))
    Idempotency-Key:      signed too, so a request whose key was changed fails verification (401 bad_signature)

- Roll off (a person presses it on the page): the ERP signs an `engineer.rolled_off` event with BENCH_ERP_EVENTS_SECRET
  and sends it to the ATS (ATS_URL/v1/erp/events). Its Idempotency-Key is the roll-off's event id; Resend reuses it.
- Placements (the ATS calls POST /api/placements): verified with BENCH_ERP_WEBHOOK_SECRET.
- Open seat (row 10, SPEC-10 FR-10-09): a person opens a seat in a pod; the ERP sends a signed `seat.opened` event the same
  way. Its event id is kept per seat, so Send / Resend reuses it.

It has its OWN HMAC code (below), not the ATS's, so a bug in one side's signing can't pass by agreeing with itself.
It connects to Postgres only as `sim_role` (sim_* tables). The page shows no names and no pods: any persona may open it.
Error bodies hold a code, never a value sent.
"""

import hashlib
import hmac
import json
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

import httpx
import psycopg
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from psycopg import errors
from psycopg.types.json import Jsonb

from app import settings
from app.sims.peoplecore import require_persona

router = APIRouter(prefix="/sim/bench-erp", tags=["Bench ERP simulator"])
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

ICT = timezone(timedelta(hours=7))
MAX_SKEW_SECONDS = 300
FAIL_NEXT_CALLS = 3  # "Fail the next 3 calls"
ATS_TIMEOUT_SECONDS = 2.0
PAGE = "/sim/bench-erp"


def connect() -> psycopg.Connection:
    return psycopg.connect(settings.sim_dsn())


# The ERP's own signing code ------------------------------------------------------------------------------------


def signature(secret: str, timestamp: str, key: str, body: bytes) -> str:
    message = timestamp.encode() + b"." + key.encode() + b"." + body
    return "sha256=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def check_signature(secret: str, headers, body: bytes) -> str | None:
    """None if the request is signed with `secret` within the allowed skew; else the error code."""
    timestamp = headers.get("x-pragmati-timestamp")
    given = headers.get("x-pragmati-signature")
    key = headers.get("idempotency-key")
    if not timestamp or not given or not key or not timestamp.isdigit():
        return "bad_signature"
    if abs(time.time() - int(timestamp)) > MAX_SKEW_SECONDS:
        return "clock_skew"
    if not hmac.compare_digest(given.encode(), signature(secret, timestamp, key, body).encode()):
        return "bad_signature"
    return None


# The page -------------------------------------------------------------------------------------------------------


@router.get(
    "",
    response_class=HTMLResponse,
    summary="Page: engineers (no names), Roll off / Resend, the fail toggle, received placements (no pods)",
    responses={200: {"description": "Page"}, 401: {"description": "No valid persona cookie"}},
    dependencies=[Depends(require_persona)],
)
def page(request: Request):
    with connect() as conn:
        engineers = [
            dict(zip(("erp_id", "seniority", "skills", "current_client", "rolloff_date", "rolled_off", "answer", "can_roll_off"), r))
            for r in conn.execute(
                """
                select e.erp_id, e.seniority, e.skills, e.current_client, e.rolloff_date, e.rolled_off, e.rolloff_answer,
                       (e.rolloff_date is not null or exists (
                            select 1 from sim_webhook_log l where l.erp_id = e.erp_id and l.status_code = 201)) as can_roll_off
                  from sim_bench_engineers e
                 order by (e.rolloff_date is null), e.rolloff_date, e.erp_id
                """
            )
        ]
        fail_next = fail_counter(conn)
        received = [
            dict(zip(("received_at", "hire_ref", "erp_id", "start_date", "signature_ok", "status_code", "error"), r))
            for r in conn.execute(
                "select received_at, hire_ref, erp_id, start_date, signature_ok, status_code, error "
                "from sim_webhook_log order by id desc limit 25"
            )
        ]
        # None while the demo DB is under the migration ceiling (013, which adds the seats, not applied): no Seats section.
        seats = [dict(zip(("seat_id", "headcount", "answer"), r)) for r in conn.execute(
            "select seat_id, headcount, answer from sim_bench_seats order by seat_id")] if conn.execute(
            "select to_regclass('sim_bench_seats')").fetchone()[0] else None
    for r in received:
        r["received_at"] = r["received_at"].astimezone(ICT)
    return templates.TemplateResponse(
        request, "sim_bench_erp.html",
        {"engineers": engineers, "fail_next": fail_next, "received": received, "seats": seats},
    )


def fail_counter(conn) -> int:
    row = conn.execute("select value from sim_settings where key = 'bench_fail_next'").fetchone()
    return int(row[0]) if row else 0


@router.post(
    "/fail-next",
    status_code=303,
    summary="Fail the next 3 placement calls with 503 (mode=on), or clear it (mode=off)",
    responses={303: {"description": "Back to the page"}, 401: {"description": "No valid persona cookie"},
               422: {"description": "mode is not on or off"}},
    dependencies=[Depends(require_persona)],
)
def fail_next(mode: Annotated[str, Form(description="on or off")] = ""):
    if mode not in ("on", "off"):
        raise HTTPException(status_code=422, detail="mode must be on or off")
    with connect() as conn:
        conn.execute(
            "insert into sim_settings (key, value) values ('bench_fail_next', %s) "
            "on conflict (key) do update set value = excluded.value",
            (Jsonb(FAIL_NEXT_CALLS if mode == "on" else 0),),
        )
    return RedirectResponse(PAGE, status_code=303)


# Roll off: the ERP tells the ATS ---------------------------------------------------------------------------------


@router.post(
    "/engineers/{erp_id}/roll-off",
    status_code=303,
    summary="Roll off (or Resend): send a signed engineer.rolled_off event to the ATS, show its answer on the page",
    responses={303: {"description": "Back to the page (it shows the ATS's answer and the round trip)"},
               401: {"description": "No valid persona cookie"},
               404: {"description": "No such engineer, or one with nothing to roll off from"}},
    dependencies=[Depends(require_persona)],
)
def roll_off(erp_id: str):
    with connect() as conn:
        row = conn.execute(
            """
            select e.rolled_off, e.rolloff_event_id, e.rolloff_date,
                   (e.rolloff_date is not null or exists (
                        select 1 from sim_webhook_log l where l.erp_id = e.erp_id and l.status_code = 201))
              from sim_bench_engineers e where e.erp_id = %s
            """,
            (erp_id,),
        ).fetchone()
        if row is None or not (row[0] or row[3]):
            raise HTTPException(status_code=404, detail="no such engineer, or nothing to roll off from")
        rolloff_date = row[2]
        # One statement (FIX-05, B-24): a new roll-off gets a new event id; a Resend, or a second click that waited here
        # for the first, keeps the first id, so the ATS sees a duplicate and records one roll-off.
        event_id = conn.execute(
            "update sim_bench_engineers set rolled_off = true, rolled_off_at = case when rolled_off then rolled_off_at else now() end, "
            "rolloff_event_id = coalesce(rolloff_event_id, %s) where erp_id = %s returning rolloff_event_id",
            (uuid.uuid4(), erp_id),
        ).fetchone()[0]
        release = rolloff_date or datetime.now(ICT).date()  # a placed engineer with no scheduled date: from today
        conn.commit()
        answer = send_rolloff(str(event_id), erp_id, release)
        conn.execute("update sim_bench_engineers set rolloff_answer = %s where erp_id = %s", (answer, erp_id))
    return RedirectResponse(PAGE, status_code=303)


def send_rolloff(event_id: str, erp_id: str, release: date) -> str:
    """POST the signed event to the ATS. Returns what the page shows: "202 in 37 ms" or "ATS unreachable"."""
    return send_event(event_id, {"type": "engineer.rolled_off", "erp_id": erp_id, "release_date": release.isoformat()})


def send_event(event_id: str, event: dict) -> str:
    """Sign `event` with the events secret and POST it to the ATS. Returns "202 in 37 ms" or "ATS unreachable"."""
    body = json.dumps(event).encode()
    timestamp = str(int(time.time()))
    headers = {
        "X-Pragmati-Timestamp": timestamp,
        "X-Pragmati-Signature": signature(settings.bench_erp_events_secret(), timestamp, event_id, body),
        "Idempotency-Key": event_id,
        "Content-Type": "application/json",
    }
    started = time.perf_counter()
    try:
        response = httpx.post(f"{settings.ats_url()}/v1/erp/events", content=body, headers=headers, timeout=ATS_TIMEOUT_SECONDS)
    except httpx.HTTPError:
        return "ATS unreachable"
    return f"{response.status_code} in {round((time.perf_counter() - started) * 1000)} ms"


# Seats: the ERP tells the ATS (row 10) ------------------------------------------------------------------------------


@router.post(
    "/seats",
    status_code=303,
    summary="Open seat: a new seat in a pod, sent at once as a signed seat.opened event; the page shows the ATS's answer",
    responses={303: {"description": "Back to the page"}, 401: {"description": "No valid persona cookie"}},
    dependencies=[Depends(require_persona)],
)
def open_seat(pod_id: Annotated[str, Form()] = "", title: Annotated[str, Form()] = "",
              headcount: Annotated[str, Form()] = ""):
    with connect() as conn:
        # shortcut: two clicks at the same moment can pick the same number (the second gets a 500); fine for a simulator.
        (n,) = conn.execute("select coalesce(max(substring(seat_id from 10)::int), 0) + 1 from sim_bench_seats").fetchone()
        seat_id = f"ERP-SEAT-{n:04d}"
        # The ERP passes on what was typed; the ATS checks it (a non-number headcount goes as text and gets a 422).
        conn.execute("insert into sim_bench_seats (seat_id, pod_id, title, headcount, event_id) values (%s, %s, %s, %s, %s)",
                     (seat_id, pod_id, title, int(headcount) if headcount.isdigit() else 0, uuid.uuid4()))
    send_seat(seat_id, headcount=None if headcount.isdigit() else headcount)
    return RedirectResponse(PAGE, status_code=303)


@router.post(
    "/seats/{seat_id}/send",
    status_code=303,
    summary="Send (or Resend) a seat's signed seat.opened event, with the same event id every time",
    responses={303: {"description": "Back to the page"}, 401: {"description": "No valid persona cookie"},
               404: {"description": "No such seat"}},
    dependencies=[Depends(require_persona)],
)
def resend_seat(seat_id: str):
    if not send_seat(seat_id):
        raise HTTPException(status_code=404, detail="no such seat")
    return RedirectResponse(PAGE, status_code=303)


def send_seat(seat_id: str, headcount=None) -> bool:
    """Send the seat's event and store the answer on it. False if there is no such seat."""
    with connect() as conn:
        row = conn.execute("select pod_id, title, headcount, event_id from sim_bench_seats where seat_id = %s",
                           (seat_id,)).fetchone()
        if row is None:
            return False
        pod_id, title, stored_headcount, event_id = row
        answer = send_event(str(event_id), {"type": "seat.opened", "seat_id": seat_id, "pod_id": pod_id, "title": title,
                                            "headcount": stored_headcount if headcount is None else headcount})
        conn.execute("update sim_bench_seats set answer = %s where seat_id = %s", (answer, seat_id))
    return True


# Placements: the ATS tells the ERP ---------------------------------------------------------------------------------

PLACEMENT_FIELDS = ("type", "hire_ref", "candidate_id", "erp_id", "pod_id", "start_date")


def bad_fields(body) -> list[str]:
    """The names of the fields that are missing or wrong (never their values)."""
    if not isinstance(body, dict):
        return ["body"]
    wrong = [k for k in PLACEMENT_FIELDS if k not in body]
    if body.get("type") != "placement.confirmed":
        wrong.append("type")
    for k in ("hire_ref", "candidate_id"):
        try:
            uuid.UUID(str(body.get(k)))
        except ValueError:
            wrong.append(k)
    if body.get("erp_id") is not None and not isinstance(body.get("erp_id"), str):
        wrong.append("erp_id")
    if not isinstance(body.get("pod_id"), str):
        wrong.append("pod_id")
    try:
        date.fromisoformat(str(body.get("start_date")))
    except ValueError:
        wrong.append("start_date")
    return sorted(set(wrong))


def log_call(conn, key, body_sha, status_code, error=None, signature_ok=False, body=None, result=None) -> None:
    fields = body if isinstance(body, dict) else {}
    conn.execute(
        """
        insert into sim_webhook_log (idempotency_key, body_sha256, payload, hire_ref, erp_id, pod_id, start_date,
                                     signature_ok, status_code, error, result)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (key, body_sha, Jsonb(fields) if result else None, fields.get("hire_ref") if result else None,
         fields.get("erp_id") if result else None, fields.get("pod_id") if result else None,
         fields.get("start_date") if result else None, signature_ok, status_code, error, Jsonb(result) if result else None),
    )


def receive_placement(raw: bytes, headers) -> JSONResponse:
    key = headers.get("idempotency-key")
    body_sha = hashlib.sha256(raw).hexdigest()
    with connect() as conn:
        # The demo toggle comes first: an ERP that is down doesn't check signatures. Each failed call uses one up.
        # one statement (FIX-05): two calls at once each use up one failure, never the same one
        used = conn.execute("update sim_settings set value = to_jsonb(value::int - 1) "
                            "where key = 'bench_fail_next' and value::int > 0 returning value").fetchone()
        if used is not None:
            log_call(conn, key, body_sha, 503, "erp_unavailable")
            return JSONResponse({"error": "erp_unavailable"}, status_code=503)

        problem = check_signature(settings.bench_erp_webhook_secret(), headers, raw)
        if problem:
            log_call(conn, key, body_sha, 401, problem)
            return JSONResponse({"error": problem}, status_code=401)

        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        wrong = bad_fields(body)
        if wrong:
            log_call(conn, key, body_sha, 422, "invalid_request", signature_ok=True)
            return JSONResponse({"error": "invalid_request", "fields": wrong}, status_code=422)

        earlier = conn.execute(
            "select body_sha256, result from sim_webhook_log where idempotency_key = %s and status_code = 201", (key,)
        ).fetchone()
        if earlier is not None:
            if earlier[0] == body_sha:  # the same placement again (a retry whose answer was lost): the original answer
                log_call(conn, key, body_sha, 200, signature_ok=True)
                return JSONResponse(earlier[1], status_code=200)
            log_call(conn, key, body_sha, 409, "idempotency_key_reused", signature_ok=True)
            return JSONResponse({"error": "idempotency_key_reused"}, status_code=409)

        result = {"status": "recorded", "hire_ref": body["hire_ref"]}
        try:
            with conn.transaction():
                log_call(conn, key, body_sha, 201, signature_ok=True, body=body, result=result)
        except errors.UniqueViolation:  # the same key arrived twice at the same moment: the other one recorded it
            return JSONResponse(result, status_code=200)
        if body["erp_id"]:  # the engineer is on a client again: it can roll off later (from today, as no date is set)
            conn.execute(
                "update sim_bench_engineers set rolled_off = false, rolloff_event_id = null, rolloff_answer = null, "
                "rolloff_date = null, current_client = 'Placed via the ATS' where erp_id = %s",
                (body["erp_id"],),
            )
        return JSONResponse(result, status_code=201)


@router.post(
    "/api/placements",
    status_code=201,
    summary="A signed placement from the ATS: 201, 200 (repeat), 401, 409, 422 or 503",
    responses={
        201: {"description": "Recorded"},
        200: {"description": "The same Idempotency-Key and body as an earlier call: its original answer, no second record"},
        401: {"description": '{"error": "bad_signature"} (wrong or missing signature, or a changed key) or {"error": "clock_skew"}'},
        409: {"description": '{"error": "idempotency_key_reused"}: the same key with a different body'},
        422: {"description": '{"error": "invalid_request", "fields": [...]}'},
        503: {"description": '{"error": "erp_unavailable"}: the "fail the next 3 calls" toggle'},
    },
)
async def api_placements(request: Request):
    raw = await request.body()  # the exact bytes that were signed, before any JSON parsing
    return await run_in_threadpool(receive_placement, raw, request.headers)
