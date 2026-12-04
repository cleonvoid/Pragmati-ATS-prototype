"""C-03-005 (and C-03-007 for the failure path): the placement webhook out, through the real worker loop and real HTTP to
the test sims process.

AC-03-03 (the delivered half), AC-03-04 (content and signature, computed here), AC-03-06 (3 tries, dead, webhook_alert,
Retry), AC-03-07 (permanent 401; the retryable map against a real-HTTP stand-in), AC-03-15 (events from config, the
adapters hold no DB), AC-03-19 (a latency_ms log line for every attempt).

The same-transaction side of a placement (withdraw, placed, availability) is in test_placement_lock.py (C-03-006).

Name keywords for `pytest -k`: delivery, signature, replay, retryable, failure, latency.
"""

import json
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import (CLOSED_URL, bench_post, engineer_id, events_named, hire, login, make_due, place, run_worker,
                      seeded_engineer, set_fail_next, sign)

LATENCY = re.compile(r"latency_ms=(\d+)")


def placed_hire(client, admin_conn, erp_id="ERP-ENG-136", persona="silico_pod_a", start_date="2027-01-04") -> str:
    """Record a placement through the page's route and return the new hire's id."""
    login(client, persona)
    cid = engineer_id(admin_conn, erp_id)
    r = place(client, cid, start_date)
    assert r.status_code == 303, r.text
    return str(admin_conn.execute(
        "select id from hires where candidate_id = %s order by created_at desc limit 1", (cid,)).fetchone()[0])


def outbox_row(conn, hire_id: str) -> dict:
    cur = conn.execute("select * from outbox where kind = 'hire.handoff' and payload->>'hire_id' = %s", (hire_id,))
    names = [c.name for c in cur.description]
    return dict(zip(names, cur.fetchone()))


def erp_records(conn, hire_id: str) -> int:
    return conn.execute(
        "select count(*) from sim_webhook_log where hire_ref::text = %s and status_code = 201", (hire_id,)).fetchone()[0]


def attempt_lines(text: str, outbox_id: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("worker:") and outbox_id in line and "attempt" in line]


# AC-03-03 (delivered), AC-03-15: config picks the adapters and the event names -----------------------------


def test_delivery_silico_tenant_config_has_hand_off_adapters():
    from app.config import tenants

    assert tenants.TENANTS["silico"]["hire_handoff"] is True
    assert tenants.handoff_events("silico") == {"sent": "webhook_delivered", "failed": "webhook_alert"}
    assert tenants.handoff_events("carbon_bank") == {"sent": "handoff_sent", "failed": "handoff_failed"}
    assert tenants.locks_candidate("silico") is True and tenants.locks_candidate("carbon_bank") is False
    assert type(tenants.adapter("silico", "hcm_directory")).__name__ == "NoHcmDirectory"
    assert type(tenants.adapter("silico", "hiring_events")).__name__ == "BenchErpEvents"


def test_delivery_no_hcm_directory_is_valid_without_fields():
    from app.adapters.silico import NoHcmDirectory

    assert NoHcmDirectory().check_hire(None, None, str(uuid.uuid4())).ok is True


def test_delivery_placement_is_sent_once_with_webhook_delivered(bench, client, admin_conn, capsys):
    hid = placed_hire(client, admin_conn)
    assert hire(admin_conn, hid)["status"] == "queued"
    run_worker()
    h, row = hire(admin_conn, hid), outbox_row(admin_conn, hid)
    assert (h["status"], row["status"], row["attempts"]) == ("sent", "done", 1)
    assert erp_records(admin_conn, hid) == 1
    (delivered,) = events_named(admin_conn, "webhook_delivered", hire_id=hid)
    assert set(delivered) == {"hire_id", "outbox_id", "attempts", "latency_ms"}
    assert delivered["attempts"] == 1 and delivered["outbox_id"] == str(row["id"])
    assert delivered["latency_ms"] < 500
    assert events_named(admin_conn, "handoff_sent", hire_id=hid) == []
    # AC-03-19: the attempt has a log line with its latency
    lines = attempt_lines(capsys.readouterr().out, str(row["id"]))
    assert len(lines) == 1 and LATENCY.search(lines[0])


def test_delivery_payload_in_the_outbox_is_hire_id_only(bench, client, admin_conn):
    hid = placed_hire(client, admin_conn)
    assert outbox_row(admin_conn, hid)["payload"] == {"hire_id": hid}
    assert outbox_row(admin_conn, hid)["idempotency_key"] == f"handoff:{hid}:1"


# AC-03-04: content and signature ---------------------------------------------------------------------------


def test_signature_and_content_of_the_webhook(bench, client, admin_conn, bench_requests):
    hid = placed_hire(client, admin_conn, start_date="2027-01-11")
    run_worker()
    (req,) = [r for r in bench_requests if r["path"].endswith("/api/placements")]
    headers, raw = req["headers"], req["body"]
    ts = int(headers["x-pragmati-timestamp"])
    assert abs(time.time() - ts) <= 5
    assert headers["idempotency-key"] == f"handoff:{hid}:1"
    assert headers["x-pragmati-signature"] == sign(os.environ["BENCH_ERP_WEBHOOK_SECRET"], ts, headers["idempotency-key"], raw)
    body = json.loads(raw)
    assert set(body) == {"type", "hire_ref", "candidate_id", "erp_id", "pod_id", "start_date"}
    assert body == {"type": "placement.confirmed", "hire_ref": hid, "candidate_id": engineer_id(admin_conn, "ERP-ENG-136"),
                    "erp_id": "ERP-ENG-136", "pod_id": "pod-a", "start_date": "2027-01-11"}
    assert body["start_date"] == hire(admin_conn, hid)["start_date"].isoformat()


def test_signature_body_holds_no_personal_data(bench, client, admin_conn, bench_requests):
    e = seeded_engineer("ERP-ENG-136")
    placed_hire(client, admin_conn)
    run_worker()
    sent = b"".join(r["body"] + json.dumps(r["headers"]).encode() for r in bench_requests).decode()
    for value in (e["name"], e["email"], e["phone"], "+84" + e["phone"][1:]):
        assert value not in sent


def test_replay_of_a_captured_webhook_with_another_key_is_401(bench, client, admin_conn, bench_requests):
    """AC-03-04 (Hoang, Q1): the ATS's own request, replayed with a changed Idempotency-Key, is refused."""
    placed_hire(client, admin_conn)
    run_worker()
    (req,) = [r for r in bench_requests if r["path"].endswith("/api/placements")]
    headers = {k: v for k, v in req["headers"].items() if k in ("x-pragmati-timestamp", "x-pragmati-signature", "content-type")}
    headers["Idempotency-Key"] = f"handoff:{uuid.uuid4()}:1"
    r = bench_post(req["body"], headers=headers)
    assert r.status_code == 401 and r.json() == {"error": "bad_signature"}


# AC-03-06 / C-03-007: the failure path -------------------------------------------------------------------------


def test_failure_three_tries_then_dead_and_webhook_alert(bench, client, admin_conn, capsys):
    set_fail_next("on")
    hid = placed_hire(client, admin_conn)
    started = time.monotonic()
    run_worker(wait_backoff=True)  # real backoff: tries at ~0 s, ~1 s, ~3 s
    elapsed = time.monotonic() - started
    h, row = hire(admin_conn, hid), outbox_row(admin_conn, hid)
    assert (row["status"], row["attempts"]) == ("dead", 3)
    assert (h["status"], h["reason"]) == ("failed", "retries_exhausted")
    assert 2.5 <= elapsed < 6, elapsed
    # Each try's arrival at the ERP, from the simulator's own log: 503 three times, ~1 s then ~2 s apart.
    tries = admin_conn.execute(
        "select status_code, extract(epoch from received_at - min(received_at) over ())::float from sim_webhook_log "
        "where idempotency_key like %s order by received_at", (f"handoff:{hid}:%",)).fetchall()
    assert [code for code, _ in tries] == [503, 503, 503], tries
    offsets = [at for _, at in tries]
    assert 0.9 <= offsets[1] < 1.6 and 2.9 <= offsets[2] < 3.8, offsets
    (alert,) = events_named(admin_conn, "webhook_alert", hire_id=hid)
    assert alert == {"hire_id": hid, "outbox_id": str(row["id"]), "attempts": 3, "reason": "retries_exhausted"}
    assert events_named(admin_conn, "handoff_failed", hire_id=hid) == []
    assert erp_records(admin_conn, hid) == 0
    lines = attempt_lines(capsys.readouterr().out, str(row["id"]))
    assert len(lines) == 3 and all(LATENCY.search(line) for line in lines), lines


def test_failure_retry_after_the_toggle_runs_out_is_delivered_once(bench, client, admin_conn):
    set_fail_next("on")
    hid = placed_hire(client, admin_conn)
    run_worker(skip_backoff=True)
    assert hire(admin_conn, hid)["status"] == "failed"
    r = client.post(f"/hires/{hid}/retry", follow_redirects=False)
    assert r.status_code == 200, r.text
    run_worker()
    assert hire(admin_conn, hid)["status"] == "sent"
    assert erp_records(admin_conn, hid) == 1
    assert len(events_named(admin_conn, "webhook_delivered", hire_id=hid)) == 1


# AC-03-07: permanent failures and the retryable map ---------------------------------------------------------


def test_retryable_wrong_secret_is_permanent_after_one_try(bench, client, admin_conn, monkeypatch):
    monkeypatch.setenv("BENCH_ERP_WEBHOOK_SECRET", "a-different-secret")
    hid = placed_hire(client, admin_conn)
    started = time.monotonic()
    run_worker()
    assert time.monotonic() - started < 1.0  # no backoff wait
    h, row = hire(admin_conn, hid), outbox_row(admin_conn, hid)
    assert (row["status"], row["attempts"]) == ("dead", 1)
    assert h["status"] == "failed"
    (alert,) = events_named(admin_conn, "webhook_alert", hire_id=hid)
    assert alert["reason"] == "bad_signature" and alert["attempts"] == 1


@contextmanager
def bench_stand_in(monkeypatch, status: int, body: bytes = b"{}", delay: float = 0.0):
    """A small real HTTP server in place of the Bench ERP: every placement gets `status` (after `delay` seconds)."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            time.sleep(delay)
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("BENCH_ERP_URL", f"http://127.0.0.1:{server.server_address[1]}/sim/bench-erp")
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()


def a_delivery():
    from app.adapters.silico import BenchErpEvents

    payload = {"hire_id": str(uuid.uuid4()), "candidate_id": str(uuid.uuid4()), "full_name": "Not Sent",
               "national_id": None, "branch_code": None, "start_date": "2027-01-04", "pod_id": "pod-a",
               "external_refs": {"bench_erp": "ERP-ENG-136"}}
    return BenchErpEvents().send("hire.handoff", payload, f"handoff:{payload['hire_id']}:1")


@pytest.mark.parametrize("status", [500, 502, 503, 504, 429])
def test_retryable_5xx_and_429(monkeypatch, status):
    with bench_stand_in(monkeypatch, status):
        d = a_delivery()
    assert (d.status, d.retryable, d.detail) == ("failed", True, f"http_{status}")


@pytest.mark.parametrize("status", [400, 401, 404, 409, 422])
def test_retryable_other_4xx_are_permanent(monkeypatch, status):
    body = b'{"error": "bad_signature"}' if status == 401 else b"{}"
    with bench_stand_in(monkeypatch, status, body=body):
        d = a_delivery()
    assert (d.status, d.retryable) == ("failed", False)
    assert d.detail == ("bad_signature" if status == 401 else f"http_{status}")


def test_retryable_timeout_and_unreachable(monkeypatch):
    from app.adapters.silico import bench_erp

    monkeypatch.setattr(bench_erp, "TIMEOUT_SECONDS", 0.3)
    with bench_stand_in(monkeypatch, 201, delay=1.0):
        d = a_delivery()
    assert (d.status, d.retryable, d.detail) == ("failed", True, "timeout")
    monkeypatch.setenv("BENCH_ERP_URL", CLOSED_URL)
    d = a_delivery()
    assert (d.status, d.retryable, d.detail) == ("failed", True, "unreachable")


def test_retryable_2xx_is_delivered_with_a_latency(monkeypatch):
    for ok in (200, 201):
        with bench_stand_in(monkeypatch, ok):
            d = a_delivery()
        assert (d.status, d.retryable) == ("delivered", False)
        assert isinstance(d.latency_ms, int) and d.latency_ms >= 0


# AC-03-15: architecture -------------------------------------------------------------------------------------------


def test_delivery_adapters_scan_covers_the_silico_adapter():
    from test_adapters_no_db import ADAPTERS, find_db_use, outbound_modules

    assert "bench_erp.py" in {p.name for p in outbound_modules(ADAPTERS)}
    assert find_db_use(ADAPTERS) == []


def test_delivery_core_reads_no_tenant_config():
    """The core gets flags and event names as arguments (PLAN-03): app/core/ never imports app.config."""
    from pathlib import Path

    core = Path(__file__).resolve().parent.parent / "app" / "core"
    hits = [p.name for p in core.rglob("*.py") if "app.config" in p.read_text(encoding="utf-8")]
    # events.py reads the pod list for its allowlist (row 01); nothing else may.
    assert set(hits) <= {"events.py"}, hits
