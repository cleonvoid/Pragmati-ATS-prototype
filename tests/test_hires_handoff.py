"""C-02-007: the hand-off worker, driven without the web routes: core `confirm` queues a hire, then the real worker loop
(`app.worker.run_once`, real HTTP to the test sims process) sends, holds, releases or fails it.

AC-02-01 (sent half), 04, 07, 08, 09, 10 (DB side), 21, 24 (the retried hand-off), 30, 31. The same flows through the
`/hires` routes are in test_handoff_core.py and run once C-02-008 builds them.

Name keywords for `pytest -k`: handoff, held, permanent, retryable.
"""

import threading
import time
import uuid

import pytest

from conftest import CLOSED_URL, free_cb_candidates, handoff_rows, hire, hire_events, make_due, new_cccd, run_worker, seeded_hire_id, set_lock, sim_api, sim_records
from test_handoff_core import CrashAfterSend, peoplecore_stand_in
from test_hires_core import an_accepted_hire, confirm
from test_hires_retry_cancel import retry


def queued_valid_hire(admin_conn, case="valid") -> str:
    hid = seeded_hire_id(admin_conn, case)
    assert confirm(hid, hire(admin_conn, hid)["national_id"]).status == "queued"
    return hid


def recheck_held(times=1) -> None:
    for _ in range(times):
        make_due(include_held=True)
        run_worker()


def events_of(conn, hire_id, name) -> list[dict]:
    return [r[0] for r in conn.execute(
        "select properties from events where event_name = %s and properties->>'hire_id' = %s order by id", (name, hire_id))]


# AC-02-01: delivered ------------------------------------------------------------------------------


def test_handoff_registered_for_hire_handoff_rows():
    from app import worker

    assert "hire.handoff" in worker.HANDLERS


def test_handoff_sends_a_queued_hire(unlocked, admin_conn):
    """AC-02-01: queued → the worker sends it → hire sent, outbox done, one PeopleCore record, handoff_sent."""
    hid = queued_valid_hire(admin_conn)
    run_worker()
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"]) == ("sent", None) and h["sent_at"] is not None
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"]) == ("done", 1)
    assert sim_records(admin_conn, hid) == 1
    (sent,) = events_of(admin_conn, hid, "handoff_sent")
    assert sent["attempts"] == 1 and isinstance(sent["latency_ms"], (int, float)) and sent["outbox_id"] == str(row["id"])
    assert "handoff_released" not in [e for e in hire_events(admin_conn, hid)]


def test_handoff_the_record_sent_to_peoplecore_has_the_hire_and_the_candidates_name(unlocked, admin_conn):
    """FR-02-04: the core reads the hire (and the candidate's name) fresh at send time; the record the simulator keeps is that."""
    hid = queued_valid_hire(admin_conn)
    name = admin_conn.execute("select c.full_name from candidates c join hires h on h.candidate_id = c.id where h.id = %s", (hid,)).fetchone()[0]
    h = hire(admin_conn, hid)
    run_worker()
    stored = admin_conn.execute(
        "select national_id, full_name, branch_code, start_date from sim_peoplecore_workers where hire_ref::text = %s", (hid,)
    ).fetchone()
    assert stored == (h["national_id"], name, h["branch_code"], h["start_date"])


def test_handoff_a_hire_that_moved_on_is_not_sent(unlocked, admin_conn):
    """The worker's hire updates are conditional: a hire no longer queued or held is not sent, and its row ends done."""
    hid = queued_valid_hire(admin_conn)
    admin_conn.execute("update hires set status = 'cancelled' where id = %s", (hid,))  # as if something else closed it
    run_worker()
    assert hire(admin_conn, hid)["status"] == "cancelled"
    assert handoff_rows(admin_conn, hid)[0]["status"] == "done"
    assert sim_records(admin_conn, hid) == 0 and "handoff_sent" not in hire_events(admin_conn, hid)


# AC-02-04, 21: held and released -------------------------------------------------------------------


def test_handoff_held_during_the_lock_then_released(unlocked, admin_conn):
    """AC-02-04: lock on → queued, then held; no try counted, one handoff_held across rechecks, nothing sent;
    lock off → re-validated, sent, handoff_released before handoff_sent."""
    set_lock("on")
    hid = queued_valid_hire(admin_conn, "payroll_lock_demo")
    run_worker()
    recheck_held(times=3)
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"]) == ("held", "system_locked")
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"]) == ("held", 0), "a 423 never counts as a try"
    assert hire_events(admin_conn, hid).count("handoff_held") == 1, "once per hold, not once per recheck"
    assert events_of(admin_conn, hid, "handoff_held")[0]["reason"] == "system_locked"
    assert sim_records(admin_conn, hid) == 0

    set_lock("off")
    recheck_held()
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"]) == ("sent", None)
    assert sim_records(admin_conn, hid) == 1
    names = hire_events(admin_conn, hid)
    assert names.index("handoff_released") < names.index("handoff_sent")
    assert handoff_rows(admin_conn, hid)[0]["attempts"] == 1


def test_handoff_a_held_hire_is_sent_within_5s_after_the_lock_goes_off(unlocked, admin_conn):
    """AC-02-21: the worker loop in real time (no make_due); lock off → sent within 5 s, attempts 1, HELD_RETRY_SECONDS 2."""
    from app import worker

    set_lock("on")
    hid = queued_valid_hire(admin_conn, "payroll_lock_demo")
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


def test_handoff_a_held_row_is_never_dead_because_of_the_lock(unlocked, admin_conn):
    """FIX-02 for hires: ten rechecks under the lock leave attempts at 0 and the row held, never dead."""
    set_lock("on")
    hid = queued_valid_hire(admin_conn, "payroll_lock_demo")
    run_worker()
    recheck_held(times=10)
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"], row["last_error"]) == ("held", 0, None)


# AC-02-07: re-validation ------------------------------------------------------------------------------


def test_handoff_revalidates_before_sending(unlocked, admin_conn):
    """AC-02-07: held; meanwhile the ID is added to PeopleCore under another hire; lock off → rejected, nothing sent."""
    set_lock("on")
    hid = queued_valid_hire(admin_conn, "payroll_lock_demo")
    run_worker()
    assert hire(admin_conn, hid)["status"] == "held"
    set_lock("off")
    someone_else = {"hire_ref": str(uuid.uuid4()), "national_id": hire(admin_conn, hid)["national_id"], "full_name": "Other Entry",
                    "branch_code": "CB-HN-01", "start_date": "2027-01-04"}
    assert sim_api("POST", "/api/hires", json=someone_else, headers={"Idempotency-Key": "other"}).status_code == 201
    recheck_held()
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"]) == ("rejected", "national_id_duplicate_hcm")
    assert sim_records(admin_conn, hid) == 0
    assert handoff_rows(admin_conn, hid)[0]["status"] == "done"
    assert hire_events(admin_conn, hid)[-1] == "hire_rejected"


# AC-02-08: idempotency -----------------------------------------------------------------------------


def test_handoff_worker_killed_after_peoplecore_answered_sends_once(unlocked, admin_conn, peoplecore_requests):
    """AC-02-08: killed after the PeopleCore call, before `sent` is committed → the retry is try 2, replays the key, ends
    sent, and PeopleCore holds exactly one worker for the hire_ref."""
    from app import worker

    hid = queued_valid_hire(admin_conn)
    run_worker(handlers={"hire.handoff": CrashAfterSend(worker.HANDLERS["hire.handoff"])}, skip_backoff=True)
    (row,) = handoff_rows(admin_conn, hid)
    assert hire(admin_conn, hid)["status"] == "sent"
    assert (row["status"], row["attempts"]) == ("done", 2)
    assert sim_records(admin_conn, hid) == 1
    assert len([r for r in peoplecore_requests if r[1].endswith("/api/hires")]) == 2
    assert [e["attempts"] for e in events_of(admin_conn, hid, "handoff_sent")] == [2]


def test_handoff_two_worker_loops_send_each_hire_once(unlocked, admin_conn):
    """AC-02-08: two worker loops over 5 queued hires → 5 records, each once."""
    from concurrent.futures import ThreadPoolExecutor

    ids = []
    for cand in free_cb_candidates(admin_conn, 5):
        hid = an_accepted_hire(admin_conn, cand)
        assert confirm(hid, new_cccd()).status == "queued"
        ids.append(hid)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: run_worker(), range(2)))
    assert [hire(admin_conn, h)["status"] for h in ids] == ["sent"] * 5
    assert [sim_records(admin_conn, h) for h in ids] == [1] * 5
    assert [len(events_of(admin_conn, h, "handoff_sent")) for h in ids] == [1] * 5


# AC-02-09, 31: failures ------------------------------------------------------------------------------


def test_handoff_peoplecore_down_is_tried_three_times_then_failed(unlocked, admin_conn, monkeypatch):
    """AC-02-09: a closed port (real HTTP) → 3 tries → outbox dead, hire failed `retries_exhausted`, handoff_failed.
    The re-validation read is the first call to fail, so the error kept for the row is that exception's class name (a code)."""
    hid = queued_valid_hire(admin_conn)
    monkeypatch.setenv("PEOPLECORE_URL", CLOSED_URL)
    run_worker(skip_backoff=True)
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"]) == ("dead", 3)
    assert row["last_error"] == "DirectoryUnavailable"
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"]) == ("failed", "retries_exhausted")
    assert [e["reason"] for e in events_of(admin_conn, hid, "handoff_failed")] == ["retries_exhausted"]


@pytest.mark.parametrize("status", [503, 429])
def test_handoff_retryable_failure_is_tried_three_times(unlocked, admin_conn, monkeypatch, status):
    """AC-02-31: a 503 or 429 is retried: 3 requests, then dead, failed, `retries_exhausted`."""
    hid = queued_valid_hire(admin_conn)
    with peoplecore_stand_in(monkeypatch, status) as received:
        run_worker(skip_backoff=True)
    assert len(received) == 3
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"], row["last_error"]) == ("dead", 3, f"http_{status}")
    assert (hire(admin_conn, hid)["status"], hire(admin_conn, hid)["reason"]) == ("failed", "retries_exhausted")


@pytest.mark.parametrize("status", [401, 422])
def test_handoff_permanent_failure_goes_straight_to_failed_in_one_attempt(unlocked, admin_conn, monkeypatch, status):
    """AC-02-31: a 401 or 422: one request, no backoff, dead with attempts 1, hire failed `http_error`, handoff_failed."""
    hid = queued_valid_hire(admin_conn)
    with peoplecore_stand_in(monkeypatch, status) as received:
        run_worker()  # no skip_backoff: a permanent failure waits for nothing
    assert len(received) == 1
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"], row["last_error"]) == ("dead", 1, f"http_{status}")
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"]) == ("failed", "http_error")
    assert [e["reason"] for e in events_of(admin_conn, hid, "handoff_failed")] == ["http_error"]
    assert [e["outbox_id"] for e in events_of(admin_conn, hid, "handoff_failed")] == [str(row["id"])]


def test_handoff_hire_ref_conflict_fails_at_once_with_its_own_reason(unlocked, admin_conn):
    """AC-02-30: PeopleCore holds this hire_ref with other details → 409 `hire_ref_conflict`: one attempt, failed with that reason."""
    hid = queued_valid_hire(admin_conn)
    other = {"hire_ref": hid, "national_id": new_cccd(), "full_name": "Somebody Else", "branch_code": "CB-HN-02", "start_date": "2027-03-01"}
    assert sim_api("POST", "/api/hires", json=other, headers={"Idempotency-Key": "elsewhere"}).status_code == 201
    run_worker()
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"], row["last_error"]) == ("dead", 1, "hire_ref_conflict")
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"]) == ("failed", "hire_ref_conflict")
    assert [e["reason"] for e in events_of(admin_conn, hid, "handoff_failed")] == ["hire_ref_conflict"]


def test_handoff_failed_hire_retried_is_sent(unlocked, admin_conn, monkeypatch):
    """AC-02-24 (the hand-off half): failed after 3 tries; URL restored; Retry → the same row pending, attempts 0 → worker
    sends it once: sent, attempts 1, one PeopleCore record."""
    from conftest import SIMS_URL

    hid = queued_valid_hire(admin_conn)
    monkeypatch.setenv("PEOPLECORE_URL", CLOSED_URL)
    run_worker(skip_backoff=True)
    assert hire(admin_conn, hid)["status"] == "failed"
    monkeypatch.setenv("PEOPLECORE_URL", SIMS_URL)
    retry(hid)
    assert handoff_rows(admin_conn, hid)[0]["attempts"] == 0
    run_worker()
    assert hire(admin_conn, hid)["status"] == "sent"
    (row,) = handoff_rows(admin_conn, hid)
    assert (row["status"], row["attempts"]) == ("done", 1)
    assert sim_records(admin_conn, hid) == 1


# AC-02-10 (DB side): no personal data in what the worker leaves behind ------------------------------


def test_handoff_leaves_no_national_id_in_events_or_the_outbox(unlocked, admin_conn, monkeypatch):
    """AC-02-10: after a send, a hold, a failure and a permanent failure: the ID and the name are not in events,
    outbox payloads or last_error. (The whole-database scan also runs when this test ends.)"""
    hid = queued_valid_hire(admin_conn)
    nid = hire(admin_conn, hid)["national_id"]
    name = admin_conn.execute("select c.full_name from candidates c join hires h on h.candidate_id = c.id where h.id = %s", (hid,)).fetchone()[0]
    with peoplecore_stand_in(monkeypatch, 422, body=f'{{"error": "x", "echo": "{nid}"}}'.encode()):
        run_worker()
    blob = repr(admin_conn.execute("select properties from events").fetchall()) + repr(
        admin_conn.execute("select payload, last_error from outbox").fetchall())
    assert nid not in blob and name not in blob
