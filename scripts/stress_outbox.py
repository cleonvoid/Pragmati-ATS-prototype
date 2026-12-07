"""Stress the two-worker scenario of test_two_workers_process_each_job_once and count what goes wrong. Evidence for FIX-02.

    docker compose -p ats-fullapp exec app python scripts/stress_outbox.py 300

It runs in the TEST database (pragmati_test), never the demo: it deletes every outbox row there. Each iteration queues 5
rows, runs two workers on them at the same time, and checks every row. It counts, over all iterations:

  double_processing     a job whose handler ran more than once
  a_job_never_ran       a job whose handler never ran (a claim that did no work, the FIX-02 bug)
  lock_returned_false   the work lock saying "not pending" (a rival's moment lock mistaken for a real worker, the bug)
  attempts_not_one      a finished row whose attempts is not exactly 1 (a try counted for a handler that did not run)
  not_done              a row that is not `done` when both workers have gone idle

All five must be 0. Before the FIX-02 fix, 300 iterations gave a_job_never_ran = lock_returned_false = 13.
"""

import collections
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so `python scripts/stress_outbox.py` finds `app`
os.environ["DB_NAME"] = "pragmati_test"

import psycopg  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

from app import settings, worker  # noqa: E402
from app.core import outbox  # noqa: E402


def main(iterations: int) -> int:
    admin = psycopg.connect(settings.admin_dsn(), autocommit=True)
    lock_false = []
    real_lock = outbox.lock

    def spy_lock(conn, outbox_id):
        ok = real_lock(conn, outbox_id)
        if not ok:
            lock_false.append(outbox_id)
        return ok

    outbox.lock = spy_lock  # worker.process_one calls outbox.lock, so the spy sees every work lock

    totals = collections.Counter()
    examples = []
    for _ in range(iterations):
        admin.execute("delete from outbox")
        jobs = []
        for _ in range(5):
            job_id = str(uuid.uuid4())
            jobs.append(job_id)
            admin.execute(
                "insert into outbox (tenant_id, kind, idempotency_key, payload) values ('carbon_bank', 'import.parse', %s, %s)",
                (f"import:{job_id}", Jsonb({"job_id": job_id})),
            )
        ran = collections.Counter()

        def slow(conn, payload):
            time.sleep(0.05)  # long enough that both workers are busy together
            ran[payload["job_id"]] += 1

        handlers = {"import.parse": SimpleNamespace(run_job=slow, on_dead=lambda conn, payload: None)}

        def loop():
            while worker.run_once(handlers):
                pass

        lock_false.clear()
        threads = [threading.Thread(target=loop) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        states = dict(admin.execute("select (payload->>'job_id'), status || ':' || attempts from outbox").fetchall())
        never = [j for j in jobs if ran[j] == 0]
        twice = [j for j in jobs if ran[j] > 1]
        wrong_attempts = [j for j in jobs if not states.get(j, "").endswith(":1") and ran[j] == 1]
        not_done = [j for j in jobs if not states.get(j, "").startswith("done")]
        totals["iterations"] += 1
        totals["double_processing"] += bool(twice)
        totals["a_job_never_ran"] += bool(never)
        totals["lock_returned_false"] += bool(lock_false)
        totals["attempts_not_one"] += bool(wrong_attempts)
        totals["not_done"] += bool(not_done)
        if never or twice or wrong_attempts or not_done:
            examples.append({"never": len(never), "twice": len(twice), "states": sorted(states.values())})

    admin.execute("delete from outbox")
    print(dict(totals))
    for example in examples[:6]:
        print(example)
    anomalies = sum(v for k, v in totals.items() if k != "iterations")
    print("OK: all zero" if anomalies == 0 else "FAILED: see the counts above")
    return 0 if anomalies == 0 else 1


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 300))
