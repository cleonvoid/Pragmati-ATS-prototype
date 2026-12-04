"""C-02-006b: Retry and Cancel in the hires core, called directly: AC-02-24 (core), 25 (core), 27 (core), 28.

Each is one conditional `update … where id = … and status = any(…)`, so neither can race a Confirm or the worker: if the
status moved first, nothing changes and the caller gets a HireConflict (the web layer's 409). The HTTP side (buttons,
`404` / `401`, the failing-then-retried flow with a real worker) is in test_handoff_core.py and test_handoff_web.py.

Name keywords for `pytest -k`: retry, cancel.
"""

import threading
import time
import uuid

import psycopg
import pytest

from conftest import app_dsn, free_cb_candidates, handoff_rows, hire, hire_events, new_cccd, set_persona
from test_hires_core import an_accepted_hire, confirm, core, record_offer


def retry(hire_id):
    from app.core import hires

    with core() as conn:
        return hires.retry(conn, hire_id)


def cancel(hire_id):
    from app.core import hires

    with core() as conn:
        return hires.cancel(conn, hire_id)


def a_failed_hire(admin_conn) -> tuple[str, str]:
    """(hire id, candidate id) of a hire that is really failed: confirmed, then its outbox row dead after 3 tries."""
    (cand,) = free_cb_candidates(admin_conn, 1)
    hid = an_accepted_hire(admin_conn, cand)
    assert confirm(hid, new_cccd()).status == "queued"
    admin_conn.execute(
        "update outbox set status = 'dead', attempts = 3, last_error = 'RuntimeError' where payload->>'hire_id' = %s", (hid,)
    )
    admin_conn.execute("update hires set status = 'failed', reason = 'retries_exhausted' where id = %s", (hid,))
    return hid, cand


def a_hire_in(admin_conn, status: str) -> tuple[str, str]:
    (cand,) = free_cb_candidates(admin_conn, 1)
    hid = an_accepted_hire(admin_conn, cand, national_id=new_cccd())
    admin_conn.execute("update hires set status = %s where id = %s", (status, hid))
    return hid, cand


def events_named(conn, hire_id, name) -> list[dict]:
    return [r[0] for r in conn.execute(
        "select properties from events where event_name = %s and properties->>'hire_id' = %s order by id", (name, hire_id))]


# AC-02-24 (core): Retry ----------------------------------------------------------------------------


def test_retry_failed_hire_goes_back_to_the_same_outbox_row(unlocked, admin_conn):
    """AC-02-24: Retry → hire queued; the same outbox row pending, attempts 0, error cleared, due now; hire_retried."""
    hid, _ = a_failed_hire(admin_conn)
    (before,) = handoff_rows(admin_conn, hid)
    result = retry(hid)
    assert (result.hire_id, result.status, result.reason) == (hid, "queued", None)
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"], h["round"]) == ("queued", None, 1)
    (after,) = handoff_rows(admin_conn, hid)
    assert after["id"] == before["id"] and after["idempotency_key"] == before["idempotency_key"], "the same row, the same key"
    assert (after["status"], after["attempts"], after["last_error"]) == ("pending", 0, None)
    assert after["next_try_at"] <= admin_conn.execute("select now()").fetchone()[0]
    assert events_named(admin_conn, hid, "hire_retried") == [{"hire_id": hid, "outbox_id": str(before["id"])}]


@pytest.mark.parametrize("status", ["accepted", "rejected", "queued", "held", "sent", "cancelled"])
def test_retry_only_from_failed(unlocked, admin_conn, status):
    """AC-02-24: Retry from any other status → HireConflict; nothing changes, no event."""
    from app.core.hires import HireConflict

    hid, _ = a_hire_in(admin_conn, status)
    before = hire(admin_conn, hid)
    with pytest.raises(HireConflict) as caught:
        retry(hid)
    assert caught.value.code == "hire_not_failed"
    assert hire(admin_conn, hid) == before
    assert hire_events(admin_conn, hid) == []


def test_retry_a_failed_hire_whose_id_is_now_waiting_on_another_hire_is_a_conflict(unlocked, admin_conn):
    """Retry puts the hire back to queued, so the waiting-ID index applies again: if another hire has queued the same ID
    meanwhile, Retry is a HireConflict (national_id_duplicate_pending); the hire stays failed, its row stays dead."""
    from app.core.hires import HireConflict

    hid, _ = a_failed_hire(admin_conn)
    nid = hire(admin_conn, hid)["national_id"]
    (other_cand,) = free_cb_candidates(admin_conn, 1)
    other = an_accepted_hire(admin_conn, other_cand)
    assert confirm(other, nid).status == "queued"  # a failed hire doesn't block the ID, so this passes
    with pytest.raises(HireConflict) as caught:
        retry(hid)
    assert caught.value.code == "national_id_duplicate_pending"
    assert hire(admin_conn, hid)["status"] == "failed"
    assert handoff_rows(admin_conn, hid)[0]["status"] == "dead"


def test_retry_unknown_or_invisible_hire_is_not_found(unlocked, admin_conn):
    from app.core.hires import HireNotFound

    with pytest.raises(HireNotFound):
        retry(str(uuid.uuid4()))
    l9 = str(admin_conn.execute(
        "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'exec_band_L9'").fetchone()[0])
    hid = an_accepted_hire(admin_conn, l9)
    admin_conn.execute("update hires set status = 'failed' where id = %s", (hid,))
    with pytest.raises(HireNotFound):
        retry(hid)


# AC-02-25, 27 (core): Cancel ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["accepted", "rejected"])
def test_cancel_accepted_or_rejected_frees_the_candidate(unlocked, admin_conn, status):
    """AC-02-27: Cancel → cancelled, hire_cancelled; the candidate can get a new hire (AC-02-25's second half)."""
    hid, cand = a_hire_in(admin_conn, status)
    result = cancel(hid)
    assert (result.status, result.reason) == ("cancelled", None)
    assert hire(admin_conn, hid)["status"] == "cancelled"
    assert events_named(admin_conn, hid, "hire_cancelled") == [{"hire_id": hid}]
    assert record_offer(cand, new_cccd()).status == "queued"
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (cand,)).fetchone()[0] == 2


def test_cancel_failed_hire_frees_the_candidate(unlocked, admin_conn):
    """AC-02-25: a failed hire → Cancel → cancelled, hire_cancelled; then a new hire can be created for the candidate."""
    hid, cand = a_failed_hire(admin_conn)
    assert cancel(hid).status == "cancelled"
    assert events_named(admin_conn, hid, "hire_cancelled") == [{"hire_id": hid}]
    assert handoff_rows(admin_conn, hid)[0]["status"] == "dead", "the dead row stays as the record of what happened"
    assert record_offer(cand, new_cccd()).status == "queued"


@pytest.mark.parametrize(
    "status, code",
    [("queued", "hire_handed_off"), ("held", "hire_handed_off"), ("sent", "hire_closed"), ("cancelled", "hire_closed")],
)
def test_cancel_refused_once_the_hire_is_with_payroll_or_closed(unlocked, admin_conn, status, code):
    """AC-02-27: Cancel on a queued or held hire → HireConflict "Sent to PeopleCore, contact HR to reverse"; status unchanged,
    no hire_cancelled. A sent or cancelled one is closed."""
    from app.config.tenants import message_names
    from app.core.hires import HireConflict, describe

    hid, _ = a_hire_in(admin_conn, status)
    with pytest.raises(HireConflict) as caught:
        cancel(hid)
    assert caught.value.code == code
    assert hire(admin_conn, hid)["status"] == status
    assert hire_events(admin_conn, hid) == []
    assert describe("hire_handed_off", **message_names("carbon_bank")) == "Sent to PeopleCore, contact HR to reverse"


def test_cancel_unknown_or_invisible_hire_is_not_found(unlocked, admin_conn):
    from app.core.hires import HireNotFound

    with pytest.raises(HireNotFound):
        cancel(str(uuid.uuid4()))
    l9 = str(admin_conn.execute(
        "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'exec_band_L9'").fetchone()[0])
    hid = an_accepted_hire(admin_conn, l9)
    with pytest.raises(HireNotFound):
        cancel(hid)


# AC-02-28: the race guards -----------------------------------------------------------------------------


def run_while_another_transaction_holds_the_hire(hid: str, in_the_other: str, action):
    """Open a transaction that locks the hire and runs `in_the_other` (SQL) without committing; start `action(hid)` in a
    thread (it must wait for the lock); commit the other transaction; return the thread's outcome ('ok' or the exception).
    The wait is checked, not assumed: the thread must still be running before the commit."""
    outcome = []

    def worker():
        try:
            outcome.append(action(hid))
        except Exception as exc:  # the test inspects its class and code
            outcome.append(exc)

    with psycopg.connect(app_dsn()) as other:
        with other.transaction():
            set_persona(other, "carbon_bank", "cb-ta", "recruiter")
            other.execute("select 1 from hires where id = %s for update", (hid,))
            other.execute(in_the_other, (hid,))
            t = threading.Thread(target=worker)
            t.start()
            time.sleep(0.7)
            assert t.is_alive(), "the action must be waiting for the other transaction's row lock"
        # the other transaction has committed here
    t.join(timeout=10)
    assert not t.is_alive() and outcome
    return outcome[0]


def test_cancel_waits_for_a_confirm_in_flight_then_answers_conflict(unlocked, admin_conn):
    """AC-02-28: a transaction locks an accepted hire and moves it to queued (as Confirm does) without committing;
    Cancel starts meanwhile and waits; after the commit Cancel is a HireConflict, the hire is queued, no hire_cancelled."""
    from app.core.hires import HireConflict

    hid, _ = a_hire_in(admin_conn, "accepted")
    outcome = run_while_another_transaction_holds_the_hire(
        hid, "update hires set status = 'queued', round = 1 where id = %s", cancel)
    assert isinstance(outcome, HireConflict) and outcome.code == "hire_handed_off"
    assert hire(admin_conn, hid)["status"] == "queued"
    assert events_named(admin_conn, hid, "hire_cancelled") == []


def test_retry_waits_for_a_cancel_in_flight_then_answers_conflict(unlocked, admin_conn):
    """AC-02-28: a failed hire's status moves to cancelled first (uncommitted); Retry waits; after the commit Retry is a
    HireConflict, the hire stays cancelled, its outbox row stays dead, no hire_retried."""
    from app.core.hires import HireConflict

    hid, _ = a_failed_hire(admin_conn)
    outcome = run_while_another_transaction_holds_the_hire(
        hid, "update hires set status = 'cancelled' where id = %s", retry)
    assert isinstance(outcome, HireConflict) and outcome.code == "hire_not_failed"
    assert hire(admin_conn, hid)["status"] == "cancelled"
    assert handoff_rows(admin_conn, hid)[0]["status"] == "dead"
    assert events_named(admin_conn, hid, "hire_retried") == []


def test_cancel_and_retry_at_once_on_a_failed_hire_only_one_wins(unlocked, admin_conn):
    """AC-02-28: Retry and Cancel started together on a failed hire → exactly one succeeds, the other is a HireConflict,
    and the hire is in the winner's state (never both, never half)."""
    from app.core.hires import HireConflict

    hid, _ = a_failed_hire(admin_conn)
    outcomes = {}

    def run(name, fn):
        try:
            outcomes[name] = fn(hid)
        except HireConflict as exc:
            outcomes[name] = exc

    threads = [threading.Thread(target=run, args=(n, f)) for n, f in (("retry", retry), ("cancel", cancel))]
    [t.start() for t in threads]
    [t.join(timeout=10) for t in threads]
    won = [n for n, o in outcomes.items() if not isinstance(o, Exception)]
    assert len(won) == 1, outcomes
    assert hire(admin_conn, hid)["status"] == {"retry": "queued", "cancel": "cancelled"}[won[0]]
    assert len(events_named(admin_conn, hid, "hire_retried")) + len(events_named(admin_conn, hid, "hire_cancelled")) == 1


# FR-02-09: the events ----------------------------------------------------------------------------------


def test_events_handoff_failed_hire_retried_hire_cancelled_are_allowed_with_ids_and_codes_only():
    from app.core.events import check_event

    hid, oid = str(uuid.uuid4()), str(uuid.uuid4())
    check_event("handoff_failed", "worker", {"hire_id": hid, "outbox_id": oid, "reason": "retries_exhausted"})
    check_event("handoff_failed", "worker", {"hire_id": hid, "outbox_id": oid, "reason": "hire_ref_conflict"})
    check_event("hire_retried", "hires_retry", {"hire_id": hid, "outbox_id": oid})
    check_event("hire_cancelled", "hires_cancel", {"hire_id": hid})
    for name, props in (
        ("hire_cancelled", {"hire_id": hid, "national_id": "000000000001"}),
        ("hire_retried", {"hire_id": hid, "outbox_id": oid, "full_name": "A B"}),
        ("handoff_failed", {"hire_id": hid, "outbox_id": oid, "reason": "PeopleCore said 000000000001"}),
    ):
        with pytest.raises(ValueError):
            check_event(name, "x", props)
