"""FIX-05: the repo review's findings (docs/fix/FIX-05.md), one test (or two) per fix, each written to fail first.

Name keyword for `pytest -k`: fix05.
"""

import json
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from conftest import (SCREEN_SKILL, add_candidates, admin_dsn, bench_post, events_named, job_row, ledger, login,
                      make_link, make_shortlist, open_requisition, placement_body, review_rows, roll_off, run_results, run_worker,
                      set_fail_next, standard_candidates, upload_ok, worker_dsn)
from test_retention import NOW, planted
from test_screening_worker import admin, run_with

ROOT = Path(__file__).resolve().parents[1]


def blocked_by(a, pid: int, within: float = 5.0, count: int = 1) -> int:
    """How many backends wait on `pid` (pg_blocking_pids), polled until `count` do or `within` seconds pass."""
    return _waiting(a, "%s = any(pg_blocking_pids(pid))", (pid,), within, count)


def sims_waiting(a, count: int, within: float = 5.0) -> int:
    """How many simulator backends wait on a lock. A second waiter on one row queues behind the first waiter, so
    pg_blocking_pids names that waiter, not the holder: count every blocked sim_role backend instead."""
    return _waiting(a, "usename = 'sim_role' and cardinality(pg_blocking_pids(pid)) > 0", (), within, count)


def _waiting(a, where: str, params: tuple, within: float, count: int) -> int:
    deadline = time.monotonic() + within
    while True:
        n = a.execute(f"select count(*) from pg_stat_activity where {where}", params).fetchone()[0]
        if n >= count or time.monotonic() > deadline:
            return n
        time.sleep(0.05)


# 1. Erasure of a run's only candidate; failed erasures are counted -------------------------------------------------


def test_fix05_erasing_the_only_candidate_of_a_screening_run(fresh_db, admin_conn):
    from app.core import erasure

    cid = add_candidates(admin_conn, "silico", 1, skill="Fixfiveone")[0]
    rid = open_requisition(admin_conn)
    run = str(admin_conn.execute(
        "insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, "
        "model_code, prompt_version, candidates, started_by_role, finished_at) "
        "values ('silico', 'pod-a', %s, %s::uuid[], %s, 'x', 'standin-v1', 'v1', 1, 'recruiter', now()) returning id",
        (rid, [cid], ["Go experience"])).fetchone()[0])
    admin_conn.execute(
        "insert into screening_results (run_id, tenant_id, pod_id, candidate_id, status, per_criterion, band, score) "
        "values (%s, 'silico', 'pod-a', %s, 'scored', %s, 'A', 80)",
        (run, cid, json.dumps([{"score": 80, "quotes": ["Go experience in production"]}])))
    erasure.erase("silico", cid, trigger="retention", actor_pod="", actor_role="system")
    left = admin_conn.execute("select candidates, candidate_ids from screening_runs where id = %s", (run,)).fetchone()
    assert left == (0, []), "the run keeps no trace of the erased candidate"
    assert admin_conn.execute("select erased_at is not null from candidates where id = %s", (cid,)).fetchone()[0]


def test_fix05_retention_counts_a_failed_erasure_in_the_event(fresh_db, admin_conn, monkeypatch):
    from app.core import erasure, retention

    planted(admin_conn, days=400, consent=False)
    due = len(retention.due("silico", NOW))

    def broken(*args, **kwargs):
        raise psycopg.OperationalError("planted failure")

    monkeypatch.setattr(erasure, "erase", broken)
    counts = retention.sweep(NOW)["silico"]
    assert due >= 1 and (counts["failed"], counts["erased"]) == (due, 0)
    assert events_named(admin_conn, "retention_sweep")[-1]["failed"] == due


def test_fix05_retention_cli_prints_the_failed_count(monkeypatch, capsys):
    from app import retention as cli

    counts = {"erased": 0, "skipped_hire": 0, "skipped_bench": 0, "skipped_screening": 0, "skipped_import": 0, "failed": 2}
    monkeypatch.setattr(cli.retention, "sweep", lambda now, dry_run=False: {"silico": counts})
    monkeypatch.setattr(sys, "argv", ["app.retention"])
    cli.main()
    assert "failed 2" in capsys.readouterr().out


# 2. A claim left by a dead worker: held while young, re-claimed after 2 minutes ------------------------------------


def crashed_mid_call(a, run_id: str, age_seconds: int) -> None:
    """What a worker killed during the model call leaves: the result running, claimed age_seconds ago, and its outbox
    row's lease run out with the try counted. Only the clock is planted; no status is reset."""
    a.execute("update screening_results set status = 'running', claimed_at = clock_timestamp() - make_interval(secs => %s) "
              "where run_id = %s", (age_seconds, run_id))
    a.execute("update outbox set attempts = 1, next_try_at = now() where kind = 'screening.score' and payload->>'run_id' = %s",
              (run_id,))


def score_row(a, run_id: str) -> tuple:
    return a.execute("select status, attempts from outbox where kind = 'screening.score' and payload->>'run_id' = %s",
                     (run_id,)).fetchone()


def finished(a, run_id: str) -> bool:
    return a.execute("select finished_at is not null from screening_runs where id = %s", (run_id,)).fetchone()[0]


def test_fix05_stale_claim_window_is_2_minutes(seeded_db):
    from app.core import screening

    assert screening.STALE_CLAIM_MINUTES == 2
    assert screening.STALE_CLAIM_MINUTES * 60 >= 4 * 30, "at least 4 live-call timeouts (30 s)"


def test_fix05_a_young_claim_is_held_not_finished_then_reclaimed_after_2_minutes(client, live):
    rid, run_id, ids = run_with(client, 1)
    with admin() as a:
        crashed_mid_call(a, run_id, 110)  # 1 min 50 s: the call may still be in flight
    run_worker()
    assert live.count() == 0, "a claim younger than 2 minutes is not called again"
    with admin() as a:
        assert score_row(a, run_id)[0] == "held", "the outbox row waits for the claim to go stale, it is not finished"
        assert run_results(a, run_id)[ids[0]]["status"] == "running" and not finished(a, run_id)
        # 20 s later: the claim is 2 min 10 s old and the held row comes round (only the clock moves)
        a.execute("update screening_results set claimed_at = claimed_at - interval '20 seconds' where run_id = %s", (run_id,))
        a.execute("update outbox set next_try_at = now() where kind = 'screening.score' and payload->>'run_id' = %s", (run_id,))
    run_worker()
    assert live.count() == 1, "re-claimed once, called once"
    with admin() as a:
        assert run_results(a, run_id)[ids[0]]["status"] == "scored"
        assert finished(a, run_id) and score_row(a, run_id)[0] == "done"


def test_fix05_a_long_cv_keeps_its_claim_between_chunks(fresh_db, client, monkeypatch):
    """3 chunks (300,000 characters, the longest the suite scores): each call "takes" 70 s (the claim is backdated
    inside it), so without a refresh the claim is 140 s old at the second call. Inside every call a second worker tries
    to claim the row: it never gets it, and the CV is scored once."""
    from app import worker
    from app.adapters import scoring
    from app.adapters.scoring.standin import StandInScorer
    from app.core import screening

    taken_over = []

    class SlowCalls(StandInScorer):
        def send(self, body: bytes):
            with admin() as a:
                a.execute("update screening_results set claimed_at = claimed_at - interval '70 seconds' "
                          "where run_id = %s", (run_id,))
            with psycopg.connect(worker_dsn()) as other:  # the second worker's claim, rolled back either way
                worker.set_system_context(other, "silico")
                taken_over.append(screening._claim(other, run_id, ids[0]))
                other.rollback()
            return super().send(body)

    paragraph = ("Built React services and led code reviews for the payments team in Vietnamese and English. " * 12).strip()
    cv = "\n\n".join([paragraph] * (300_000 // (len(paragraph) + 2) + 1))[:300_000]
    assert len(screening.chunks(cv)) == 3
    monkeypatch.setattr(scoring, "select", lambda: SlowCalls())
    rid, run_id, ids = run_with(client, 1, cv=cv)
    run_worker()
    assert taken_over == [False, False, False], "the claim was refreshed before each chunk's call"
    with admin() as a:
        result = run_results(a, run_id)[ids[0]]
    assert (result["status"], result["chunks"]) == ("scored", 3)


# 5. Two workers storing a run's last two results: the run is closed once ------------------------------------------


def test_fix05_two_workers_storing_the_last_two_results_close_the_run(fresh_db, client):
    from app import worker
    from app.core import screening

    rid, run_id, ids = run_with(client, 2)
    with admin() as a:
        a.execute("update screening_results set status = 'running', claimed_at = clock_timestamp() where run_id = %s",
                  (run_id,))
    first, second = psycopg.connect(worker_dsn()), psycopg.connect(worker_dsn())
    try:
        worker.set_system_context(first, "silico")
        screening.store_result(first, run_id, ids[0], "not_screened", reason_code="confidential")
        screening.finish_run_if_done(first, run_id)  # sees the other row still running: not closed yet

        def last_one():
            worker.set_system_context(second, "silico")
            screening.store_result(second, run_id, ids[1], "not_screened", reason_code="confidential")
            screening.finish_run_if_done(second, run_id)
            second.commit()

        t = threading.Thread(target=last_one)
        t.start()
        with admin() as a:
            waited = blocked_by(a, first.info.backend_pid, within=2.0)
        first.commit()
        t.join(timeout=10)
    finally:
        first.close()
        second.close()
    with admin() as a:
        assert finished(a, run_id), "the run must be closed by whichever worker stored the last result"
        assert len(events_named(a, "screening_run_finished", run_id=run_id)) == 1
    assert waited == 1, "the second worker waits for the first on the run row"


# 6. A reservation is closed on every path ---------------------------------------------------------------------------


def reservations(a) -> list[str]:
    return [s for (s,) in a.execute("select status from scoring_reservations order by created_at")]


def test_fix05_reservation_is_closed_when_the_cost_cannot_be_computed(client, live, monkeypatch):
    from app.core import screening

    def broken(usage, scorer):
        raise TypeError("planted failure")

    monkeypatch.setattr(screening, "_actual", broken)
    run_with(client, 1)
    run_worker()
    with admin() as a:
        assert reservations(a) == ["settled"], "the call was made: counted in full (fail closed), never left open"
        assert ledger(a)[1] == 0


def test_fix05_reservation_is_closed_when_the_final_transaction_fails(client, live, monkeypatch):
    from app.core import screening

    def broken(*args, **kwargs):
        raise psycopg.OperationalError("planted failure")

    monkeypatch.setattr(screening, "_store_fields", broken)
    run_with(client, 1)
    run_worker()
    with admin() as a:
        assert reservations(a) == ["settled"], "the call was billed: settled, never left open"
        spent, reserved = ledger(a)
        assert reserved == 0 and spent > 0


# 8. Merging chunks prefers an answer with evidence -------------------------------------------------------------------


def test_fix05_chunk_merge_keeps_the_answer_with_a_valid_quote(fresh_db, client, monkeypatch):
    from app.adapters import scoring
    from app.adapters.scoring.standin import StandInScorer
    from app.core import screening
    from app.ports.scoring import RawScore, Usage

    class TwoChunks(StandInScorer):
        """Chunk 1 claims 90 with a quote that isn't in the text (dropped); chunk 2 gives 60 with a real one."""

        def send(self, body: bytes) -> RawScore:
            request = json.loads(body)
            if "Fillerone" in request["text"]:
                answer = {"score": 90, "quotes": ["This sentence appears nowhere in the CV."]}
            else:
                answer = {"score": 60, "quotes": [next(l.strip() for l in request["text"].splitlines() if len(l.strip()) >= 8)]}
            return RawScore(json.dumps({"criteria": [answer for _ in request["criteria"]]}), Usage(0, 0, Decimal(0)))

    monkeypatch.setattr(scoring, "select", lambda: TwoChunks())
    filler = "Fillerone warehouse rota notes for the weekend shift.\n\n"
    first = filler * ((screening.CHUNK_CHARS - 2000) // len(filler))
    second = "Experience: Built React dashboards for a logistics company.\n" + "Led code reviews for four engineers.\n" * 80
    cv = first + second
    assert len(cv) > screening.CHUNK_CHARS and len(screening.chunks(cv)) == 2 and "Fillerone" not in screening.chunks(cv)[1]
    rid, run_id, ids = run_with(client, 1, cv=cv)
    run_worker()
    with admin() as a:
        result = run_results(a, run_id)[ids[0]]
    assert (result["status"], result["band"], result["score"]) == ("scored", "B", 60)


# 3. ITviec (B-14): a number in the phone field is read as a phone; other non-text values are empty ----------------


def itviec_person(n, **fields):
    return {"itviec_id": f"ITV-95{n:02d}", "ho_ten": f"Fix Năm Người {n}", "email": f"test.fix05.{n}@example.vn",
            "so_dien_thoai": f"0900 095 {n:03d}", "ky_nang": ["Go"], "kinh_nghiem_nam": 3, "cv_text": "Go developer.",
            **fields}


def test_fix05_itviec_non_text_fields_do_not_fail_the_batch(fresh_db, client, admin_conn):
    from app.adapters.inbound import boards

    export = {"export_id": "ITV-FIX05", "candidates": [
        itviec_person(1),
        itviec_person(2, so_dien_thoai=84912345678, ky_nang=["Go", 7]),  # a phone as a JSON number that reads: accepted
        itviec_person(3, ho_ten=12345, email=678, so_dien_thoai=912345679, cv_text={"text": "x"}),  # unreadable: review
    ]}
    body = json.dumps(export, ensure_ascii=False).encode()
    rows = boards.parse_board("itviec", body)
    assert [r["phone"] for r in rows] == ["0900 095 001", "84912345678", "912345679"], "a number is the phone as text"
    assert (rows[2]["name"], rows[2]["email"], rows[2]["cv_text"]) == (None, None, ""), "other non-text values are empty"
    assert rows[1]["skills"] == ["Go"], "only text skills"
    login(client, "cb_recruiter")
    job = upload_ok(client, "itviec", body, "x.json", content_type="application/json")
    run_worker()
    j = job_row(admin_conn, job)
    assert (j["status"], j["rows"], j["created"], j["needs_review"]) == ("done", 3, 2, 1)
    accepted = admin_conn.execute("select phone_norm from candidates where email = 'test.fix05.2@example.vn'").fetchone()
    assert accepted == ("+84912345678",), "the number went through the normal phone normalisation"
    assert review_rows(admin_conn, job)[2] == ("needs_review", "missing_name_and_contact"), \
        "normalisation rejected it and nothing else identifies the row: review, as usual"


# 4. The guest cookie is Secure on the hosted demo: tests/test_deploy_prod.py ------------------------------------------


# 7. The dev scripts refuse a hosted-demo checkout -------------------------------------------------------------------


def test_fix05_fullapp_env_refuses_a_hosted_demo_checkout(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "fullapp_env.sh", tmp_path / "scripts" / "fullapp_env.sh")

    def source():
        return subprocess.run(["bash", "-c", "source scripts/fullapp_env.sh && echo SOURCED"], cwd=tmp_path,
                              capture_output=True, text=True, timeout=30)

    plain = source()
    assert plain.returncode == 0 and "SOURCED" in plain.stdout, plain.stderr
    (tmp_path / ".env.prod").write_text("PLACEHOLDER=1\n")
    refused = source()
    assert refused.returncode == 3 and "SOURCED" not in refused.stdout
    assert "REFUSED: hosted-demo checkout" in refused.stderr


# 10. The Bench ERP simulator: one statement each for Roll off and the fail counter (B-24) --------------------------


def test_fix05_double_click_roll_off_sends_one_event(bench, admin_conn):
    """Both clicks read 'not rolled off' before either writes: the test holds the engineer's row, so both requests
    reach their write, then lets go."""
    holder = psycopg.connect(admin_dsn())
    try:
        holder.execute("select 1 from sim_bench_engineers where erp_id = 'ERP-ENG-111' for update")
        with ThreadPoolExecutor(2) as pool:
            clicks = [pool.submit(roll_off, "ERP-ENG-111") for _ in range(2)]
            assert sims_waiting(admin_conn, 2) == 2, "both clicks wait at their write"
            holder.rollback()
            codes = [c.result(timeout=15).status_code for c in clicks]
    finally:
        holder.close()
    assert all(c in (200, 303) for c in codes)
    assert admin_conn.execute("select count(*) from outbox where kind = 'availability.released'").fetchone()[0] == 1
    assert len(events_named(admin_conn, "bench_rolloff_received")) <= 1


def test_fix05_fail_counter_loses_no_count_under_two_calls(bench, admin_conn):
    set_fail_next("on")  # 3
    holder = psycopg.connect(admin_dsn())
    try:
        holder.execute("select 1 from sim_settings where key = 'bench_fail_next' for update")
        with ThreadPoolExecutor(2) as pool:
            calls = [pool.submit(bench_post, placement_body()) for _ in range(2)]
            assert sims_waiting(admin_conn, 2) == 2, "both calls wait at their write"
            holder.rollback()
            codes = sorted(c.result(timeout=15).status_code for c in calls)
    finally:
        holder.close()
    assert codes == [503, 503]
    assert admin_conn.execute("select value from sim_settings where key = 'bench_fail_next'").fetchone()[0] == 1


# 15. The event console looks ids up by primary key ------------------------------------------------------------------


def test_fix05_console_lookups_compare_uuids_not_text():
    """The planner picks a sequential scan on tables this small whatever the query, so a plan check can't tell; the
    source can: `id::text = any(...)` can't use the primary key, `id = any(%s::uuid[])` can."""
    source = (ROOT / "app" / "web" / "routes.py").read_text(encoding="utf-8")
    assert "id::text = any(" not in source and source.count("::uuid[]") >= 3


def test_fix05_console_survives_an_id_that_is_not_a_uuid(fresh_db, client, admin_conn):
    admin_conn.execute(
        "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) values ('silico', "
        "'pool_search', 'search_button', '{}', %s)",
        (json.dumps({"candidate_id": "not-a-uuid", "hire_id": "nor-this", "row_id": "x"}),))
    login(client, "silico_pod_a")
    assert client.get("/events/recent").status_code == 200
