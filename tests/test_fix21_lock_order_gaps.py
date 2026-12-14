"""FIX-21: two lock-order gaps that could deadlock (review H-3).

1. A halted run (the provider refused the key or the account) updated the run row (rank 14) and then closed the
   reservation and the ledger (12, 13), without reporting the run lock: a worker storing another CV of the run takes
   11 → 12 → 13 → 14, so the two could wait on each other.
2. offers.create and interviews.create_interview locked the candidate (8) and then inserted a row pointing at the
   requisition, which takes a key-share lock on it (0). Starting a run locks the requisition and then its candidates.

Name keyword for `pytest -k`: fix21.
"""

import threading
from contextlib import contextmanager
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace

import psycopg

from conftest import add_candidates, open_requisition, worker_dsn
from test_erasure import plant_screening
from test_fix14_erased_child_rows import as_recruiter, assert_waits_on

SKILL = "Fixtwentyone"


class Recorder:
    """The worker connection, with the start of every statement it runs written down."""

    def __init__(self, conn, seen: list):
        self._conn, self._seen = conn, seen

    def execute(self, sql, *args, **kw):
        self._seen.append(" ".join(str(sql).split()))
        return self._conn.execute(sql, *args, **kw)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def test_fix21_a_halt_closes_the_reservation_before_it_updates_the_run(fresh_db, admin_conn):
    from app.core import screening, spend
    from app.ports.scoring import ScoringError
    from app.worker import set_system_context

    cid = add_candidates(admin_conn, "silico", 1, skill=SKILL)[0]
    run, _ = plant_screening(admin_conn, cid, "running", "quote")
    seen: list[str] = []

    @contextmanager
    def tx():
        with psycopg.connect(worker_dsn()) as conn, conn.transaction():
            set_system_context(conn, "silico")
            yield Recorder(conn, seen)

    with tx() as c:
        reservation = spend.reserve(c, D("0.01"))
    seen.clear()
    screening._call_failed(tx, {"run_id": run, "candidate_id": cid}, SimpleNamespace(model_code="standin-v1"),
                           reservation, ScoringError("provider_auth", retryable=False), None)
    first = lambda prefix: next(i for i, s in enumerate(seen) if s.startswith(prefix))  # noqa: E731
    assert first("update scoring_reservations") < first("update screening_runs set halted_reason"), seen
    assert admin_conn.execute("select status from scoring_reservations where id = %s", (reservation,)).fetchone()[0] \
        == "released"


def test_fix21_an_offer_and_a_run_on_the_same_requisition_do_not_deadlock(fresh_db, admin_conn, monkeypatch):
    from app.adapters import scoring
    from app.config.tenants import adapter
    from app.core import offers, screening

    cid = add_candidates(admin_conn, "silico", 1, skill=SKILL)[0]
    rid = open_requisition(admin_conn)
    admin_conn.execute("update requisitions set criteria = '{Go experience}' where id = %s", (rid,))
    paused, release, held = threading.Event(), threading.Event(), {}
    real = offers.lock_for_update

    def lock_then_wait(conn, *args, **kw):  # the offer holds what it locked, while the run starts
        found = real(conn, *args, **kw)
        if kw.get("candidate_id") == cid:
            held["pid"] = conn.info.backend_pid
            paused.set()
            release.wait(10)
        return found

    monkeypatch.setattr(offers, "lock_for_update", lock_then_wait)
    offer_thread, offer_out = as_recruiter(lambda conn: offers.create(
        conn, adapter("silico", "approval"), adapter("silico", "hcm_directory"), candidate_id=cid,
        template_code="si_contractor", base_salary=4000, allowance=200, branch_code=None, start_date=date(2027, 4, 1),
        requisition_id=rid))
    assert paused.wait(10), offer_out

    def start(conn):
        scorer = scoring.select()
        return screening.start_run(conn, screening.plan_run(conn, rid, scorer, skill=SKILL), scorer)

    run_thread, run_out = as_recruiter(start)
    assert_waits_on(admin_conn, held["pid"])
    release.set()
    offer_thread.join(10)
    run_thread.join(10)
    assert "error" not in offer_out and "error" not in run_out, (offer_out, run_out)
