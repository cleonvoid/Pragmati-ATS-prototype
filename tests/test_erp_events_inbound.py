"""C-03-004: roll-off in. `POST /v1/erp/events` on a real ATS process (127.0.0.1:8100), then the worker's release handler.

AC-03-01 (clinic task 3, end to end through the sims' Roll off button), AC-03-02 (202 under 500 ms with the work done
after the reply; signature, skew, body, duplicate, unknown engineer), AC-03-14 (the event bodies hold no PII).

The test process runs no worker loop of its own until `run_worker()` is called, and the Compose worker serves the demo DB,
so "at reply time" really is before the work.

AC-03-20 (task 3 as reworded Dec 4: "starting next week"; "Available from {date}", the worker on its own, 5 s).

Name keywords for `pytest -k`: erp_events, task3.
"""

import html
import json
import math
import os
import statistics
import time
import uuid

import pytest

from datetime import date, timedelta

from conftest import (candidate_row, engineer_id, erp_event, events_named, login, roll_off, run_worker, search,
                      seeded_engineer, signed_headers)


def release_rows(conn) -> list[dict]:
    cur = conn.execute("select * from outbox where kind = 'availability.released' order by created_at")
    names = [c.name for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def rolloff_date(admin_conn, erp_id: str) -> str:
    """The engineer's scheduled roll-off date, as the simulator holds it (seed: today + rolloff_in_days)."""
    return admin_conn.execute("select rolloff_date from sim_bench_engineers where erp_id = %s", (erp_id,)).fetchone()[0].isoformat()


# AC-03-01: clinic task 3 ----------------------------------------------------------------------------


def test_erp_events_task3_rolled_off_senior_go_engineer_is_found_by_pod_b(bench, client, admin_conn):
    """Pod B: Go + senior + available → nobody. Roll off ERP-ENG-111 in the simulator (which calls the real ATS process)
    → the same search finds exactly that engineer, available from the roll-off date, within 2 s of the press."""
    login(client, "silico_pod_b")
    query = {"skill": "Go", "seniority": "senior", "availability": "available"}
    assert search(client, **query) == []
    engineer = engineer_id(admin_conn, "ERP-ENG-111")

    pressed = time.monotonic()
    r = roll_off("ERP-ENG-111")
    assert r.status_code in (200, 303)
    run_worker()
    found = search(client, **query)
    assert time.monotonic() - pressed < 2.0
    assert found == [engineer]
    row = candidate_row(admin_conn, engineer)
    assert row["availability"] == "available"
    assert row["available_from"].isoformat() == rolloff_date(admin_conn, "ERP-ENG-111")
    (event,) = events_named(admin_conn, "bench_rolloff_received", candidate_id=engineer)
    assert set(event) == {"candidate_id", "outbox_id", "latency_ms"}
    html = client.get("/pool/results", params=query).text
    assert f"Available from {row['available_from'].isoformat()}" in html


# AC-03-02: the endpoint -------------------------------------------------------------------------------


def test_erp_events_ten_signed_events_each_202_under_500_ms(bench):
    times = []
    for erp_id in ["ERP-ENG-111", "ERP-ENG-136", "ERP-ENG-137", "ERP-ENG-138", "ERP-ENG-139"] * 2:
        r, ms = erp_event(erp_id, "2026-12-10")
        assert r.status_code == 202 and r.json() == {"status": "accepted"}, r.text
        times.append(ms)
    assert max(times) < 500, times
    ordered = sorted(times)
    p95 = ordered[math.ceil(0.95 * len(ordered)) - 1]  # nearest rank: with 10 calls, the 10th (the max)
    print(f"\n/v1/erp/events reply times over {len(times)} calls: max {max(times):.1f} ms, p95 {p95:.1f} ms, "
          f"median {statistics.median(times):.1f} ms, all {[round(t, 1) for t in times]}")


def test_erp_events_reply_comes_before_the_work(bench, admin_conn):
    """At the moment the 202 arrives the candidate is unchanged and the row is pending; the worker does the work."""
    engineer = engineer_id(admin_conn, "ERP-ENG-137")
    before = candidate_row(admin_conn, engineer)
    r, _ = erp_event("ERP-ENG-137", "2026-12-11")
    assert r.status_code == 202
    after_reply = candidate_row(admin_conn, engineer)
    assert (after_reply["availability"], after_reply["available_from"]) == (before["availability"], before["available_from"])
    assert [row["status"] for row in release_rows(admin_conn)] == ["pending"]
    run_worker()
    done = candidate_row(admin_conn, engineer)
    assert done["availability"] == "available" and done["available_from"].isoformat() == "2026-12-11"
    assert [row["status"] for row in release_rows(admin_conn)] == ["done"]


def test_erp_events_outbox_payload_is_source_ref_and_date_only(bench, admin_conn):
    """The payload stays ids and a date: the row's own id is not in it. The worker passes it to the handler as
    `outbox_id` (decided Dec 4 at the C-03-004 STOP), and the event names that row."""
    erp_event("ERP-ENG-138", "2026-12-12", key="9c1d8a8e-1111-4c0b-9a51-0d1b5f0a0001")
    (row,) = release_rows(admin_conn)
    assert row["idempotency_key"] == "erp-event:9c1d8a8e-1111-4c0b-9a51-0d1b5f0a0001"
    assert row["payload"] == {"source": "bench_erp", "external_ref": "ERP-ENG-138", "release_date": "2026-12-12"}
    assert row["tenant_id"] == "silico"
    run_worker()
    (event,) = events_named(admin_conn, "bench_rolloff_received", candidate_id=engineer_id(admin_conn, "ERP-ENG-138"))
    assert event["outbox_id"] == str(row["id"])


def test_erp_events_two_events_with_identical_payloads_each_complete_their_own_row(bench, admin_conn):
    """Two different event ids for the same engineer and date: two rows with the same payload. Each is done, and each
    event names its own row (the handler gets the row by id, never by its payload).

    The older row is made to look in flight (a try counted, not due yet, as after a crashed worker), so the newer one
    runs first while the older is still pending: a lookup by payload would pick the older row and name the wrong one."""
    for _ in range(2):
        r, _ = erp_event("ERP-ENG-139", "2026-12-13")
        assert r.json() == {"status": "accepted"}
    older, newer = release_rows(admin_conn)
    assert older["payload"] == newer["payload"]
    admin_conn.execute("update outbox set attempts = 1, next_try_at = now() + interval '1 hour' where id = %s", (older["id"],))
    engineer = engineer_id(admin_conn, "ERP-ENG-139")

    run_worker()  # only the newer row is due
    (first,) = events_named(admin_conn, "bench_rolloff_received", candidate_id=engineer)
    assert first["outbox_id"] == str(newer["id"])
    assert [r["status"] for r in release_rows(admin_conn)] == ["pending", "done"]

    run_worker(skip_backoff=True)  # now the older one
    rows = release_rows(admin_conn)
    assert [r["status"] for r in rows] == ["done", "done"]
    events = events_named(admin_conn, "bench_rolloff_received", candidate_id=engineer)
    assert [e["outbox_id"] for e in events] == [str(newer["id"]), str(older["id"])]


def test_erp_events_dead_roll_off_emits_rolloff_failed_shown_in_the_console(bench, client, admin_conn):
    """A roll-off whose handler fails every try: after 3 the row is dead, the candidate is unchanged, and on_dead emits
    rolloff_failed {erp_id, outbox_id, reason}, which Pod B's event console shows."""
    engineer = engineer_id(admin_conn, "ERP-ENG-137")
    before = candidate_row(admin_conn, engineer)
    erp_event("ERP-ENG-137", "2026-12-11")
    fail_release_three_times()
    (row,) = release_rows(admin_conn)
    assert (row["status"], row["attempts"]) == ("dead", 3)
    (event,) = events_named(admin_conn, "rolloff_failed")
    assert event == {"erp_id": "ERP-ENG-137", "outbox_id": str(row["id"]), "reason": "retries_exhausted"}
    after = candidate_row(admin_conn, engineer)
    assert (after["availability"], after["available_from"]) == (before["availability"], before["available_from"])
    login(client, "silico_pod_b")
    console = html.unescape(client.get("/events/recent").text)
    assert "rolloff_failed" in console and "ERP-ENG-137" in console and str(row["id"]) in console


def test_worker_passes_outbox_id_only_to_handlers_that_ask_for_it():
    """Rows 01 and 02's handlers take (conn, payload) and are called exactly so."""
    from app import worker
    from app.core.outbox import Claimed

    row = Claimed(id="11111111-1111-4111-8111-111111111111", kind="k", payload={"x": 1}, attempts=0)
    seen = []

    class Old:
        def run_job(self, conn, payload):
            seen.append(("old", payload))

    class New:
        def run_job(self, conn, payload, outbox_id=None):
            seen.append(("new", payload, outbox_id))

    worker.call(Old().run_job, None, row)
    worker.call(New().run_job, None, row)
    assert seen == [("old", {"x": 1}), ("new", {"x": 1}, row.id)]


def test_erp_events_same_key_twice_is_accepted_then_duplicate_and_one_event(bench, admin_conn):
    key = str(uuid.uuid4())
    first, _ = erp_event("ERP-ENG-139", "2026-12-13", key=key)
    again, _ = erp_event("ERP-ENG-139", "2026-12-13", key=key)
    assert (first.json(), again.json()) == ({"status": "accepted"}, {"status": "duplicate"})
    assert (first.status_code, again.status_code) == (202, 202)
    assert len(release_rows(admin_conn)) == 1
    run_worker()
    assert len(events_named(admin_conn, "bench_rolloff_received", candidate_id=engineer_id(admin_conn, "ERP-ENG-139"))) == 1


def test_erp_events_unknown_engineer_is_202_then_engineer_unknown_and_nothing_changes(bench, admin_conn):
    before = admin_conn.execute("select count(*) from candidates where availability = 'available'").fetchone()[0]
    r, _ = erp_event("ERP-ENG-999", "2026-12-14")
    assert r.status_code == 202
    run_worker()
    (event,) = events_named(admin_conn, "bench_rolloff_received", reason="engineer_unknown")
    assert "candidate_id" not in event and "outbox_id" in event
    assert admin_conn.execute("select count(*) from candidates where availability = 'available'").fetchone()[0] == before


@pytest.mark.parametrize("case", ["wrong_secret", "outbound_secret", "changed_key", "no_headers", "no_signature"])
def test_erp_events_bad_signature_is_401_and_enqueues_nothing(bench, admin_conn, case):
    body = json.dumps({"type": "engineer.rolled_off", "erp_id": "ERP-ENG-111", "release_date": "2026-12-10"}).encode()
    key = str(uuid.uuid4())
    headers = {
        "wrong_secret": signed_headers("not-the-secret", key, body),
        "outbound_secret": signed_headers(os.environ["BENCH_ERP_WEBHOOK_SECRET"], key, body),
        "changed_key": dict(signed_headers(os.environ["BENCH_ERP_EVENTS_SECRET"], key, body), **{"Idempotency-Key": str(uuid.uuid4())}),
        "no_headers": {"Content-Type": "application/json"},
        "no_signature": {k: v for k, v in signed_headers(os.environ["BENCH_ERP_EVENTS_SECRET"], key, body).items()
                         if k != "X-Pragmati-Signature"},
    }[case]
    r, _ = erp_event("", "", body=body, headers=headers)
    assert r.status_code == 401 and r.json() == {"error": "bad_signature"}
    assert release_rows(admin_conn) == []


@pytest.mark.parametrize("skew", [301, -301])
def test_erp_events_clock_skew_is_401(bench, admin_conn, skew):
    r, _ = erp_event("ERP-ENG-111", "2026-12-10", ts=int(time.time()) + skew)
    assert r.status_code == 401 and r.json() == {"error": "clock_skew"}
    assert release_rows(admin_conn) == []


@pytest.mark.parametrize("case", ["unknown_type", "bad_date", "key_not_uuid", "not_json", "erp_id_free_text"])
def test_erp_events_signed_but_bad_body_is_422_without_values(bench, admin_conn, case):
    key = "not-a-uuid-SECRET" if case == "key_not_uuid" else str(uuid.uuid4())
    body = {
        "unknown_type": json.dumps({"type": "engineer.exploded", "erp_id": "ERP-ENG-111", "release_date": "2026-12-10"}),
        "bad_date": json.dumps({"type": "engineer.rolled_off", "erp_id": "ERP-ENG-111", "release_date": "soon-SECRET"}),
        "key_not_uuid": json.dumps({"type": "engineer.rolled_off", "erp_id": "ERP-ENG-111", "release_date": "2026-12-10"}),
        "not_json": "{SECRET",
        "erp_id_free_text": json.dumps({"type": "engineer.rolled_off", "erp_id": "SECRET Nguyen +84901234567", "release_date": "2026-12-10"}),
    }[case].encode()
    r, _ = erp_event("", "", body=body, headers=signed_headers(os.environ["BENCH_ERP_EVENTS_SECRET"], key, body))
    assert r.status_code == 422 and r.json()["error"] == "invalid_event"
    assert "SECRET" not in r.text
    assert release_rows(admin_conn) == []


def test_erp_events_route_is_in_the_openapi(ats_server):
    import httpx

    from conftest import ATS_BASE

    paths = httpx.get(f"{ATS_BASE}/openapi.json", timeout=5).json()["paths"]
    assert "post" in paths["/v1/erp/events"]


# AC-03-14: no PII in what crosses ---------------------------------------------------------------------


def test_erp_events_roll_off_body_holds_no_personal_data(bench, admin_conn):
    """The roll-off event is ids and a date. The ATS's stored payload is checked in test_erp_events_outbox_payload_*;
    here the name, email and phone of the engineer are not in anything the release wrote."""
    e = seeded_engineer("ERP-ENG-111")
    roll_off("ERP-ENG-111")
    run_worker()
    stored = json.dumps([r["payload"] for r in release_rows(admin_conn)]) + json.dumps(
        events_named(admin_conn, "bench_rolloff_received"))
    for value in (e["name"], e["email"], e["phone"]):
        assert value not in stored


# AC-03-20: clinic task 3 as reworded ("starting next week") ---------------------------------------------


class WorkerLoop:
    """The worker loop running on its own in a thread (real time, no run_worker / make_due), like the Compose service."""

    def __init__(self):
        import threading

        from app import worker

        self.stop = threading.Event()

        def loop():
            while not self.stop.is_set():
                if not worker.run_once():
                    time.sleep(worker.IDLE_SECONDS)

        self.thread = threading.Thread(target=loop, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(timeout=10)


def test_task3_reworded_available_from_date_within_5_s(bench, client, admin_conn):
    """Roll off ERP-ENG-111 (seeded 3 days ahead) with the worker loop running on its own → within 5 s Pod B's
    Go / senior / available search shows the engineer with "Available from <release date>"; so does the profile."""
    login(client, "silico_pod_b")
    query = {"skill": "Go", "seniority": "senior", "availability": "available"}
    engineer = engineer_id(admin_conn, "ERP-ENG-111")
    release = rolloff_date(admin_conn, "ERP-ENG-111")
    assert release == (date.today() + timedelta(days=3)).isoformat()
    with WorkerLoop():
        pressed = time.monotonic()
        assert roll_off("ERP-ENG-111").status_code in (200, 303)
        while search(client, **query) != [engineer]:
            assert time.monotonic() - pressed < 5.0, "not in Pod B's search within 5 s"
            time.sleep(0.1)
    html = client.get("/pool/results", params=query).text
    assert f"Available from {release}" in html
    assert f"Available from {release}" in client.get(f"/candidates/{engineer}").text


def test_task3_reworded_engineer_rolling_off_in_30_days_is_in_the_available_results(bench, client, admin_conn):
    """The "available" filter finds an engineer whose roll-off event came with a release date 30 days ahead."""
    in_30 = (date.today() + timedelta(days=30)).isoformat()
    r, _ = erp_event("ERP-ENG-138", in_30)
    assert r.status_code == 202
    run_worker()
    login(client, "silico_pod_b")
    engineer = engineer_id(admin_conn, "ERP-ENG-138")
    query = {"skill": "iOS", "seniority": "senior", "availability": "available"}
    assert engineer in search(client, **query)
    assert f"Available from {in_30}" in client.get("/pool/results", params=query).text


# The integration context (C-03-004 STOP): what app.role = 'integration' can see ------------------------------------


def test_integration_context_cannot_read_exec_band_l9_or_pod_notes(fresh_db, admin_conn):
    """integration_tx (pragmati_app, a tenant, no pod, role 'integration') is what POST /v1/erp/events enqueues with.
    It sees no exec_band_L9 candidate (only hr_exec and the worker do) and no pod note, and can't write one."""
    from psycopg import errors

    from app.db.session import integration_tx

    assert admin_conn.execute("select count(*) from candidates where confidentiality_tier = 'exec_band_L9'").fetchone()[0] >= 1
    for tenant_id in ("carbon_bank", "silico"):
        assert admin_conn.execute("select count(*) from pod_notes where tenant_id = %s", (tenant_id,)).fetchone()[0] >= 1
        with integration_tx(tenant_id) as conn:
            assert conn.execute("select count(*) from candidates where confidentiality_tier <> 'standard'").fetchone()[0] == 0
            assert conn.execute("select count(*) from pod_notes").fetchone()[0] == 0
            assert conn.execute("select count(*) from hires").fetchone()[0] == 0  # hires are pod-private too
    with pytest.raises(errors.InsufficientPrivilege):
        with integration_tx("silico") as conn:
            conn.execute("insert into pod_notes (tenant_id, pod_id, body) values ('silico', 'pod-a', 'x')")


# Resend recovers a dead roll-off (C-03-004 STOP) --------------------------------------------------------------------


def fail_release_three_times():
    """Run the worker with a release handler that fails every try, until the roll-off's row is dead."""
    from app import worker
    from app.core import outbox

    class FailingRelease(worker.AvailabilityRelease):
        def run_job(self, conn, payload, outbox_id=None):
            raise outbox.Retry("timeout")

    run_worker({"availability.released": FailingRelease()}, skip_backoff=True)


def test_resend_of_a_dead_roll_off_requeues_it_and_the_engineer_is_found_within_5_s(bench, client, admin_conn):
    """Roll off ERP-ENG-111 → its work fails 3 times → dead, rolloff_failed. Resend in the simulator (the same event id)
    → the ATS answers requeued: the same row is reset, rolloff_requeued; with the worker loop running, Pod B's search
    finds the engineer within 5 s of the press."""
    login(client, "silico_pod_b")
    query = {"skill": "Go", "seniority": "senior", "availability": "available"}
    engineer = engineer_id(admin_conn, "ERP-ENG-111")
    assert roll_off("ERP-ENG-111").status_code in (200, 303)
    fail_release_three_times()
    (row,) = release_rows(admin_conn)
    assert (row["status"], row["attempts"]) == ("dead", 3)
    assert len(events_named(admin_conn, "rolloff_failed", erp_id="ERP-ENG-111")) == 1
    assert search(client, **query) == []

    with WorkerLoop():
        pressed = time.monotonic()
        assert roll_off("ERP-ENG-111").status_code in (200, 303)  # Resend: the simulator reuses the event id
        while search(client, **query) != [engineer]:
            assert time.monotonic() - pressed < 5.0, "not in Pod B's search within 5 s of Resend"
            time.sleep(0.1)
    (again,) = release_rows(admin_conn)  # the same row, not a new one
    assert (again["id"], again["status"], again["attempts"], again["last_error"]) == (row["id"], "done", 1, None)
    assert events_named(admin_conn, "rolloff_requeued") == [{"erp_id": "ERP-ENG-111", "outbox_id": str(row["id"])}]
    (received,) = events_named(admin_conn, "bench_rolloff_received", candidate_id=engineer)
    assert received["outbox_id"] == str(row["id"])


def test_resend_answers_requeued_once_then_duplicate(bench, admin_conn):
    key = str(uuid.uuid4())
    erp_event("ERP-ENG-136", "2026-12-10", key=key)
    fail_release_three_times()
    first, _ = erp_event("ERP-ENG-136", "2026-12-10", key=key)
    again, _ = erp_event("ERP-ENG-136", "2026-12-10", key=key)  # the row is pending now: an ordinary duplicate
    assert (first.status_code, first.json()) == (202, {"status": "requeued"})
    assert (again.status_code, again.json()) == (202, {"status": "duplicate"})
    (row,) = release_rows(admin_conn)
    assert (row["status"], row["attempts"], row["last_error"]) == ("pending", 0, None)
    assert len(events_named(admin_conn, "rolloff_requeued")) == 1


def test_resend_of_a_dead_roll_off_with_another_body_is_409_and_changes_nothing(bench, admin_conn):
    key = str(uuid.uuid4())
    erp_event("ERP-ENG-136", "2026-12-10", key=key)
    fail_release_three_times()
    (before,) = release_rows(admin_conn)
    r, _ = erp_event("ERP-ENG-136", "2026-12-24", key=key)  # same id, another date
    assert (r.status_code, r.json()) == (409, {"error": "event_mismatch"})
    assert "2026-12-24" not in r.text
    (after,) = release_rows(admin_conn)
    assert (after["status"], after["attempts"], after["payload"]) == ("dead", 3, before["payload"])
    assert events_named(admin_conn, "rolloff_requeued") == []


def test_resend_of_a_dead_roll_off_still_needs_a_valid_signature(bench, admin_conn):
    key = str(uuid.uuid4())
    erp_event("ERP-ENG-136", "2026-12-10", key=key)
    fail_release_three_times()
    r, _ = erp_event("ERP-ENG-136", "2026-12-10", key=key, secret="not-the-secret")
    assert (r.status_code, r.json()) == (401, {"error": "bad_signature"})
    (row,) = release_rows(admin_conn)
    assert row["status"] == "dead"
    assert events_named(admin_conn, "rolloff_requeued") == []


def test_resend_of_a_done_roll_off_stays_duplicate_and_changes_nothing(bench, admin_conn):
    key = str(uuid.uuid4())
    erp_event("ERP-ENG-136", "2026-12-10", key=key)
    run_worker()
    r, _ = erp_event("ERP-ENG-136", "2026-12-10", key=key)
    assert (r.status_code, r.json()) == (202, {"status": "duplicate"})
    (row,) = release_rows(admin_conn)
    assert (row["status"], row["attempts"]) == ("done", 1)
