"""C-15-001 (built by C-15-003 and C-15-006): the stand-in scorer, the selector and the socket guard (SPEC-15 FR-15-07,
FR-15-08; AC-15-05, 06, 07).

The contract these tests pin (conftest "AI screening (row 15)"): StandInScorer().score(masked_text, criteria) -> RawScore
whose content is {"criteria": [{"score", "quotes"}]}; model_code "standin-v1", prices 0. For each criterion, its words of
3+ letters (lower-cased, accents kept); each line containing one of them is a hit; score = 100 × found ÷ words; the quote
is the first hit line, trimmed, at most 300 characters. app.adapters.scoring.select() raises under pytest if it would pick
the live adapter. The worker refuses to start with AI_SCORING_LIVE=1 and no key.

Name keywords for `pytest -k`: standin.
"""

import json
import os
import socket
import subprocess
import sys
from decimal import Decimal

import httpx
import psycopg
import pytest

import conftest
from conftest import (CRITERIA, FAKE_KEY, TEST_DB, admin_dsn, add_candidates, login, need, open_requisition, run_results,
                      run_worker, set_criteria, start_run)

TEXT = ("Summary\n"
        "Built React dashboards for four years\n"
        "Shipped to production weekly\n"
        "Giao tiếp tiếng Anh tốt, đọc tài liệu kỹ thuật\n")


def standin():
    return need("app.adapters.scoring.standin", "C-15-003").StandInScorer()


def answer(raw) -> list[dict]:
    return json.loads(raw.content)["criteria"]


# AC-15-05 -------------------------------------------------------------------------------------------------------------


def test_standin_socket_guard_blocks_openrouter():
    before = len(conftest.NETWORK_TRIES)
    with pytest.raises(conftest.OpenRouterBlocked):
        socket.getaddrinfo("openrouter.ai", 443)
    with pytest.raises(httpx.ConnectError):
        httpx.get("https://api.openrouter.ai/v1/models", timeout=2)
    tried = conftest.NETWORK_TRIES[before:]
    del conftest.NETWORK_TRIES[before:]  # this test tried on purpose; the autouse check would fail it otherwise
    assert tried == ["openrouter.ai", "api.openrouter.ai"]
    assert socket.getaddrinfo("127.0.0.1", 80), "other hosts still resolve"


def test_standin_is_what_a_run_uses_with_the_flag_off(fresh_db, client, sims_server):
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        rid = open_requisition(admin)
        add_candidates(admin, "silico", 3)
        start = admin.execute("select coalesce(max(id), 0) from sim_openrouter_requests").fetchone()[0]
    login(client, "silico_pod_a")
    assert set_criteria(client, rid, CRITERIA).status_code == 303
    run_id = start_run(client, rid)
    run_worker()
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        results = run_results(admin, run_id)
        sent = admin.execute("select count(*) from sim_openrouter_requests where id > %s", (start,)).fetchone()[0]
    assert {r["model_code"] for r in results.values()} == {"standin-v1"}
    assert {r["status"] for r in results.values()} <= {"scored", "insufficient_evidence"}
    assert sent == 0, "the stand-in sends nothing, not even to the fake endpoint"


# AC-15-06 -------------------------------------------------------------------------------------------------------------


def test_standin_selected_with_the_flag_off(monkeypatch):
    scoring = need("app.adapters.scoring", "C-15-003")
    monkeypatch.setenv("AI_SCORING_LIVE", "0")
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    assert scoring.select().model_code == "standin-v1"


def test_standin_selector_refuses_the_live_adapter_under_pytest(monkeypatch):
    scoring = need("app.adapters.scoring", "C-15-003")
    monkeypatch.setenv("AI_SCORING_LIVE", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    with pytest.raises(RuntimeError, match="pytest"):
        scoring.select()


def worker_output(env_changes: dict, drop: tuple = ()) -> tuple[int | None, str]:
    """Run python -m app.worker --once on the test DB (drain, then exit). Returns (exit code, output); (None, …) if it
    was still running after 30 s, a guard only."""
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update(DB_NAME=TEST_DB, **env_changes)
    try:
        done = subprocess.run([sys.executable, "-m", "app.worker", "--once"], env=env, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return None, out
    return done.returncode, done.stdout + done.stderr


def test_standin_worker_once_drains_and_exits(fresh_db):
    code, out = worker_output({"AI_SCORING_LIVE": "0"})
    assert code == 0, f"exit {code}: {out[-300:]}"
    assert "stopped" in out


def test_standin_never_replaces_a_missing_key(fresh_db):
    code, out = worker_output({"AI_SCORING_LIVE": "1"}, drop=("OPENROUTER_API_KEY",))
    assert code not in (None, 0), f"the worker kept running or exited 0: {out[-300:]}"
    assert "AI_SCORING_LIVE=1 but OPENROUTER_API_KEY is not set" in out


# AC-15-07 -------------------------------------------------------------------------------------------------------------


def test_standin_scores_by_the_rule():
    raw = standin().score(TEXT, ["React production", "Kubernetes clusters", "Tiếng Anh giao tiếp"])
    assert answer(raw) == [
        {"score": 100, "quotes": ["Built React dashboards for four years"]},
        {"score": 0, "quotes": []},
        {"score": 100, "quotes": ["Giao tiếp tiếng Anh tốt, đọc tài liệu kỹ thuật"]},
    ]


def test_standin_partial_score_and_short_words_ignored():
    # "of" and "in" have fewer than 3 letters: the words are react, years, golang; 2 of 3 found
    raw = standin().score(TEXT, ["React of years in Golang"])
    assert answer(raw) == [{"score": 67, "quotes": ["Built React dashboards for four years"]}]


def test_standin_quote_trimmed_to_300():
    line = "React " + "x" * 400
    quote = answer(standin().score(f"Intro\n   {line}   \n", ["React"]))[0]["quotes"][0]
    assert quote == line[:300] and len(quote) == 300


def test_standin_never_quotes_a_line_under_8_characters():
    """SPEC-15 change log at C-15-003: a short hit line is skipped, so the stand-in never fails validation."""
    assert answer(standin().score("React\nSkills: Go\nBuilt React apps\n", ["React"])) == [
        {"score": 100, "quotes": ["Built React apps"]}]
    assert answer(standin().score("Intro line here\n  Go, SQL  \n", ["SQL"])) == [{"score": 100, "quotes": []}]


def test_standin_same_input_same_output_100_times():
    scorer = standin()
    first = scorer.score(TEXT, CRITERIA)
    for _ in range(100):
        assert scorer.score(TEXT, CRITERIA).content == first.content
    for entry in answer(first):
        assert all(q in TEXT for q in entry["quotes"]), "every quote is a substring of the masked text"


def test_standin_declares_no_cost():
    scorer = standin()
    assert scorer.model_code == "standin-v1"
    assert scorer.price_prompt == Decimal(0) and scorer.price_completion == Decimal(0)
    usage = scorer.score(TEXT, CRITERIA).usage
    assert usage.cost_usd == Decimal(0)
