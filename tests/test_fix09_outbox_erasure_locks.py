"""FIX-09: two findings of the Dec 12 `/code-review high` (docs/fix/FIX-09.md), each test written to fail first.

Name keyword for `pytest -k`: fix09.
"""

import psycopg
import pytest

from conftest import add_candidates, open_requisition
from test_fix07_robustness import KIND, new_row, worker_tx


# 2. record_failure never moves a row another worker already finished ---------------------------------------------------


@pytest.mark.parametrize("final", ["done", "dead"])
def test_fix09_record_failure_leaves_a_final_row_alone(fresh_db, admin_conn, final):
    from app.core import outbox

    oid = new_row()
    admin_conn.execute("update outbox set status = %s, attempts = 3, last_error = null where id = %s", (final, oid))
    with worker_tx() as c:
        assert outbox.record_failure(c, oid, "Retry") == "skipped"
    assert admin_conn.execute("select status, last_error from outbox where id = %s", (oid,)).fetchone() == (final, None)


def test_fix09_a_late_failure_on_a_done_row_runs_no_on_dead(fresh_db, admin_conn):
    """Worker A's try fails after worker B finished the row: no dead mark, no on_dead (it would mark finished work failed)."""
    from types import SimpleNamespace

    from app import settings, worker
    from app.core import outbox

    oid = new_row()
    admin_conn.execute("update outbox set status = 'done', attempts = 3 where id = %s", (oid,))
    dead = []
    handler = SimpleNamespace(run_job=lambda conn, payload: None, on_dead=lambda conn, payload: dead.append(payload))
    row = outbox.Claimed(id=oid, kind=KIND, payload={}, attempts=2)
    with psycopg.connect(settings.worker_dsn()) as conn:
        worker.fail(conn, "silico", row, handler, "Retry", attempt=3)
    assert dead == []
    assert admin_conn.execute("select status from outbox where id = %s", (oid,)).fetchone()[0] == "done"


# 5. Erasure locks the screening run before the interview (CLAUDE.md: … screening run → interview) ---------------------


def test_fix09_erasure_locks_screening_runs_before_interviews(fresh_db, admin_conn, monkeypatch):
    from app.core import erasure, locks

    cid = add_candidates(admin_conn, "silico", 1, skill="Fixnineerase")[0]
    rid = open_requisition(admin_conn)
    run = admin_conn.execute(
        "insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, "
        "model_code, prompt_version, candidates, started_by_role) values ('silico', 'pod-a', %s, %s::uuid[], "
        "'{Go experience}', 'x', 'standin-v1', 'v1', 1, 'recruiter') returning id::text", (rid, [cid])).fetchone()[0]
    admin_conn.execute("insert into interviews (tenant_id, pod_id, candidate_id, title) "
                       "values ('silico', 'pod-a', %s, 'Technical interview')", (cid,))

    noted = []
    original = locks.note_locks

    def recording(conn, *rows):
        noted.extend(rows)
        return original(conn, *rows)

    monkeypatch.setattr(locks, "note_locks", recording)  # lock_for_update reports through it
    monkeypatch.setattr(erasure, "note_locks", recording)
    erasure.erase("silico", cid, trigger="erase_api", actor_pod="pod-a", actor_role="recruiter")

    kinds = [kind for kind, _ in noted]
    assert ("screening run", run) in noted, kinds
    assert kinds.index("screening run") < kinds.index("interview"), kinds


# The import job is a named rank (6): after the outbox row, before import rows and candidates (Hoang, Dec 12) -----------


def test_fix09_import_job_rank_sits_between_the_outbox_and_the_import_rows():
    from app.core.locks import RANKS

    assert RANKS["outbox row"] < RANKS["job posting"] < RANKS["import job"] < RANKS["import row"] < RANKS["candidate"]


@pytest.mark.parametrize("before", ["import row", "candidate"])
def test_fix09_locking_an_import_job_out_of_order_raises(fresh_db, before):
    from app.core.locks import LockOrderViolation, note_locks

    with worker_tx() as c:
        note_locks(c, ("outbox row", "o1"), ("import job", "j1"), ("import row", "r1"))  # the worker's order: fine
    with worker_tx() as c:
        note_locks(c, (before, "x1"))
        with pytest.raises(LockOrderViolation):
            note_locks(c, ("import job", "j2"))
