"""C-15-009: the live scripts' guards, against the fake endpoint only (the socket guard blocks openrouter.ai).

scripts/live_15.py is what live_smoke_15.sh and live_calibrate_15.sh run. Here: it refuses without the flag, the key or a
known model, before touching the DB; its budget check stops before the call that could pass the budget; the smoke path
runs end to end through the worker's own handler and prints its report.
"""

import importlib.util
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from conftest import FAKE_KEY, admin_dsn

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "live_15.py"


def live_15():
    spec = importlib.util.spec_from_file_location("live_15", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("env, args", [
    ({"AI_SCORING_LIVE": "0", "OPENROUTER_API_KEY": FAKE_KEY}, ["smoke"]),
    ({"AI_SCORING_LIVE": "1"}, ["calibrate"]),
    ({"AI_SCORING_LIVE": "1", "OPENROUTER_API_KEY": FAKE_KEY}, ["calibrate", "--model", "openai/not-pinned"]),
    ({"AI_SCORING_LIVE": "1", "OPENROUTER_API_KEY": FAKE_KEY}, ["smoke", "--model", "anthropic/claude-haiku-5.5"]),
    ({"AI_SCORING_LIVE": "1", "OPENROUTER_API_KEY": FAKE_KEY}, ["smoke"]),  # OPENROUTER_URL is the fake (conftest)
    ({"AI_SCORING_LIVE": "1", "OPENROUTER_API_KEY": FAKE_KEY, "OPENROUTER_URL": "http://openrouter.ai/api/v1"}, ["calibrate"]),
    ({"AI_SCORING_LIVE": "1", "OPENROUTER_API_KEY": FAKE_KEY, "OPENROUTER_URL": "https://openrouter.ai.evil.example/api/v1"}, ["smoke"]),
])
def test_live_script_refuses_before_touching_anything(monkeypatch, capsys, env, args):
    script = live_15()
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(script, "fresh_test_db", lambda: pytest.fail("the DB was touched before the refusal"))
    monkeypatch.setattr(script, "SPEND_FILE", Path("/nonexistent/never-written.json"))
    with pytest.raises(SystemExit) as exit_:
        script.main(args)
    assert exit_.value.code == 2 and "REFUSED" in capsys.readouterr().err


def setup_run(script, scorer, n: int) -> tuple[str, list[str]]:
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        rid = script.open_requisition(admin)
        ids = [r[0] for r in admin.execute("select id::text from candidates where tenant_id = 'silico' order by id limit %s", (n,))]
    return rid, ids


def test_budget_stops_before_the_call_that_would_pass_it(openrouter, monkeypatch):
    from app.adapters import scoring

    monkeypatch.setattr(scoring, "select", scoring.select)  # drain() patches it; restored after the test
    openrouter.mode("no_usage")  # no usage: each call settles its whole worst case (fail closed)
    script = live_15()
    # a seeded CV's call has a worst case of about 0.0014 (2,000 to 4,500 bytes): 0.002 leaves room for one, not two
    scorer = script.Budgeted(Decimal("0.002"), script.DEFAULT_MODEL, FAKE_KEY)
    rid, ids = setup_run(script, scorer, 3)
    run_id, _ = script.start(rid, scorer, ids)
    script.drain(run_id, scorer)
    assert scorer.stopped and "stopped before call 2" in scorer.stopped
    assert openrouter.count() == 1, "exactly one call reached the endpoint"
    spent, reserved = script.ledger()
    assert reserved == 0 and spent <= scorer.budget, (spent, reserved)


def test_smoke_path_scores_through_the_worker_and_reports(openrouter, monkeypatch, capsys):
    from app.adapters import scoring

    monkeypatch.setattr(scoring, "select", scoring.select)
    script = live_15()
    scorer = script.Budgeted(script.BUDGET["smoke"], script.DEFAULT_MODEL, FAKE_KEY)
    rid, ids = setup_run(script, scorer, 2)
    run_id, _ = script.start(rid, scorer, ids)
    script.drain(run_id, scorer)
    assert scorer.stopped is None and openrouter.count() == 2
    assert {r["status"] for r in script.results(run_id)} <= {"scored", "insufficient_evidence"}
    script.report_smoke(run_id, sum(script.ledger()) - scorer.start)
    assert "budget 0.25): OK" in capsys.readouterr().out


def test_live_script_refuses_when_cumulative_spend_would_pass_4_usd(monkeypatch, capsys, tmp_path):
    script = live_15()
    spend_file = tmp_path / "spend.json"
    spend_file.write_text('{"runs": [{"usd": "3.80", "final": true}]}')
    monkeypatch.setattr(script, "SPEND_FILE", spend_file)
    monkeypatch.setattr(script, "fresh_test_db", lambda: pytest.fail("the DB was touched before the refusal"))
    monkeypatch.setenv("AI_SCORING_LIVE", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    monkeypatch.setenv("OPENROUTER_URL", "https://openrouter.ai/api/v1")  # refused on spend first; the socket guard blocks it anyway
    with pytest.raises(SystemExit) as exit_:
        script.main(["smoke"])  # 3.80 + 0.25 > 4.00
    assert exit_.value.code == 2 and "4.00" in capsys.readouterr().err
    spend_file.write_text("not json")
    with pytest.raises(SystemExit):
        script.main(["smoke"])  # unreadable: refuse, never assume empty
    assert spend_file.read_text() == "not json"


def test_calibrate_live_runs_both_passes_and_prints_every_section(openrouter, monkeypatch, capsys, tmp_path):
    import json

    from app.adapters import scoring

    monkeypatch.setattr(scoring, "select", scoring.select)
    script = live_15()  # live() is main() after its checks; main() itself refuses the fake URL (test above)
    monkeypatch.setattr(script, "SPEND_FILE", tmp_path / "spend.json")  # never the real one
    (tmp_path / "spend.json").write_text('{"runs": [{"usd": "1.00", "final": true}]}')
    script.live("calibrate", script.DEFAULT_MODEL)
    out = capsys.readouterr().out
    for section in ("Ledger before", "What pass 1 sends: 46 calls", "Ledger after", "Cost per evaluation",
                    "Pass-2 cache hit rate: 100%", "Median band, senior", "Latency of live calls",
                    "Injection fixtures", "injection_vi_fake_system", "Cost of this invocation"):
        assert section in out, (section, out[-2000:])
    assert "BUDGET STOP" not in out
    runs = json.loads((tmp_path / "spend.json").read_text())["runs"]
    assert len(runs) == 2 and runs[1]["final"] is True and runs[1]["mode"] == "calibrate"
    assert Decimal(runs[1]["usd"]) == sum(script.ledger()) > 0, "the run's entry holds the ledger's actual use"
