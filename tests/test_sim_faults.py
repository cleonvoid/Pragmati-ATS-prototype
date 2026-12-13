"""C-16-001 (built by C-16-003 and C-16-005): the fault plan in sims, fault answers never cached, the plain per-CV states
(SPEC-16 FR-16-03, 04, 05; AC-16-04).

N counts calls, not CVs: a CV tries up to 3 times, so 3 calls of timeout, http_500 or malformed fail one CV. A
low_confidence answer is valid, so the CV is done after one call and 2 stay in the plan.
Name keywords for `pytest -k`: faults.
"""

import json
import re
import time

import httpx
import html
import psycopg
import pytest

from conftest import (CRITERIA, LOW_TEXT, PAUSED_TEXT, SIM_FAKE, SLOW_FAULT_SECONDS, admin_dsn, clear_faults, failed_text, fault_state, need,
                      run_page, run_results, run_row, run_with, run_worker, set_fault, start_run)

MASKED = "Summary: [NAME], frontend developer\nReact production dashboards for logistics\nLeads code reviews weekly\n"


def body() -> bytes:
    return need("app.adapters.scoring.sim", "C-16-003").SimScorer(url=SIM_FAKE).build(MASKED, CRITERIA)


def call_fake() -> httpx.Response:
    return httpx.post(f"{SIM_FAKE}/chat/completions", content=body(), headers={"Content-Type": "application/json"}, timeout=10)


def test_faults_kinds_match_the_database(admin_conn):
    from app.core.events import FAULT_KINDS

    check = admin_conn.execute("select pg_get_constraintdef(oid) from pg_constraint "
                               "where conrelid = 'sim_openrouter_faults'::regclass and contype = 'c' "
                               "and pg_get_constraintdef(oid) like '%kind%'").fetchone()[0]
    assert set(re.findall(r"'([a-z_0-9]+)'", check)) == FAULT_KINDS


# The sims endpoint (FR-16-03) -----------------------------------------------------------------------------------------


def test_faults_start_cleared(sim):
    assert fault_state() == {"kind": "none", "remaining": 0}


@pytest.mark.parametrize("sent", [{"kind": "meteor", "count": 3}, {"kind": "timeout", "count": 0},
                                  {"kind": "timeout", "count": 31}, {"kind": "timeout"}, {"kind": "timeout", "count": "x"}])
def test_faults_bad_input_is_422_and_changes_nothing(sim, sent):
    set_fault("http_500", 2)
    r = httpx.post(f"{SIM_FAKE.rsplit('/api/v1', 1)[0]}/faults", json=sent, timeout=5)
    assert r.status_code == 422
    assert fault_state() == {"kind": "http_500", "remaining": 2}


def test_faults_one_taken_per_call_then_normal(sim):
    set_fault("http_500", 2)
    answers = [call_fake() for _ in range(3)]
    assert [r.status_code for r in answers] == [500, 500, 200]
    assert [r.headers.get("X-Sim-Fault") for r in answers] == ["http_500", "http_500", None]
    assert fault_state()["remaining"] == 0 and sim.count() == 3


def test_faults_low_confidence_and_malformed_answers(sim):
    set_fault("low_confidence", 1)
    r = call_fake()
    assert r.status_code == 200 and r.headers.get("X-Sim-Fault") == "low_confidence"
    entries = json.loads(r.json()["choices"][0]["message"]["content"])["criteria"]
    assert len(entries) == len(CRITERIA) and all(e == {"score": 10, "quotes": []} for e in entries)
    set_fault("malformed", 1)
    r = call_fake()
    assert r.status_code == 200 and r.headers.get("X-Sim-Fault") == "malformed"
    with pytest.raises(ValueError):
        json.loads(r.json()["choices"][0]["message"]["content"])


def test_faults_slow_is_a_late_but_valid_answer(sim):
    set_fault("slow", 1)
    started = time.monotonic()
    r = call_fake()
    took = time.monotonic() - started
    assert r.status_code == 200 and r.headers.get("X-Sim-Fault") == "slow"
    assert SLOW_FAULT_SECONDS - 0.2 <= took < 3, f"answered after {took:.1f} s: must be late, yet inside SimScorer's 3 s"
    entries = json.loads(r.json()["choices"][0]["message"]["content"])["criteria"]
    assert len(entries) == len(CRITERIA) and any(e["quotes"] for e in entries), "the mode-ok answer"


def test_faults_clear_and_seed_reset(sim, fresh_db):
    set_fault("timeout", 5)
    set_fault("none", 1)
    assert fault_state()["kind"] == "none"
    set_fault("timeout", 5)
    fresh_db()
    assert fault_state() == {"kind": "none", "remaining": 0}, "seed --reset resets the plan"


# AC-16-04 -------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind, status, code, calls, left", [
    ("timeout", "failed", "timeout", 3, 0),
    ("http_500", "failed", "http_500", 3, 0),
    ("malformed", "failed", "malformed_output", 3, 0),
    ("low_confidence", "insufficient_evidence", None, 1, 2),
    ("slow", "scored", None, 1, 2),
])
def test_faults_each_kind_on_a_one_cv_run(sim, client, kind, status, code, calls, left):
    set_fault(kind, 3)
    rid, run_id, ids = run_with(client, 1)
    run_worker(skip_backoff=True)
    assert sim.count() == calls
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        result = run_results(a, run_id)[ids[0]]
        cached = a.execute("select count(*) from scoring_cache where candidate_id = %s", (ids[0],)).fetchone()[0]
    assert (result["status"], result["reason_code"]) == (status, code)
    assert run_row(run_id)["finished_at"] is not None, "the run finishes with partial results"
    assert fault_state()["remaining"] == left
    assert cached == 0, "a fault answer is never cached"
    page = html.unescape(run_page(client, rid, run_id).text)
    shown = {"failed": failed_text(code) if status == "failed" else "", "insufficient_evidence": LOW_TEXT, "scored": 'data-status="scored"'}
    assert shown[status] in page
    poll = client.get(f"/requisitions/{rid}/screenings/{run_id}", headers={"HX-Request": "true"}).text
    assert "hx-trigger" not in poll, "a finished run stops polling"


def test_faults_low_confidence_is_not_replayed_from_the_cache(sim, client):
    set_fault("low_confidence", 1)
    rid, first, ids = run_with(client, 1)
    run_worker()
    second = start_run(client, rid)
    run_worker()
    assert sim.count() == 2, "the second run calls the model again: the fault answer wasn't cached"
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        result = run_results(a, second)[ids[0]]
    assert result["cache_hit"] is False and result["status"] == "scored"


# FR-16-05: one wording (Q2, Q3) ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("code", ["timeout", "connect_error", "http_500", "http_429", "malformed_output", "provider_refused"])
def test_faults_every_failed_row_reads_the_same(code):
    from app.web.screening import status_text

    assert status_text({"status": "failed", "reason_code": code, "band": None, "score": None}) == failed_text(code)


def test_faults_insufficient_and_paused_wording():
    from app.web.screening import status_text

    base = {"band": None, "score": None}
    assert status_text({**base, "status": "insufficient_evidence", "reason_code": None}) == LOW_TEXT
    assert status_text({**base, "status": "not_screened", "reason_code": "ai_paused"}) == PAUSED_TEXT
