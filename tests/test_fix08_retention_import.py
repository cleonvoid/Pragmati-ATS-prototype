"""FIX-08: the retention sweep crashed on an `import_in_progress` refusal (docs/fix/FIX-08.md), written to fail first.

Name keyword for `pytest -k`: fix08.
"""

import json
import sys
import time
import uuid

import pytest

from conftest import FIXTURES, run_worker
from test_fix06_privacy import _import_job
from test_retention import NOW, erased, planted, sweep


def test_fix08_sweep_during_an_import_skips_and_counts_and_carries_on(fresh_db, admin_conn):
    silico = [planted(admin_conn, days=400, consent=False) for _ in range(2)]
    carbon = planted(admin_conn, "carbon_bank", days=400, consent=False)
    _import_job(admin_conn, "silico", "queued")  # a board file waiting for the worker when the sweep starts
    # By design (FIX-06) the whole tenant waits while any of its imports is queued or running: every due Silico candidate
    # is skipped as skipped_import and none erased; the other tenant (Carbon Bank) is swept as usual.

    counts = sweep()

    assert counts["silico"]["skipped_import"] == 2 and counts["silico"]["erased"] == 0, counts
    assert counts["silico"]["failed"] == 0 and counts["carbon_bank"]["erased"] >= 1, counts
    assert not any(erased(admin_conn, c) for c in silico)
    assert erased(admin_conn, carbon), "the next tenant is still swept"
    for tenant in ("silico", "carbon_bank"):
        props = admin_conn.execute("select properties from events where event_name = 'retention_sweep' "
                                   "and tenant_id = %s order by id desc limit 1", (tenant,)).fetchone()
        assert props, f"one retention_sweep event for {tenant}"
    assert props[0]["skipped_import"] == 0  # carbon_bank's event carries the new count too
    silico_props = admin_conn.execute("select properties from events where event_name = 'retention_sweep' "
                                      "and tenant_id = 'silico' order by id desc limit 1").fetchone()[0]
    assert silico_props["skipped_import"] == 2


def test_fix08_cli_prints_the_import_count(monkeypatch, capsys):
    from app import retention as cli

    counts = {"erased": 0, "skipped_hire": 0, "skipped_bench": 0, "skipped_screening": 0, "skipped_import": 3, "failed": 0}
    monkeypatch.setattr(cli.retention, "sweep", lambda now, dry_run=False: {"silico": counts})
    monkeypatch.setattr(sys, "argv", ["app.retention"])
    cli.main()
    assert "import 3" in capsys.readouterr().out


# A job a crashed worker left queued or running blocks erasure for a bounded time, not forever ---------------------------


def _abandoned_import(admin, attempts: int) -> str:
    """What a worker that died during `import.parse` leaves: the job `running` (start() commits that on its own), the
    try counted, and the outbox row leased for the longest backoff (2 s, as claim() sets it). Returns the job id."""
    job_id = str(uuid.uuid4())
    admin.execute(
        "insert into import_jobs (id, tenant_id, uploaded_by_pod, uploaded_by_role, idempotency_key, board, file_name, "
        "file_sha256, file_bytes, status, started_at) values (%s, 'silico', 'pod-a', 'recruiter', %s, 'topdev', "
        "'topdev_export.csv', 'x', %s, 'running', now())",
        (job_id, str(uuid.uuid4()), (FIXTURES / "topdev_export.csv").read_bytes()))
    admin.execute(
        "insert into outbox (tenant_id, kind, idempotency_key, payload, attempts, next_try_at) "
        "values ('silico', 'import.parse', %s, %s, %s, now() + interval '2 seconds')",
        (f"import:{job_id}", json.dumps({"job_id": job_id}), attempts))
    return job_id


@pytest.mark.parametrize("attempts, ends", [(1, "done"), (3, "failed")])
def test_fix08_an_import_abandoned_mid_run_stops_blocking_erasure_within_seconds(fresh_db, admin_conn, attempts, ends):
    """attempts=1: the worker died on the first try; the lease runs out and the retry finishes the job.
    attempts=3: it died on the last try; the next claim ends the row as WorkerCrashed and on_dead fails the job."""
    from app import worker
    from app.core import erasure

    cid = planted(admin_conn, days=400, consent=False)
    job_id = _abandoned_import(admin_conn, attempts)
    with pytest.raises(erasure.Refused) as refused:
        erasure.erase("silico", cid, trigger="retention", actor_pod="", actor_role="system")
    assert refused.value.code == "import_in_progress"

    started = time.monotonic()
    run_worker({"import.parse": worker.HANDLERS["import.parse"]}, wait_backoff=True)  # the real handler, real sleeps
    elapsed = time.monotonic() - started

    status, error = admin_conn.execute("select status, error_code from import_jobs where id = %s", (job_id,)).fetchone()
    assert status == ends, (status, error)
    if ends == "failed":
        assert error == "retries_exhausted"
        assert admin_conn.execute("select status, last_error from outbox where idempotency_key = %s",
                                  (f"import:{job_id}",)).fetchone() == ("dead", "WorkerCrashed")
    assert elapsed < 10, f"blocked erasure for {elapsed:.1f} s"  # lease 2 s + one run of a small file
    erasure.erase("silico", cid, trigger="retention", actor_pod="", actor_role="system")
    assert erased(admin_conn, cid)


# Follow-up (Hoang, Dec 12): a job left `running` for good (on_dead itself failed) stops blocking after 15 minutes -------


@pytest.mark.parametrize("minutes, blocks", [(1, True), (16, False)])
def test_fix08_a_running_import_blocks_erasure_only_for_15_minutes(fresh_db, admin_conn, minutes, blocks):
    from app.core import erasure

    cid = planted(admin_conn, days=400, consent=False)
    _import_job(admin_conn, "silico", "running")
    admin_conn.execute("update import_jobs set started_at = now() - %s * interval '1 minute' where status = 'running'",
                       (minutes,))
    if blocks:
        with pytest.raises(erasure.Refused) as refused:
            erasure.erase("silico", cid, trigger="retention", actor_pod="", actor_role="system")
        assert refused.value.code == "import_in_progress"
        assert not erased(admin_conn, cid)
    else:
        erasure.erase("silico", cid, trigger="retention", actor_pod="", actor_role="system")
        assert erased(admin_conn, cid)


def test_fix08_a_queued_import_blocks_erasure_however_old(fresh_db, admin_conn):
    from app.core import erasure

    cid = planted(admin_conn, days=400, consent=False)
    _import_job(admin_conn, "silico", "queued")
    admin_conn.execute("update import_jobs set created_at = now() - interval '2 hours' where status = 'queued'")
    with pytest.raises(erasure.Refused):
        erasure.erase("silico", cid, trigger="retention", actor_pod="", actor_role="system")
