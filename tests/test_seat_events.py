"""C-10-002: Silico seats from the Bench ERP become open requisitions (SPEC-10 FR-10-09…11; SI-F1).

Real HTTP to the test ATS process (the `bench` fixture), then the worker. AC-10-06, 07, 09, 10, 13, 14.
The contract: body {"type": "seat.opened", "seat_id": "ERP-SEAT-0001", "pod_id", "title", "headcount"}; outbox kind
requisition.seat_opened, key "erp-event:<event id>"; the simulator's Open seat is POST /sim/bench-erp/seats (form pod_id,
title, headcount), 303 back to its page, which shows the ATS's answer.

Name keywords for `pytest -k`: seat_events.
"""

import uuid

import httpx
import pytest

from conftest import BENCH_URL, erp_event, events_named, login, run_worker, seat_body, seat_event, signed_headers, sim_cookie


def seat_requisitions(admin, seat_id: str) -> list[tuple]:
    return admin.execute(
        "select tenant_id, pod_id, status, source, branch_code from requisitions where external_ref = %s", (seat_id,)
    ).fetchall()


def test_seat_events_one_event_makes_one_open_requisition_in_that_pod(bench, admin_conn):
    r, ms = seat_event(seat_id="ERP-SEAT-0101", pod_id="pod-a")
    assert (r.status_code, r.json()) == (202, {"status": "accepted"}), r.text
    assert ms < 500
    run_worker()
    assert seat_requisitions(admin_conn, "ERP-SEAT-0101") == [("silico", "pod-a", "open", "erp", None)]
    (rid,) = [str(x) for (x,) in admin_conn.execute("select id from requisitions where external_ref = 'ERP-SEAT-0101'")]
    assert len(events_named(admin_conn, "requisition_opened", requisition_id=rid)) == 1


def test_seat_events_same_event_id_is_a_duplicate_and_same_seat_makes_one(bench, admin_conn):
    key = str(uuid.uuid4())
    assert seat_event(key=key, seat_id="ERP-SEAT-0102")[0].json() == {"status": "accepted"}
    assert seat_event(key=key, seat_id="ERP-SEAT-0102")[0].json() == {"status": "duplicate"}
    assert seat_event(seat_id="ERP-SEAT-0102")[0].json() == {"status": "accepted"}  # a new event id, the same seat
    run_worker()
    assert len(seat_requisitions(admin_conn, "ERP-SEAT-0102")) == 1
    assert len(events_named(admin_conn, "requisition_seat_duplicate")) == 1


@pytest.mark.parametrize("fields, bad", [
    ({"seat_id": "SEAT-1"}, "seat_id"), ({"seat_id": "ERP-SEAT-12"}, "seat_id"), ({"pod_id": "pod-z"}, "pod_id"),
    ({"pod_id": "cb-ta"}, "pod_id"), ({"title": ""}, "title"), ({"title": "x" * 121}, "title"),
    ({"title": "Line\nbreak"}, "title"), ({"headcount": 0}, "headcount"), ({"headcount": 51}, "headcount"),
    ({"headcount": "3"}, "headcount"), ({"type": "seat.closed"}, "type"),
], ids=lambda v: str(v)[:24])
def test_seat_events_invalid_bodies_are_422_naming_the_field(bench, admin_conn, fields, bad):
    r, _ = seat_event(**fields)
    assert r.status_code == 422, r.text
    assert r.json()["error"] == "invalid_event" and bad in r.json()["fields"], r.json()
    for value in fields.values():
        if isinstance(value, str) and len(value) > 3:
            assert value not in r.text, "the error echoes a value"
    assert admin_conn.execute("select count(*) from outbox where kind = 'requisition.seat_opened'").fetchone()[0] == 0


def test_seat_events_bad_signature_is_401(bench, admin_conn):
    body = seat_body(seat_id="ERP-SEAT-0103")
    headers = signed_headers("not-the-secret", str(uuid.uuid4()), body)
    r, _ = erp_event("", "", body=body, headers=headers)
    assert (r.status_code, r.json()) == (401, {"error": "bad_signature"})
    assert seat_requisitions(admin_conn, "ERP-SEAT-0103") == []


def test_seat_events_only_that_pod_sees_the_requisition(bench, client, admin_conn):
    seat_event(seat_id="ERP-SEAT-0104", pod_id="pod-a")
    run_worker()
    (rid,) = [str(x) for (x,) in admin_conn.execute("select id from requisitions where external_ref = 'ERP-SEAT-0104'")]
    login(client, "silico_pod_a")
    assert rid in client.get("/requisitions").text
    login(client, "silico_pod_b")
    assert rid not in client.get("/requisitions").text
    assert client.get(f"/requisitions/{rid}").status_code == 404


def test_seat_events_title_stays_out_of_events(bench, admin_conn):
    title = "Probe Seat Title 5521"
    seat_event(seat_id="ERP-SEAT-0105", title=title)
    run_worker()
    assert len(seat_requisitions(admin_conn, "ERP-SEAT-0105")) == 1, "the seat was processed (else this proves nothing)"
    assert admin_conn.execute("select count(*) from events where properties::text like %s or tenant_context::text like %s",
                              (f"%{title}%", f"%{title}%")).fetchone()[0] == 0


def test_seat_events_integration_role_inserts_seat_rows_but_never_a_hand_off(seeded_db):
    from psycopg import errors

    from test_integration_role import integration_conn

    with integration_conn() as conn:
        conn.execute("insert into outbox (tenant_id, kind, idempotency_key, payload) values "
                     "('silico', 'requisition.seat_opened', %s, '{}')", (f"erp-event:{uuid.uuid4()}",))
        conn.rollback()
    with integration_conn() as conn:
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("insert into outbox (tenant_id, kind, idempotency_key, payload) values "
                         "('silico', 'hire.handoff', %s, '{}')", (str(uuid.uuid4()),))
    with integration_conn() as conn:
        assert conn.execute("select count(*) from outbox where kind = 'hire.handoff'").fetchone()[0] == 0


def test_seat_events_simulator_open_seat_reaches_the_pod(bench, admin_conn):
    """AC-10-14 (the automated half; H-10-005-1 is the browser half)."""
    r = httpx.post(f"{BENCH_URL}/seats", data={"pod_id": "pod-a", "title": "Go engineer", "headcount": "2"},
                   cookies=sim_cookie("silico_pod_a"), timeout=10, follow_redirects=True)
    assert r.status_code == 200
    assert "202 in" in r.text
    run_worker()
    assert admin_conn.execute("select count(*) from requisitions where source = 'erp' and pod_id = 'pod-a'"
                              " and status = 'open'").fetchone()[0] >= 1


def fail_seat_three_times():
    """Run the worker with a seat handler that fails every try, until the seat's row is dead."""
    from app import worker
    from app.core import outbox

    class FailingSeat(worker.SeatOpened):
        def run_job(self, conn, payload, outbox_id=None):
            raise outbox.Retry("timeout")

    run_worker({"requisition.seat_opened": FailingSeat()}, skip_backoff=True)


def test_seat_events_dead_seat_emits_failed_and_a_resend_requeues_it(bench, admin_conn):
    """C-14-009 (AC-14-10): the two seat events no other test produced. 3 failed tries → dead, `requisition_seat_failed`
    and no requisition; the same event id again → `requeued`, `requisition_seat_requeued`, and the real worker then opens it."""
    key = str(uuid.uuid4())
    assert seat_event(key=key, seat_id="ERP-SEAT-0140")[0].json() == {"status": "accepted"}
    fail_seat_three_times()
    (row,) = admin_conn.execute("select id::text, status, attempts from outbox where kind = 'requisition.seat_opened'"
                                " and idempotency_key = %s", (f"erp-event:{key}",)).fetchall()
    assert (row[1], row[2]) == ("dead", 3)
    assert events_named(admin_conn, "requisition_seat_failed") == [
        {"seat_id": "ERP-SEAT-0140", "outbox_id": row[0], "reason": "retries_exhausted"}]
    assert seat_requisitions(admin_conn, "ERP-SEAT-0140") == []

    assert seat_event(key=key, seat_id="ERP-SEAT-0140")[0].json() == {"status": "requeued"}
    assert events_named(admin_conn, "requisition_seat_requeued") == [{"seat_id": "ERP-SEAT-0140", "outbox_id": row[0]}]
    run_worker()
    assert seat_requisitions(admin_conn, "ERP-SEAT-0140") == [("silico", "pod-a", "open", "erp", None)]
