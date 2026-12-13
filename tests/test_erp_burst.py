"""C-10-001 (backlog B-02, ROADMAP-03 row 10's first card): POST /v1/erp/events under a burst.

SPEC-03 AC-03-02 proved the < 500 ms reply for 10 signed events sent one after another. Here 50 signed roll-off events
leave at the same moment (50 threads behind one barrier) for the real ATS process on 127.0.0.1:8100 (the `bench`
fixture), over real HTTP. Every reply must be 202 in under 500 ms; the p95 is printed. Then the worker runs: each event id
has exactly one outbox row, it is done, and it produced exactly one bench_rolloff_received.

The reply time is measured from just before the POST to the response, in the test process (connection set-up included).

Name keywords for `pytest -k`: erp_burst.
"""

import math
import threading
import uuid

from conftest import erp_event, run_worker, seat_event

N = 50
ENGINEERS = ["ERP-ENG-111", "ERP-ENG-136", "ERP-ENG-137", "ERP-ENG-138", "ERP-ENG-139"]


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]  # nearest rank


def burst(keys: list[str]) -> list[tuple[int, float]]:
    """Send one signed roll-off per key, all released at once. Returns (status, ms) per key, in key order."""
    results: list[tuple[int, float] | None] = [None] * len(keys)
    start = threading.Barrier(len(keys))

    def send(i: int, key: str) -> None:
        start.wait()
        r, ms = erp_event(ENGINEERS[i % len(ENGINEERS)], "2026-12-10", key=key)
        results[i] = (r.status_code, ms)

    threads = [threading.Thread(target=send, args=(i, k)) for i, k in enumerate(keys)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(r is not None for r in results), "a request never returned"
    return results


def test_erp_burst_fifty_signed_events_at_once_each_202_under_500_ms_and_processed_once(bench, admin_conn):
    keys = [str(uuid.uuid4()) for _ in range(N)]
    results = burst(keys)

    statuses = [s for s, _ in results]
    times = [ms for _, ms in results]
    print(f"\nB-02 burst: n={N} concurrent signed roll-offs, p95 {p95(times):.1f} ms, "
          f"median {sorted(times)[N // 2]:.1f} ms, max {max(times):.1f} ms")
    assert statuses == [202] * N, statuses
    assert max(times) < 500, sorted(times)[-5:]  # every reply
    assert p95(times) < 500  # the CTO gate (SI-F1/F9); no tighter number is promised

    run_worker()
    rows = admin_conn.execute(
        "select idempotency_key, id::text, status from outbox where kind = 'availability.released'"
        " and idempotency_key = any(%s)",
        ([f"erp-event:{k}" for k in keys],),
    ).fetchall()
    assert len(rows) == N and len({r[0] for r in rows}) == N, "one outbox row per event id"
    assert {r[2] for r in rows} == {"done"}, "every event processed"
    per_row = dict(admin_conn.execute(
        "select properties->>'outbox_id', count(*) from events where event_name = 'bench_rolloff_received'"
        " and properties->>'outbox_id' = any(%s) group by 1",
        ([r[1] for r in rows],),
    ).fetchall())
    assert per_row == {r[1]: 1 for r in rows}, "exactly one completion per event"


def test_erp_burst_mixed_twenty_five_rolloffs_and_twenty_five_seats_at_once(bench, admin_conn):
    """C-10-005 (SPEC-10 FR-10-01): the second event kind shares the route; the burst still holds and each is done once."""
    roll_keys = [str(uuid.uuid4()) for _ in range(25)]
    seat_keys = [str(uuid.uuid4()) for _ in range(25)]
    results: dict[str, tuple[int, float]] = {}
    start = threading.Barrier(50)

    def send(key: str, i: int, seat: bool) -> None:
        start.wait()
        if seat:
            r, ms = seat_event(key=key, seat_id=f"ERP-SEAT-{7000 + i:04d}", pod_id=["pod-a", "pod-b", "pod-c"][i % 3])
        else:
            r, ms = erp_event(ENGINEERS[i % len(ENGINEERS)], "2026-12-10", key=key)
        results[key] = (r.status_code, ms)

    threads = [threading.Thread(target=send, args=(k, i, False)) for i, k in enumerate(roll_keys)]
    threads += [threading.Thread(target=send, args=(k, i, True)) for i, k in enumerate(seat_keys)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    times = [ms for _, ms in results.values()]
    print(f"\nB-02 mixed burst: n={len(times)}, p95 {p95(times):.1f} ms, max {max(times):.1f} ms")
    assert [s for s, _ in results.values()] == [202] * 50
    assert max(times) < 500 and p95(times) < 500

    run_worker()
    done = admin_conn.execute(
        "select kind, count(*) from outbox where idempotency_key = any(%s) and status = 'done' group by kind",
        ([f"erp-event:{k}" for k in roll_keys + seat_keys],)).fetchall()
    assert dict(done) == {"availability.released": 25, "requisition.seat_opened": 25}
    assert admin_conn.execute("select count(*) from requisitions where external_ref like 'ERP-SEAT-7%'").fetchone()[0] == 25
