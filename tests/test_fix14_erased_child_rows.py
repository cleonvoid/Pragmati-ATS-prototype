"""FIX-14: a note or a screening run must not land on a candidate an erasure is erasing (review H-4).

Erasure tombstones the candidate (erased_at) instead of deleting the row. A note or a run that read the candidate before
the erasure committed then waits only on the foreign-key check, and that check passes on the tombstone: the row is
kept on an erased person. Each test pauses a real erasure just before it commits, starts the other write, shows it waits
on the erasure (pg_blocking_pids), lets the erasure commit, and checks the end state.

Name keyword for `pytest -k`: fix14.
"""

import threading
import time

import psycopg

from conftest import add_candidates, app_dsn, open_requisition, set_persona

SKILL = "Fixfourteen"


class PausedErasure:
    """A real erasure in a thread, held open just before it commits (after its candidate_erased event)."""

    def __init__(self, monkeypatch, cid: str):
        from app.core import erasure

        self.paused, self.release, self.out = threading.Event(), threading.Event(), {}
        original = erasure.events.emit

        def emit(conn, name, *args, **kw):
            result = original(conn, name, *args, **kw)
            if name == "candidate_erased":
                self.pid = conn.info.backend_pid
                self.paused.set()
                self.release.wait(10)
            return result

        monkeypatch.setattr(erasure.events, "emit", emit)

        def run():
            try:
                self.out["result"] = erasure.erase("silico", cid, trigger="erase_api", actor_pod="pod-a",
                                                   actor_role="recruiter")
            except Exception as exc:
                self.out["error"] = repr(exc)

        self.thread = threading.Thread(target=run)
        self.thread.start()
        assert self.paused.wait(10), self.out

    def commit(self):
        self.release.set()
        self.thread.join(10)
        assert "error" not in self.out, self.out


def as_recruiter(action) -> tuple[threading.Thread, dict]:
    """action(conn) in its own pod-a recruiter transaction, in a thread (it may wait on a lock)."""
    out = {}

    def run():
        try:
            with psycopg.connect(app_dsn()) as conn, conn.transaction():
                conn.execute("set local lock_timeout = '5s'")
                set_persona(conn, "silico", "pod-a", "recruiter")
                out["result"] = action(conn)
        except Exception as exc:
            out["error"] = repr(exc)

    t = threading.Thread(target=run)
    t.start()
    return t, out


def assert_waits_on(admin_conn, pid: int, within: float = 3.0) -> None:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if admin_conn.execute("select 1 from pg_stat_activity where wait_event_type = 'Lock' "
                              "and %s = any(pg_blocking_pids(pid))", (pid,)).fetchone():
            return
        time.sleep(0.02)
    raise AssertionError("the write never waited on the erasure: this pair doesn't collide")


def race(admin_conn, monkeypatch, cid: str, action) -> dict:
    erasing = PausedErasure(monkeypatch, cid)
    thread, out = as_recruiter(action)
    assert_waits_on(admin_conn, erasing.pid)
    erasing.commit()
    thread.join(10)
    assert not thread.is_alive(), "the write is still waiting after the erasure committed"
    assert admin_conn.execute("select erased_at is not null from candidates where id = %s", (cid,)).fetchone()[0]
    return out


def test_fix14_a_note_added_during_an_erasure_is_not_kept(fresh_db, admin_conn, monkeypatch):
    from app.core import pool

    cid = add_candidates(admin_conn, "silico", 1, skill=SKILL)[0]
    out = race(admin_conn, monkeypatch, cid, lambda conn: pool.add_note(conn, cid, "Call back on Monday"))
    assert out == {"result": False}, out
    assert admin_conn.execute("select count(*) from pod_notes where candidate_id = %s", (cid,)).fetchone()[0] == 0


def test_fix14_a_run_started_during_an_erasure_leaves_the_erased_candidate_out(fresh_db, admin_conn, monkeypatch):
    from app.adapters import scoring
    from app.core import screening

    erased, other = add_candidates(admin_conn, "silico", 2, skill=SKILL)
    rid = open_requisition(admin_conn)
    admin_conn.execute("update requisitions set criteria = '{Go experience}' where id = %s", (rid,))

    def start(conn):
        scorer = scoring.select()
        return screening.start_run(conn, screening.plan_run(conn, rid, scorer, skill=SKILL), scorer)

    out = race(admin_conn, monkeypatch, erased, start)
    assert "result" in out, out
    run = out["result"]
    assert admin_conn.execute("select candidate_ids::text[] from screening_runs where id = %s", (run,)).fetchone()[0] \
        == [other]
    assert admin_conn.execute("select count(*) from screening_results where candidate_id = %s", (erased,)).fetchone()[0] == 0
    assert admin_conn.execute("select count(*) from outbox where payload->>'candidate_id' = %s", (erased,)).fetchone()[0] == 0


def test_fix14_a_run_whose_every_candidate_was_erased_is_refused(fresh_db, admin_conn, monkeypatch):
    from app.adapters import scoring
    from app.core import screening

    cid = add_candidates(admin_conn, "silico", 1, skill=SKILL)[0]
    rid = open_requisition(admin_conn)
    admin_conn.execute("update requisitions set criteria = '{Go experience}' where id = %s", (rid,))

    def start(conn):
        scorer = scoring.select()
        try:
            screening.start_run(conn, screening.plan_run(conn, rid, scorer, skill=SKILL), scorer)
        except screening.Refused as exc:
            return exc.code

    out = race(admin_conn, monkeypatch, cid, start)
    assert out == {"result": "no_candidates"}, out
    assert admin_conn.execute("select count(*) from screening_runs where requisition_id = %s", (rid,)).fetchone()[0] == 0
