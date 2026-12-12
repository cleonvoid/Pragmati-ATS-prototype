"""FIX-09 (3): erasure past a stale import cancels it, so a returning worker never re-creates the erased person.

Hoang, Dec 12: when erasure proceeds past an import `running` for over IMPORT_STALE_MINUTES, it marks that import
`cancelled` (`cancelled_by_erasure`) in the same transaction, before erasing; the worker re-reads the job under its
lock and runs only a `queued` or `running` one, so a cancelled job ends and its outbox row is closed, not retried.
Test 2 of that request (under 15 minutes still blocks) is test_fix08_a_running_import_blocks_erasure_only_for_15_minutes.

Name keyword for `pytest -k`: fix09.
"""

import json
import threading
import time
import uuid

import psycopg
import pytest

from conftest import admin_dsn, make_people, run_worker, topdev_csv, worker_dsn
from test_erasure import erase_api, import_csv


def stuck_job(admin, content: bytes, minutes: int) -> str:
    """The same file uploaded again, left `running` `minutes` ago by a worker that died; its lease ran out long ago."""
    job_id = str(uuid.uuid4())
    admin.execute(
        "insert into import_jobs (id, tenant_id, uploaded_by_pod, uploaded_by_role, idempotency_key, board, file_name, "
        "file_sha256, file_bytes, status, started_at) values (%s, 'silico', 'pod-a', 'recruiter', %s, 'topdev', "
        "'again.csv', 'x', %s, 'running', now() - %s * interval '1 minute')",
        (job_id, str(uuid.uuid4()), content, minutes))
    admin.execute("insert into outbox (tenant_id, kind, idempotency_key, payload, attempts) "
                  "values ('silico', 'import.parse', %s, %s, 1)", (f"import:{job_id}", json.dumps({"job_id": job_id})))
    return job_id


def import_handlers() -> dict:
    from app import worker

    return {"import.parse": worker.HANDLERS["import.parse"]}


def alive_with(admin, email: str) -> int:
    """Candidates not erased that carry this email: 1 = the person is there, 0 = gone."""
    return admin.execute("select count(*) from candidates where email_norm = %s and erased_at is null",
                         (email.lower(),)).fetchone()[0]


def job_state(admin, job_id: str) -> tuple:
    return admin.execute("select j.status, j.error_code, j.file_bytes is null, o.status from import_jobs j "
                         "join outbox o on o.idempotency_key = 'import:' || j.id where j.id = %s", (job_id,)).fetchone()


def planted(client, admin) -> tuple[str, str, bytes]:
    """A Silico candidate imported from a TopDev file; (candidate id, their email, the file)."""
    people = make_people(2)
    content = topdev_csv(people)
    _, ids = import_csv(client, "silico_pod_a", content)
    return ids[0], people[0]["email"], content


# 1. Stuck 20 minutes → erase → the worker comes back: cancelled, the person stays gone ---------------------------------


def test_fix09_erasure_past_a_stale_import_cancels_it_and_the_worker_never_recreates_the_person(fresh_db, client,
                                                                                                 admin_conn):
    cid, email, content = planted(client, admin_conn)
    job = stuck_job(admin_conn, content, minutes=20)

    assert erase_api(client, "silico_delivery_lead", cid).status_code == 200
    assert job_state(admin_conn, job)[:3] == ("cancelled", "cancelled_by_erasure", True), "same transaction as the erasure"

    run_worker(import_handlers())  # the worker is back
    assert job_state(admin_conn, job) == ("cancelled", "cancelled_by_erasure", True, "done"), "closed, not retried"
    assert alive_with(admin_conn, email) == 0, "the erased person was created again"
    again = erase_api(client, "silico_delivery_lead", cid)
    assert again.status_code == 404 and again.json() == {"error": "not_found"}


def test_fix09_a_refused_erasure_cancels_nothing(fresh_db, client, admin_conn):
    """Only an erasure that goes ahead cancels: a refusal for another reason (here a fresh queued import) leaves the
    stale job as it was, and the worker finishes it."""
    from test_fix06_privacy import _import_job

    cid, email, content = planted(client, admin_conn)
    job = stuck_job(admin_conn, content, minutes=20)
    _import_job(admin_conn, "silico", "queued")
    assert erase_api(client, "silico_delivery_lead", cid).status_code == 409
    assert job_state(admin_conn, job)[0] == "running"


# 3. Race: erasure and the worker resuming the job at the same moment: exactly one wins -------------------------------


def blocked_backends(role: str) -> int:
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        return a.execute("select count(*) from pg_stat_activity where usename = %s "
                         "and cardinality(pg_blocking_pids(pid)) > 0", (role,)).fetchone()[0]


def wait_until_blocked(role: str) -> None:
    for _ in range(100):
        if blocked_backends(role):
            return
        time.sleep(0.05)
    raise AssertionError(f"no {role} backend waited on a lock")


def test_fix09_race_the_worker_resumes_first_erasure_waits_then_refuses(fresh_db, client, admin_conn):
    from app.core import erasure

    cid, email, content = planted(client, admin_conn)
    job = stuck_job(admin_conn, content, minutes=20)
    outcome = {}

    with psycopg.connect(worker_dsn()) as w:  # the worker's start(): resume the job, not yet committed
        w.execute("select set_config('app.tenant_id', 'silico', true), set_config('app.role', 'system', true)")
        w.execute("update import_jobs set status = 'running', started_at = now() where id = %s "
                  "and status in ('queued', 'running')", (job,))

        def erase():
            try:
                outcome["result"] = erasure.erase("silico", cid, trigger="erase_api", actor_pod="",
                                                  actor_role="delivery_lead")
            except erasure.Refused as refused:
                outcome["refused"] = refused.code

        t = threading.Thread(target=erase)
        t.start()
        wait_until_blocked("pragmati_eraser")  # the erasure waits on the job row
        w.commit()
    t.join(10)
    assert outcome == {"refused": "import_in_progress"}, outcome

    run_worker(import_handlers())
    assert job_state(admin_conn, job)[0] == "done" and alive_with(admin_conn, email) == 1


def test_fix09_race_erasure_first_the_worker_waits_then_ends_the_job(fresh_db, client, admin_conn, monkeypatch):
    from app.core import erasure, events

    cid, email, content = planted(client, admin_conn)
    job = stuck_job(admin_conn, content, minutes=20)
    cancelled, release = threading.Event(), threading.Event()
    emit = events.emit

    def paused_emit(conn, name, *args, **kwargs):
        if name == "candidate_erased":  # the job is cancelled and the person erased, nothing committed yet
            cancelled.set()
            assert release.wait(10)
        return emit(conn, name, *args, **kwargs)

    monkeypatch.setattr(events, "emit", paused_emit)
    outcome = {}
    t = threading.Thread(target=lambda: outcome.update(
        result=erasure.erase("silico", cid, trigger="erase_api", actor_pod="", actor_role="delivery_lead")))
    t.start()
    assert cancelled.wait(10)
    wt = threading.Thread(target=lambda: outcome.update(handled=run_worker(import_handlers())))
    wt.start()
    wait_until_blocked("pragmati_worker")  # the worker's start() waits on the job row
    release.set()
    t.join(10)
    wt.join(30)

    assert "rows" in outcome["result"]
    assert job_state(admin_conn, job) == ("cancelled", "cancelled_by_erasure", True, "done")
    assert alive_with(admin_conn, email) == 0, "the erased person was created again"
