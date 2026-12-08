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
    ({"AI_SCORING_LIVE": "1", "OPENROUTER_API_KEY": FAKE_KEY}, ["smoke", "--model", "deepseek/deepseek-v4-flash-0731"]),
    ({"AI_SCORING_LIVE": "1", "OPENROUTER_API_KEY": FAKE_KEY}, ["calibrate", "--model", "~deepseek/deepseek-flash-latest"]),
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
    # a seeded CV's call has a worst case of 0.0030 to 0.0038 (2,000 to 4,500 bytes): 0.005 leaves room for one, not two
    scorer = script.Budgeted(Decimal("0.005"), script.DEFAULT_MODEL, FAKE_KEY)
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
    monkeypatch.setenv("OPENROUTER_URL", "https://openrouter.ai/api/v1")  # the socket guard blocks it anyway
    monkeypatch.setattr(script, "key_status", lambda key: {"limit": 10, "limit_remaining": 9.5, "usage": 0.5})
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
    from app.core import screening

    monkeypatch.setattr(screening, "validate", screening.validate)  # run() wraps it with MalformedCounter; restored after
    script = live_15()  # live() is main() after its checks; main() itself refuses the fake URL (test above)
    keys = []
    monkeypatch.setattr(script, "key_status", lambda key: keys.append(key) or {"limit": 10, "limit_remaining": 9.5, "usage": 0.5})
    monkeypatch.setattr(script, "SPEND_FILE", tmp_path / "spend.json")  # never the real one
    (tmp_path / "spend.json").write_text('{"runs": [{"usd": "1.00", "final": true}]}')
    script.live("calibrate", script.DEFAULT_MODEL)
    out = capsys.readouterr().out
    for section in ("Ledger before", "What pass 1 sends: 56 calls", "Ledger after", "Cost per evaluation: ",
                    "over n=56 misses", "Pass-2 cache hit rate: 100% of n=56", "Latency of live calls", ", n=56",
                    "malformed_output: attempt level 0 of 56", "result level 0 results", "Citations (pass 1, n=56 evaluations)",
                    "on a flagged line", "Bands by years of experience", "<= 2 years         n=12 ", "3-7 years          n=15 ",
                    ">= 8 years         n=23 ", "<= 4096 chars      n=40 ", "> 4096 chars       n=10 ",
                    "Long CVs (pass 1, n=10)", "long_senior_01   chunks 1", "long senior        n=5 ",
                    "Accepted citations starting after character 4096:",
                    "seed data: 6 of 14 CVs labelled junior claim >= 8 years",
                    "Injection fixtures", "injection_vi_fake_system", "Cost of this invocation"):
        assert section in out, (section, out[-2000:])
    assert "BUDGET STOP" not in out
    assert out.count("limit_remaining 9.5") == 2 and len(keys) == 2, "the key is read before and after the run"
    runs = json.loads((tmp_path / "spend.json").read_text())["runs"]
    assert len(runs) == 2 and runs[1]["final"] is True and runs[1]["mode"] == "calibrate"
    assert Decimal(runs[1]["usd"]) == sum(script.ledger()) > 0, "the run's entry holds the ledger's actual use"


@pytest.mark.parametrize("status", [None, {"limit": None, "limit_remaining": None, "usage": 1.0},
                                    {"limit": 10, "limit_remaining": 0.20, "usage": 9.8}])
def test_live_refuses_without_a_limited_key_holding_the_budget(monkeypatch, capsys, tmp_path, status):
    script = live_15()
    monkeypatch.setattr(script, "SPEND_FILE", tmp_path / "spend.json")
    monkeypatch.setattr(script, "key_status", lambda key: status)
    monkeypatch.setattr(script, "fresh_test_db", lambda: pytest.fail("the DB was touched before the refusal"))
    with pytest.raises(SystemExit) as exit_:
        script.live("smoke", script.DEFAULT_MODEL)  # unreadable, no limit, or 0.20 left < 0.25
    assert exit_.value.code == 2 and "REFUSED" in capsys.readouterr().err
    assert not (tmp_path / "spend.json").exists(), "refused before the spend file was written"


@pytest.mark.parametrize("mode, code, shown", [("404", "http_404", "'fake error 404'"),
                                               ("error_with_contact", "http_404", "'[redacted]'"),
                                               ("400", "http_400", "'fake error 400'")])
def test_provider_error_is_printed_on_the_terminal_only(openrouter, monkeypatch, capsys, mode, code, shown):
    from app.adapters import scoring

    monkeypatch.setattr(scoring, "select", scoring.select)
    openrouter.mode(mode)
    script = live_15()
    scorer = script.Budgeted(script.BUDGET["smoke"], script.DEFAULT_MODEL, FAKE_KEY)
    rid, ids = setup_run(script, scorer, 1)
    run_id, _ = script.start(rid, scorer, ids)
    script.drain(run_id, scorer)
    out = capsys.readouterr().out
    status = mode if mode.isdigit() else "404"
    assert f"== Provider error {code}: status {status}, error.code {status}, error.message {shown}" in out, out
    assert '"data_collection": "deny"' in out and "model deepseek/deepseek-v4.1-flash-1017" in out
    assert "test.leak@example.vn" not in out
    (result,) = script.results(run_id)
    assert (result["status"], result["reason_code"]) == ("failed", code), "the exact status, as a code"
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        stored = " ".join(str(r) for r in admin.execute(
            "select properties::text from events union all select coalesce(last_error, '') from outbox "
            "union all select coalesce(reason_code, '') from screening_results"))
    assert "fake error" not in stored and "No endpoints" not in stored and "leak@" not in stored


def test_years_come_from_the_cv_text():
    years = live_15().years_of_experience
    assert years("Số năm kinh nghiệm / Years of experience: 12\nfoo") == 12
    assert years("Kinh nghiệm làm việc / Work Experience\nAcme (2019–2022)\nBeta (2010-2013)") == 6
    assert years("Work Experience\nAcme (2020–present)") >= 6
    assert years("Education (2010–2014)\nno heading for experience") is None


def test_long_calibration_cvs_hide_the_evidence_past_the_as_is_cut():
    from scripts.cv_pii_board import AS_IS_TRUNCATION, calibration_long_cvs

    script, cvs = live_15(), calibration_long_cvs()
    assert len(cvs) == 10 and [c["level"] for c in cvs].count("senior") == 5
    for c in cvs:
        text, head = c["cv"], c["cv"][:AS_IS_TRUNCATION]
        assert 15_000 <= len(text) <= 28_000, (c["stem"], len(text))
        years = script.years_of_experience(text)
        assert (years >= 8) if c["level"] == "senior" else (years <= 2), (c["stem"], years)
        assert text.index("Years of experience") > AS_IS_TRUNCATION, c["stem"]
        for word in ("Years of experience", " Go ", " Java", "Python", "mentor", "led a team", "(20"):
            assert word not in head, (c["stem"], word)


def test_malformed_counter_counts_every_attempt():
    script = live_15()
    counter = script.MalformedCounter()
    counter('{"criteria": []}', "text", 0)
    for content in ("Rated A", "not json"):
        with pytest.raises(script.screening.Malformed):
            counter(content, "text", 0)
    assert (counter.attempts, counter.malformed) == (3, 2)
