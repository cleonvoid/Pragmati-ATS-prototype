"""Acceptance tests for SPEC-02, the hand-off itself: confirm, validation, the worker, the lock, failures (row 02).

AC-02-01, 02, 03, 04, 05, 07, 08, 09, 10, 19, 21, 22, 23, 24, 25, 26, 30, 31. Pages and access are in test_handoff_web.py,
the simulator's own contract in test_peoplecore_sim.py.

The adapters reach the simulator over real HTTP (conftest `sims_server`); "PeopleCore is down" is a closed port.
Every test starts from `unlocked` (a fresh DB, lock explicitly off) so the result doesn't depend on today's date.

Written before any row 02 code (C-02-001). Name keywords for `pytest -k`: confirm, validate, duplicate, one_open,
handoff, held, retry, cancel.
"""

import html
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import pii_scan
from conftest import (
    CLOSED_URL,
    SIMS_URL,
    app_dsn,
    attempt,
    confirm,
    free_cb_candidates,
    handoff_rows,
    hire,
    hire_events,
    hire_fields,
    login,
    make_due,
    new_cccd,
    offer,
    run_worker,
    seeded_hire_id,
    set_lock,
    set_persona,
    sim_api,
    sim_records,
)


def insert_hire(conn, candidate_id, national_id=None, branch_code="CB-HN-01") -> str:
    """An `accepted` hire, inserted as the seed would (admin)."""
    return str(conn.execute(
        "insert into hires (tenant_id, pod_id, candidate_id, national_id, branch_code, start_date, status) "
        "values ('carbon_bank', 'cb-ta', %s, %s, %s, current_date + 14, 'accepted') returning id",
        (candidate_id, national_id, branch_code),
    ).fetchone()[0])


def recheck_held(times=1) -> None:
    """Let the worker look at held rows again without waiting HELD_RETRY_SECONDS."""
    for _ in range(times):
        make_due(include_held=True)
        run_worker()


def error_text(response) -> str:
    """The message of a rejected form (markup pinned here: `<p class="error">…</p>`). The field itself is re-shown
    filled in, so the ID may be in the input's value, but never in the message."""
    found = re.findall(r'<p class="error"[^>]*>(.*?)</p>', response.text, flags=re.S)
    assert found, "a rejected form shows its message in <p class=\"error\">"
    return " ".join(found)


def candidate_of(conn, hire_id) -> str:
    return str(hire(conn, hire_id)["candidate_id"])


# AC-02-01: the happy path ----------------------------------------------------------------------


def test_handoff_valid_hire_is_queued_then_sent(unlocked, client, admin_conn):
    """AC-02-01: Confirm → queued + one outbox row holding only hire_id → the worker sends it → sent."""
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    r = confirm(client, hid, **hire_fields(admin_conn, hid))
    assert r.status_code == 200, r.text
    assert hire(admin_conn, hid)["status"] == "queued"
    rows = handoff_rows(admin_conn, hid)
    assert len(rows) == 1
    assert rows[0]["payload"] == {"hire_id": hid}, "the outbox holds the hire id and nothing else"
    assert "hire_validated" in hire_events(admin_conn, hid)

    run_worker()
    assert hire(admin_conn, hid)["status"] == "sent"
    assert handoff_rows(admin_conn, hid)[0]["status"] == "done"
    assert sim_records(admin_conn, hid) == 1
    sent = admin_conn.execute(
        "select properties from events where event_name = 'handoff_sent' and properties->>'hire_id' = %s", (hid,)
    ).fetchone()[0]
    assert sent["attempts"] == 1 and isinstance(sent["latency_ms"], (int, float))


# AC-02-02, 03, 19: validation ---------------------------------------------------------------------


def test_validate_bad_cccd_is_rejected_and_never_leaves(unlocked, client, admin_conn, peoplecore_requests):
    """AC-02-02: the 11-digit hire → rejected national_id_malformed; no outbox row, no simulator request."""
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "bad_cccd_11_digits")
    r = confirm(client, hid, **hire_fields(admin_conn, hid))
    assert r.status_code == 200
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"]) == ("rejected", "national_id_malformed")
    assert "National ID must be 12 digits" in r.text
    assert handoff_rows(admin_conn, hid) == []
    assert peoplecore_requests == [], "a malformed ID is caught before any call to PeopleCore"
    assert "hire_rejected" in hire_events(admin_conn, hid)

    fixed = confirm(client, hid, **hire_fields(admin_conn, hid, national_id=new_cccd()))
    assert fixed.status_code == 200
    assert hire(admin_conn, hid)["status"] == "queued"
    run_worker()
    assert hire(admin_conn, hid)["status"] == "sent"


def test_validate_peoplecore_worker_id_and_unknown_branch(unlocked, client, admin_conn):
    """AC-02-03: an ID already on a PeopleCore worker; a branch PeopleCore doesn't know."""
    login(client, "cb_recruiter")
    worker_id = admin_conn.execute("select national_id from sim_peoplecore_workers limit 1").fetchone()[0]
    a, b = free_cb_candidates(admin_conn, 2)
    h1, h2 = insert_hire(admin_conn, a), insert_hire(admin_conn, b)

    r1 = confirm(client, h1, **hire_fields(admin_conn, h1, national_id=worker_id))
    assert hire(admin_conn, h1)["reason"] == "national_id_duplicate_hcm"
    assert "This ID is already on a PeopleCore worker" in r1.text
    r2 = confirm(client, h2, **hire_fields(admin_conn, h2, national_id=new_cccd(), branch_code="CB-XX-99"))
    assert hire(admin_conn, h2)["reason"] == "branch_code_unknown"
    assert "This branch code isn't in PeopleCore's branch list" in html.unescape(r2.text)  # the page escapes the apostrophe
    assert worker_id not in error_text(r1), "messages never repeat the value"


def test_validate_spaces_around_the_id_are_trimmed(unlocked, client, admin_conn):
    """AC-02-03: an unused 12-digit ID with spaces around it is not malformed."""
    login(client, "cb_recruiter")
    (cand,) = free_cb_candidates(admin_conn, 1)
    hid = insert_hire(admin_conn, cand)
    nid = new_cccd()
    confirm(client, hid, **hire_fields(admin_conn, hid, national_id=f"  {nid} "))
    h = hire(admin_conn, hid)
    assert h["status"] == "queued" and h["national_id"] == nid


def test_validate_schema_accepts_missing_hcm_keys(unlocked, admin_conn):
    """AC-02-19: the schema itself accepts a hire with no national ID and no branch (ADR-2026-001)."""
    import psycopg

    (cand,) = free_cb_candidates(admin_conn, 1)
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            result = attempt(conn, lambda: conn.execute(
                "insert into hires (tenant_id, candidate_id, national_id, branch_code, start_date) "
                "values ('carbon_bank', %s, null, null, current_date)", (cand,)))
    assert result == "inserted"


def test_validate_missing_id_or_branch_rejected_by_peoplecore_directory(unlocked, client, admin_conn, peoplecore_requests):
    """AC-02-19: for Carbon Bank, PeopleCoreDirectory rejects a missing national ID or branch, with a message."""
    login(client, "cb_recruiter")
    a, b = free_cb_candidates(admin_conn, 2)
    h1 = insert_hire(admin_conn, a, national_id=None)
    h2 = insert_hire(admin_conn, b, national_id=new_cccd(), branch_code=None)
    r1 = confirm(client, h1, **hire_fields(admin_conn, h1))
    r2 = confirm(client, h2, **hire_fields(admin_conn, h2))
    assert hire(admin_conn, h1)["reason"] == "national_id_missing" and "National ID is required" in r1.text
    assert hire(admin_conn, h2)["reason"] == "branch_code_missing" and "Branch code is required" in r2.text
    assert handoff_rows(admin_conn, h1) == [] and handoff_rows(admin_conn, h2) == []
    assert peoplecore_requests == []


# AC-02-04, 21: the payroll lock -----------------------------------------------------------------


def test_held_during_lock_then_released(unlocked, client, admin_conn):
    """AC-02-04: lock on → validated, queued, then held; no try counted, one handoff_held; lock off → sent once."""
    login(client, "cb_recruiter")
    set_lock("on")
    hid = seeded_hire_id(admin_conn, "payroll_lock_demo")
    r = confirm(client, hid, **hire_fields(admin_conn, hid))
    assert r.status_code == 200 and hire(admin_conn, hid)["status"] == "queued", "validation reads work while locked"

    run_worker()
    recheck_held(times=3)
    assert hire(admin_conn, hid)["status"] == "held"
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"]) == ("held", 0), "a 423 never counts as a try"
    assert hire_events(admin_conn, hid).count("handoff_held") == 1, "once per hold, not once per recheck"
    assert sim_records(admin_conn, hid) == 0

    set_lock("off")
    recheck_held()
    assert hire(admin_conn, hid)["status"] == "sent"
    assert sim_records(admin_conn, hid) == 1
    names = hire_events(admin_conn, hid)
    assert names.index("handoff_released") < names.index("handoff_sent")


def test_held_hire_sent_within_5s_after_lock_off(unlocked, client, admin_conn):
    """AC-02-21: with the worker loop running in real time, a held hire is sent within 5 s of the lock going off,
    and the held passes counted no try (HELD_RETRY_SECONDS, default 2)."""
    from app import worker

    login(client, "cb_recruiter")
    set_lock("on")
    hid = seeded_hire_id(admin_conn, "payroll_lock_demo")
    confirm(client, hid, **hire_fields(admin_conn, hid))

    stop = threading.Event()

    def loop():
        while not stop.is_set():
            worker.run_once()
            time.sleep(0.1)

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    try:
        deadline = time.monotonic() + 5
        while hire(admin_conn, hid)["status"] != "held":
            assert time.monotonic() < deadline, "the hire never became held"
            time.sleep(0.1)
        set_lock("off")
        lifted = time.monotonic()
        while hire(admin_conn, hid)["status"] != "sent":
            assert time.monotonic() - lifted < 5, "not sent within 5 s of the lock going off"
            time.sleep(0.1)
    finally:
        stop.set()
        t.join(timeout=5)
    assert handoff_rows(admin_conn, hid)[0]["attempts"] == 1


# AC-02-05: duplicates of a waiting hire ------------------------------------------------------------


def test_duplicate_pending_while_held_and_while_queued(unlocked, client, admin_conn):
    """AC-02-05: a second hire with the ID of a held (or queued) hire is rejected national_id_duplicate_pending."""
    login(client, "cb_recruiter")
    a, b, c, d = free_cb_candidates(admin_conn, 4)
    x, y = new_cccd(), new_cccd()

    set_lock("on")
    offer(client, a, x)
    run_worker()
    held = admin_conn.execute("select id, status from hires where candidate_id = %s", (a,)).fetchone()
    assert held[1] == "held"
    r = offer(client, b, x)
    hb = admin_conn.execute("select id, status, reason from hires where candidate_id = %s", (b,)).fetchone()
    assert (hb[1], hb[2]) == ("rejected", "national_id_duplicate_pending")
    assert "This ID is already on a hire that is queued or held" in r.text
    assert handoff_rows(admin_conn, str(hb[0])) == []

    offer(client, c, y)  # queued: the worker hasn't run
    offer(client, d, y)
    hd = admin_conn.execute("select status, reason from hires where candidate_id = %s", (d,)).fetchone()
    assert hd == ("rejected", "national_id_duplicate_pending")


def test_duplicate_pending_two_confirms_at_once(unlocked, admin_conn):
    """AC-02-05: two hires confirmed with one ID at the same moment → exactly one queued (the partial unique index)."""
    from fastapi.testclient import TestClient

    from app.main import app

    a, b = free_cb_candidates(admin_conn, 2)
    h1, h2 = insert_hire(admin_conn, a), insert_hire(admin_conn, b)
    nid = new_cccd()
    clients = [TestClient(app), TestClient(app)]
    for c in clients:
        login(c, "cb_recruiter")
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda pair: confirm(pair[0], pair[1], **hire_fields(admin_conn, pair[1], national_id=nid)),
                                zip(clients, (h1, h2))))
    assert all(r.status_code == 200 for r in results)
    states = sorted((hire(admin_conn, h)["status"], hire(admin_conn, h)["reason"]) for h in (h1, h2))
    assert states == [("queued", None), ("rejected", "national_id_duplicate_pending")]


# AC-02-07: re-validation before sending --------------------------------------------------------------


def test_handoff_revalidates_after_the_lock(unlocked, client, admin_conn):
    """AC-02-07: held; meanwhile the ID is added to PeopleCore under another hire; lock off → rejected, nothing sent."""
    import uuid

    login(client, "cb_recruiter")
    set_lock("on")
    hid = seeded_hire_id(admin_conn, "payroll_lock_demo")
    confirm(client, hid, **hire_fields(admin_conn, hid))
    run_worker()
    assert hire(admin_conn, hid)["status"] == "held"

    set_lock("off")
    nid = hire(admin_conn, hid)["national_id"]
    someone_else = {"hire_ref": str(uuid.uuid4()), "national_id": nid, "full_name": "Other Entry",
                    "branch_code": "CB-HN-01", "start_date": "2027-01-04"}
    assert sim_api("POST", "/api/hires", json=someone_else, headers={"Idempotency-Key": "other"}).status_code == 201

    recheck_held()
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"]) == ("rejected", "national_id_duplicate_hcm")
    assert sim_records(admin_conn, hid) == 0
    assert handoff_rows(admin_conn, hid)[0]["status"] == "done"
    assert hire_events(admin_conn, hid)[-1] == "hire_rejected"


# AC-02-08: idempotency ------------------------------------------------------------------------------


def test_confirm_double_click_is_409(unlocked, client, admin_conn):
    """AC-02-08: the second Confirm → 409; still one outbox row."""
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    fields = hire_fields(admin_conn, hid)
    assert confirm(client, hid, **fields).status_code == 200
    assert confirm(client, hid, **fields).status_code == 409
    assert len(handoff_rows(admin_conn, hid)) == 1


class CrashAfterSend:
    """A worker that dies once, after the hand-off handler returned (PeopleCore has answered) but before its
    transaction commits: the raise rolls back `sent`, exactly like a killed process."""

    def __init__(self, real):
        self.real, self.crashed = real, False

    def run_job(self, conn, payload):
        outcome = self.real.run_job(conn, payload)
        if not self.crashed:
            self.crashed = True
            raise RuntimeError("worker died after PeopleCore answered")
        return outcome

    def on_dead(self, conn, payload):
        return self.real.on_dead(conn, payload)


def test_handoff_crash_after_peoplecore_accepted(unlocked, client, admin_conn):
    """AC-02-08: PeopleCore accepts, then the worker's transaction rolls back → the retry ends sent, one record."""
    from app import worker

    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    confirm(client, hid, **hire_fields(admin_conn, hid))
    run_worker(handlers={"hire.handoff": CrashAfterSend(worker.HANDLERS["hire.handoff"])}, skip_backoff=True)
    assert hire(admin_conn, hid)["status"] == "sent"
    assert sim_records(admin_conn, hid) == 1


def test_handoff_crash_after_peoplecore_accepted_second_try_replays_the_key(unlocked, client, admin_conn, peoplecore_requests):
    """AC-02-08 (Hoang, Dec 4): the worker is killed after the PeopleCore call succeeded but before `sent` was committed.
    The retry sends the same Idempotency-Key; PeopleCore answers 200 with the original result, the adapter counts that as
    delivered, and the hire ends `sent` on try 2 with exactly one PeopleCore worker for its hire_ref."""
    from app import worker

    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    confirm(client, hid, **hire_fields(admin_conn, hid))
    run_worker(handlers={"hire.handoff": CrashAfterSend(worker.HANDLERS["hire.handoff"])}, skip_backoff=True)

    (row,) = handoff_rows(admin_conn, hid)
    assert hire(admin_conn, hid)["status"] == "sent"
    assert row["status"] == "done" and row["attempts"] == 2, "the killed try counted; the retry was the second"
    assert sim_records(admin_conn, hid) == 1, "exactly one PeopleCore worker for this hire_ref"
    posts = [r for r in peoplecore_requests if r[0] == "POST" and r[1].endswith("/api/hires")]
    assert len(posts) == 2, "PeopleCore was called twice: the replay, not a skipped call, is what kept it at one"
    stored_key = admin_conn.execute("select idempotency_key from sim_peoplecore_workers where hire_ref::text = %s", (hid,)).fetchone()[0]
    assert stored_key == row["idempotency_key"], "both calls carried the outbox row's key"
    sent = admin_conn.execute(
        "select properties->>'attempts' from events where event_name = 'handoff_sent' and properties->>'hire_id' = %s", (hid,)
    ).fetchall()
    assert sent == [("2",)]


def test_handoff_two_workers_send_each_hire_once(unlocked, client, admin_conn):
    """AC-02-08: two worker loops over 5 queued hires → 5 simulator records, each once."""
    login(client, "cb_recruiter")
    cands = free_cb_candidates(admin_conn, 5)
    for cand in cands:
        assert offer(client, cand, new_cccd()).status_code == 303
    ids = [str(r[0]) for r in admin_conn.execute("select id from hires where candidate_id = any(%s::uuid[])", (cands,))]
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: run_worker(), range(2)))
    assert [hire(admin_conn, h)["status"] for h in ids] == ["sent"] * 5
    assert [sim_records(admin_conn, h) for h in ids] == [1] * 5


# AC-02-09, 24, 25: PeopleCore down, Retry, Cancel ---------------------------------------------------------


def test_handoff_hire_ref_conflict_fails_with_its_own_message(unlocked, client, admin_conn):
    """AC-02-30 (Hoang, Dec 4): PeopleCore already holds this hire_ref with different details → the send gets 409
    `hire_ref_conflict`, a permanent failure (AC-02-31): no retry, the row is dead after ONE attempt, the hire is `failed`
    with that reason, and the Hires page says "Already in PeopleCore with different details, contact HR" (no ID in it)."""
    from app.core.events import REASON_CODES
    from app.config.tenants import message_names
    from app.core.hires import describe

    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    h = hire(admin_conn, hid)
    confirm(client, hid, **hire_fields(admin_conn, hid))
    # PeopleCore got a record under this hire_ref from elsewhere, with other details (a different ID).
    other = {"hire_ref": hid, "national_id": new_cccd(), "full_name": "Somebody Else", "branch_code": "CB-HN-02",
             "start_date": "2027-03-01"}
    assert sim_api("POST", "/api/hires", json=other, headers={"Idempotency-Key": "elsewhere"}).status_code == 201

    run_worker(skip_backoff=True)

    after = hire(admin_conn, hid)
    (row,) = handoff_rows(admin_conn, hid)
    assert (after["status"], after["reason"]) == ("failed", "hire_ref_conflict")
    assert row["status"] == "dead" and row["attempts"] == 1, "a permanent failure uses one attempt"
    assert row["last_error"] == "hire_ref_conflict"
    assert "hire_ref_conflict" in REASON_CODES
    shown = describe("hire_ref_conflict", **message_names("carbon_bank"))
    assert shown == "Already in PeopleCore with different details, contact HR"
    page = client.get("/hires")
    assert shown in page.text
    assert h["national_id"] not in page.text and other["national_id"] not in page.text
    failed = admin_conn.execute(
        "select properties->>'reason' from events where event_name = 'handoff_failed' and properties->>'hire_id' = %s", (hid,)
    ).fetchall()
    assert failed == [("hire_ref_conflict",)]


# AC-02-31: retryable and permanent failures (Hoang, Dec 4) ------------------------------------------------------


@contextmanager
def peoplecore_stand_in(monkeypatch, handoff_status: int, body: bytes = b"{}", delay: float = 0.0):
    """A small real HTTP server in place of PeopleCore: directory checks are answered 200 (valid), the hand-off write gets
    `handoff_status` (after `delay` seconds). Real HTTP, no fake transport. Yields the list of hand-off requests received."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.path.endswith("/api/directory/check"):
                status, payload = 200, b'{"branch_known": true, "national_id_taken": false}'
            else:
                received.append(self.path)
                time.sleep(delay)
                status, payload = handoff_status, body
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except OSError:  # the adapter gave up (a timeout test) and closed the socket
                pass

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("PEOPLECORE_URL", f"http://127.0.0.1:{server.server_address[1]}/sim/peoplecore")
    try:
        yield received
    finally:
        server.shutdown()
        server.server_close()


RETRYABLE_ANSWERS = [500, 502, 503, 504, 429]
PERMANENT_ANSWERS = [400, 401, 403, 404, 409, 422]


def a_delivery(monkeypatch=None):
    from app.adapters.carbon_bank import PeopleCoreHandoff

    payload = {"hire_id": str(uuid.uuid4()), "candidate_id": str(uuid.uuid4()), "full_name": "Flag Test Person",
               "national_id": new_cccd(), "branch_code": "CB-HN-01", "start_date": "2027-01-04"}
    return PeopleCoreHandoff().send("hire.handoff", payload, "handoff:flag:1")


@pytest.mark.parametrize("status", RETRYABLE_ANSWERS)
def test_adapter_marks_5xx_and_429_retryable(monkeypatch, status):
    """AC-02-31: PeopleCoreHandoff sets retryable = True for a 5xx and a 429."""
    with peoplecore_stand_in(monkeypatch, status):
        d = a_delivery()
    assert (d.status, d.retryable, d.detail) == ("failed", True, f"http_{status}")


@pytest.mark.parametrize("status", PERMANENT_ANSWERS)
def test_adapter_marks_other_4xx_permanent(monkeypatch, status):
    """AC-02-31: any other 4xx is permanent (retryable = False), with a code and no value."""
    with peoplecore_stand_in(monkeypatch, status, body=b'{"error": "hire_ref_conflict"}' if status == 409 else b"{}"):
        d = a_delivery()
    assert (d.status, d.retryable) == ("failed", False)
    assert d.detail == ("hire_ref_conflict" if status == 409 else f"http_{status}")


def test_adapter_marks_a_timeout_retryable(monkeypatch):
    """AC-02-31: no answer within the timeout → retryable."""
    from app.adapters.carbon_bank import peoplecore

    monkeypatch.setattr(peoplecore, "TIMEOUT_SECONDS", 0.3)
    with peoplecore_stand_in(monkeypatch, 201, delay=1.0):
        d = a_delivery()
    assert (d.status, d.retryable, d.detail) == ("failed", True, "timeout")


def test_adapter_marks_an_unreachable_host_retryable(monkeypatch):
    """AC-02-31: connection refused (a closed port, real HTTP) → retryable."""
    monkeypatch.setenv("PEOPLECORE_URL", CLOSED_URL)
    d = a_delivery()
    assert (d.status, d.retryable, d.detail) == ("failed", True, "unreachable")


def test_adapter_423_is_a_hold_and_2xx_is_delivered(monkeypatch):
    """AC-02-31: only a failed delivery is judged retryable or not; a 423 is held and a 200 / 201 delivered."""
    with peoplecore_stand_in(monkeypatch, 423):
        assert a_delivery().status == "held"
    for ok in (200, 201):
        with peoplecore_stand_in(monkeypatch, ok):
            assert a_delivery().status == "delivered"


def confirmed_hire_against(client, admin_conn):
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    assert confirm(client, hid, **hire_fields(admin_conn, hid)).status_code == 200
    return hid


@pytest.mark.parametrize("status", [503, 429])
def test_handoff_retryable_failure_is_tried_three_times(unlocked, client, admin_conn, monkeypatch, status):
    """AC-02-31: a 503 or 429 is retried: 3 tries, then the row is dead, the hire failed, `retries_exhausted`."""
    hid = confirmed_hire_against(client, admin_conn)
    with peoplecore_stand_in(monkeypatch, status) as received:
        run_worker(skip_backoff=True)
    assert len(received) == 3
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"]) == ("dead", 3)
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"]) == ("failed", "retries_exhausted")
    failed = admin_conn.execute(
        "select properties->>'reason' from events where event_name = 'handoff_failed' and properties->>'hire_id' = %s", (hid,)
    ).fetchall()
    assert failed == [("retries_exhausted",)]


@pytest.mark.parametrize("status", [401, 422])
def test_handoff_permanent_failure_goes_straight_to_failed_in_one_attempt(unlocked, client, admin_conn, monkeypatch, status):
    """AC-02-31: a 401 or 422 is permanent: one request, no backoff, the row dead with attempts = 1, the hire failed
    with `http_error`, handoff_failed emitted. No value in the reason."""
    hid = confirmed_hire_against(client, admin_conn)
    with peoplecore_stand_in(monkeypatch, status) as received:
        run_worker()  # no skip_backoff: a permanent failure must not wait for any
    assert len(received) == 1
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"], row["last_error"]) == ("dead", 1, f"http_{status}")
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"]) == ("failed", "http_error")
    failed = admin_conn.execute(
        "select properties->>'reason' from events where event_name = 'handoff_failed' and properties->>'hire_id' = %s", (hid,)
    ).fetchall()
    assert failed == [("http_error",)]


def fail_a_hire(client, admin_conn, monkeypatch) -> str:
    """Confirm a hire while PeopleCore answers, then let every send hit a closed port until the row is dead."""
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    confirm(client, hid, **hire_fields(admin_conn, hid))
    monkeypatch.setenv("PEOPLECORE_URL", CLOSED_URL)
    run_worker(skip_backoff=True)
    return hid


def test_handoff_peoplecore_down_three_tries_then_failed(unlocked, client, admin_conn, monkeypatch):
    """AC-02-09: 3 tries against a closed port → outbox dead, hire failed, handoff_failed (retries_exhausted)."""
    hid = fail_a_hire(client, admin_conn, monkeypatch)
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"]) == ("dead", 3)
    assert hire(admin_conn, hid)["status"] == "failed"
    reason = admin_conn.execute(
        "select properties->>'reason' from events where event_name = 'handoff_failed' and properties->>'hire_id' = %s",
        (hid,)).fetchone()[0]
    assert reason == "retries_exhausted"


def test_retry_failed_hire_resets_and_sends(unlocked, client, admin_conn, monkeypatch):
    """AC-02-24: Retry → queued, the same outbox row pending with attempts 0, hire_retried → sent once PeopleCore answers."""
    hid = fail_a_hire(client, admin_conn, monkeypatch)
    (dead,) = handoff_rows(admin_conn, hid)
    r = client.post(f"/hires/{hid}/retry")
    assert r.status_code == 200
    assert hire(admin_conn, hid)["status"] == "queued"
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["id"], row["status"], row["attempts"]) == (dead["id"], "pending", 0)
    assert "hire_retried" in hire_events(admin_conn, hid)

    monkeypatch.setenv("PEOPLECORE_URL", SIMS_URL)
    run_worker()
    assert hire(admin_conn, hid)["status"] == "sent"
    assert sim_records(admin_conn, hid) == 1


def test_retry_only_from_failed(unlocked, client, admin_conn):
    """AC-02-24: Retry on a hire that isn't failed → 409."""
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    assert client.post(f"/hires/{hid}/retry").status_code == 409
    assert hire(admin_conn, hid)["status"] == "accepted"


def test_cancel_from_accepted_and_rejected_frees_the_candidate(unlocked, client, admin_conn):
    """AC-02-27: Cancel works from accepted and rejected; each candidate can then get a new hire."""
    login(client, "cb_recruiter")
    accepted = seeded_hire_id(admin_conn, "valid")
    rejected = seeded_hire_id(admin_conn, "bad_cccd_11_digits")
    confirm(client, rejected, **hire_fields(admin_conn, rejected))
    assert hire(admin_conn, rejected)["status"] == "rejected"
    for hid in (accepted, rejected):
        assert client.post(f"/hires/{hid}/cancel").status_code == 200
        assert hire(admin_conn, hid)["status"] == "cancelled"
        assert "hire_cancelled" in hire_events(admin_conn, hid)
        assert offer(client, candidate_of(admin_conn, hid), new_cccd()).status_code == 303


def test_cancel_refused_while_queued_or_held(unlocked, client, admin_conn):
    """AC-02-27: Cancel on a queued or a held hire → 409, nothing changes, no hire_cancelled."""
    login(client, "cb_recruiter")
    set_lock("on")
    held = seeded_hire_id(admin_conn, "payroll_lock_demo")
    confirm(client, held, **hire_fields(admin_conn, held))
    run_worker()                      # meets the lock → held
    queued = seeded_hire_id(admin_conn, "valid")
    confirm(client, queued, **hire_fields(admin_conn, queued))   # the worker hasn't run → queued
    assert hire(admin_conn, queued)["status"] == "queued" and hire(admin_conn, held)["status"] == "held"
    for hid, status in ((queued, "queued"), (held, "held")):
        assert client.post(f"/hires/{hid}/cancel").status_code == 409
        assert hire(admin_conn, hid)["status"] == status
        assert "hire_cancelled" not in hire_events(admin_conn, hid)


def change_status_while(admin_dsn_, hire_id, new_status, request) -> object:
    """Hold the hire's row lock in another transaction and move it to new_status (as Confirm or the worker would),
    start `request` meanwhile, check it waits, then commit. Returns the request's response."""
    import psycopg

    result = {}
    with psycopg.connect(admin_dsn_) as locker:
        with locker.transaction():
            locker.execute("select 1 from hires where id = %s for update", (hire_id,))
            locker.execute("update hires set status = %s where id = %s", (new_status, hire_id))
            t = threading.Thread(target=lambda: result.setdefault("r", request()))
            t.start()
            time.sleep(0.5)
            assert t.is_alive(), "the request must wait for the row lock, not act on the old status"
    t.join(timeout=5)
    return result["r"]


def test_cancel_and_retry_never_race(unlocked, client, admin_conn):
    """AC-02-28: Cancel waits for a Confirm that holds the row, sees `queued`, and answers 409; Retry likewise when
    the failed hire was cancelled a moment earlier."""
    from conftest import admin_dsn

    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    r = change_status_while(admin_dsn(), hid, "queued", lambda: client.post(f"/hires/{hid}/cancel"))
    assert r.status_code == 409
    assert hire(admin_conn, hid)["status"] == "queued"
    assert "hire_cancelled" not in hire_events(admin_conn, hid)

    (cand,) = free_cb_candidates(admin_conn, 1)
    failed = str(admin_conn.execute(
        "insert into hires (tenant_id, pod_id, candidate_id, national_id, branch_code, start_date, status) "
        "values ('carbon_bank', 'cb-ta', %s, %s, 'CB-HN-01', current_date + 14, 'failed') returning id",
        (cand, new_cccd())).fetchone()[0])
    r = change_status_while(admin_dsn(), failed, "cancelled", lambda: client.post(f"/hires/{failed}/retry"))
    assert r.status_code == 409
    assert hire(admin_conn, failed)["status"] == "cancelled"
    assert "hire_retried" not in hire_events(admin_conn, failed)


def test_handoff_adapters_never_send_at(unlocked, client, admin_conn, peoplecore_requests):
    """AC-02-29: `at` is a simulator-only test hook: no adapter request carries it, and no adapter source sets it."""
    from pathlib import Path

    login(client, "cb_recruiter")
    set_lock("on")
    hid = seeded_hire_id(admin_conn, "payroll_lock_demo")
    confirm(client, hid, **hire_fields(admin_conn, hid))
    run_worker()
    set_lock("off")
    recheck_held()
    assert hire(admin_conn, hid)["status"] == "sent"
    assert peoplecore_requests, "the flow made adapter requests (otherwise this proves nothing)"
    for method, path, body, query in peoplecore_requests:
        assert "at" not in {pair.split("=")[0] for pair in query.split("&") if pair}, f"{method} {path} sent at="

    adapters = Path(__file__).resolve().parent.parent / "app" / "adapters"
    for src in adapters.rglob("*.py"):
        if "inbound" in src.relative_to(adapters).parts:
            continue
        text = src.read_text(encoding="utf-8")
        assert not re.search(r"""["']at["']\s*:|[?&]at=|\bat=""", text), f"{src.name} sets an at parameter"


def test_cancel_failed_hire_frees_the_candidate(unlocked, client, admin_conn, monkeypatch):
    """AC-02-25: Cancel → cancelled, hire_cancelled; the candidate can then get a new hire."""
    hid = fail_a_hire(client, admin_conn, monkeypatch)
    monkeypatch.setenv("PEOPLECORE_URL", SIMS_URL)
    assert client.post(f"/hires/{hid}/cancel").status_code == 200
    assert hire(admin_conn, hid)["status"] == "cancelled"
    assert "hire_cancelled" in hire_events(admin_conn, hid)
    cand = candidate_of(admin_conn, hid)
    assert offer(client, cand, new_cccd()).status_code == 303
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (cand,)).fetchone()[0] == 2


# AC-02-22, 23, 26: in-progress hires only ----------------------------------------------------------------


def send_seeded_valid(client, admin_conn) -> str:
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    confirm(client, hid, **hire_fields(admin_conn, hid))
    run_worker()
    assert hire(admin_conn, hid)["status"] == "sent"
    return hid


def test_one_open_sent_hire_allows_a_new_hire(unlocked, client, admin_conn):
    """AC-02-22: a candidate whose hire is sent can get a new hire (re-placement)."""
    hid = send_seeded_valid(client, admin_conn)
    cand = candidate_of(admin_conn, hid)
    assert offer(client, cand, new_cccd()).status_code == 303
    rows = admin_conn.execute("select status from hires where candidate_id = %s order by created_at", (cand,)).fetchall()
    assert [r[0] for r in rows] == ["sent", "queued"]
    run_worker()
    assert admin_conn.execute(
        "select count(*) from hires where candidate_id = %s and status = 'sent'", (cand,)).fetchone()[0] == 2


def test_one_open_rehire_with_a_peoplecore_workers_id_rejected(unlocked, client, admin_conn):
    """AC-02-23: a second hire with the ID that is now a PeopleCore worker → rejected by PeopleCoreDirectory, with a message."""
    hid = send_seeded_valid(client, admin_conn)
    cand, nid = candidate_of(admin_conn, hid), hire(admin_conn, hid)["national_id"]
    r = offer(client, cand, nid)
    assert r.status_code == 200
    assert "This ID is already on a PeopleCore worker" in r.text
    new = admin_conn.execute(
        "select id, status, reason from hires where candidate_id = %s and id <> %s", (cand, hid)).fetchone()
    assert (new[1], new[2]) == ("rejected", "national_id_duplicate_hcm")
    assert handoff_rows(admin_conn, str(new[0])) == []


def test_one_open_constant_matches_the_index(admin_conn):
    """AC-02-26: HIRE_IN_PROGRESS equals the status list in the live index; sent and cancelled are not in it."""
    from app.core.hires import HIRE_IN_PROGRESS

    indexdef = admin_conn.execute("select pg_get_indexdef('hires_one_open_per_candidate'::regclass)").fetchone()[0]
    in_index = set(re.findall(r"'([a-z_]+)'::text", indexdef))
    assert in_index == set(HIRE_IN_PROGRESS)
    assert {"sent", "cancelled"}.isdisjoint(in_index)


# AC-02-10: personal data leaves only in the PeopleCore request ---------------------------------------------


def test_handoff_pii_only_in_the_peoplecore_request(unlocked, client, admin_conn, peoplecore_requests, sims_server, capsys):
    """AC-02-10: name and national ID are in the request to PeopleCore, and nowhere else we write or print."""
    hid = send_seeded_valid(client, admin_conn)
    nid = hire(admin_conn, hid)["national_id"]
    name = admin_conn.execute(
        "select full_name from candidates where id = %s", (candidate_of(admin_conn, hid),)).fetchone()[0]

    to_peoplecore = [body for method, path, body, query in peoplecore_requests if path.endswith("/api/hires")]
    assert to_peoplecore and nid in to_peoplecore[0] and name in to_peoplecore[0], "the one allowed place"

    assert pii_scan.find_pii(admin_conn) == [], "events, outbox payload and last_error"
    api = client.get(f"/v1/hires/{hid}")
    assert nid not in api.text and name not in api.text
    printed = capsys.readouterr().out
    assert nid not in printed and name not in printed, "worker log lines"
    from pathlib import Path

    sims_log = Path(sims_server).read_text(errors="replace")
    assert nid not in sims_log and name not in sims_log, "the sims process's own log"
