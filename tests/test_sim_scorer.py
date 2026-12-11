"""C-16-001 (built by C-16-003): scorer modes and SimScorer (SPEC-16 FR-16-01, 02; AC-16-01, 02, 03).

Contract: conftest "Demo controls (row 16)". SimScorer is chosen by AI_SCORING=sim, a flag, never by tenant; its URL is a
constant (sims:8001) that the selector never reads from OPENROUTER_URL; tests build it against the test sims.
Name keywords for `pytest -k`: sim_scorer.
"""

import inspect
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

import conftest
from conftest import (FAKE_KEY, SIM_FAKE, admin_dsn, events_named, ledger, need, run_results, run_with, run_worker)
from test_standin_scorer import worker_output

SPEND_FILE = Path(__file__).resolve().parent.parent / ".live_spend.json"  # scripts/live_15.py SPEND_FILE
REFUSED_ENVS = [  # FR-16-01: each makes the app and the worker refuse to start
    {"AI_SCORING": "sim", "AI_SCORING_LIVE": "1", "OPENROUTER_API_KEY": FAKE_KEY},
    {"AI_SCORING": "foo"},
]


def sim_module():
    return need("app.adapters.scoring.sim", "C-16-003")


def scoring():
    return need("app.adapters.scoring", "C-15-003")


def env(monkeypatch, **values):
    for key in ("AI_SCORING", "AI_SCORING_LIVE", "OPENROUTER_API_KEY", "DEPLOY_ENV", "OPENROUTER_URL"):
        monkeypatch.delenv(key, raising=False)
    for key, value in values.items():
        monkeypatch.setenv(key, value)


# AC-16-01 -------------------------------------------------------------------------------------------------------------


def test_sim_scorer_mode_setting(monkeypatch):
    from app import settings

    env(monkeypatch)
    assert settings.ai_scoring() == "standin", "unset AI_SCORING is the stand-in"
    env(monkeypatch, AI_SCORING="sim")
    assert settings.ai_scoring() == "sim"
    env(monkeypatch, AI_SCORING="foo")
    with pytest.raises(Exception, match="AI_SCORING"):
        settings.ai_scoring()


def test_sim_scorer_selected_by_the_flag(monkeypatch):
    env(monkeypatch, AI_SCORING="sim", AI_SCORING_LIVE="0")
    chosen = scoring().select()
    assert isinstance(chosen, sim_module().SimScorer) and chosen.model_code == "sim-v1"
    env(monkeypatch, AI_SCORING="standin")
    assert scoring().select().model_code == "standin-v1"


def test_sim_scorer_prod_allows_sim_and_still_refuses_live(monkeypatch):
    env(monkeypatch, DEPLOY_ENV="prod", AI_SCORING="sim", AI_SCORING_LIVE="0")
    assert scoring().select().model_code == "sim-v1"
    env(monkeypatch, DEPLOY_ENV="prod", AI_SCORING="sim", AI_SCORING_LIVE="1", OPENROUTER_API_KEY=FAKE_KEY)
    with pytest.raises(RuntimeError):
        scoring().select()


@pytest.mark.parametrize("changes", REFUSED_ENVS, ids=["sim_and_live", "unknown_mode"])
def test_sim_scorer_bad_mode_selector_refuses(monkeypatch, changes):
    env(monkeypatch, **changes)
    with pytest.raises(Exception, match="AI_SCORING"):
        scoring().select()


@pytest.mark.parametrize("changes", REFUSED_ENVS, ids=["sim_and_live", "unknown_mode"])
def test_sim_scorer_bad_mode_worker_refuses_to_start(seeded_db, changes):
    code, out = worker_output(changes)
    assert code == 2, f"exit {code}: {out[-300:]}"
    assert "refusing to start" in out and "AI_SCORING" in out
    assert FAKE_KEY not in out


@pytest.mark.parametrize("changes", REFUSED_ENVS, ids=["sim_and_live", "unknown_mode"])
def test_sim_scorer_bad_mode_app_refuses_to_start(seeded_db, monkeypatch, changes):
    from fastapi.testclient import TestClient

    from app.main import app

    env(monkeypatch, **changes)
    with pytest.raises(Exception, match="AI_SCORING"):
        with TestClient(app):
            pass


def test_sim_scorer_prod_worker_starts_in_sim_mode(monkeypatch):
    """The worker's start-up checks, in its order (app/worker.py main): prod with real secrets and AI_SCORING=sim passes
    both and gets the SimScorer. In-process since FIX-07: a prod worker refuses this suite's dev DB passwords (placeholders),
    and real ones would not connect to the test DB."""
    from app import settings
    from app.adapters import scoring

    for n, name in enumerate(settings.SECRET_ENV):
        monkeypatch.setenv(name, f"proof-{n:02d}-a8f3c1d9e07b5264")
    env(monkeypatch, DEPLOY_ENV="prod", AI_SCORING="sim", AI_SCORING_LIVE="0")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    settings.refuse_placeholder_secrets()
    assert type(scoring.select()).__name__ == "SimScorer"


# AC-16-02 -------------------------------------------------------------------------------------------------------------


def test_sim_scorer_url_is_a_constant_not_env(monkeypatch):
    module = sim_module()
    assert module.SIM_URL == "http://sims:8001/sim/openrouter/api/v1"
    source = inspect.getsource(module)
    assert "environ" not in source and "OPENROUTER_URL" not in source and "settings." not in source, "no env var reaches it"
    env(monkeypatch, AI_SCORING="sim", OPENROUTER_URL="https://openrouter.ai/api/v1")
    chosen = scoring().select()
    assert chosen._url == module.SIM_URL + "/chat/completions", "the selector's SimScorer posts to SIM_URL"


@pytest.mark.parametrize("url", ["https://openrouter.ai/api/v1", "http://openrouter.ai/api/v1",
                                 "https://sims:8001/sim/openrouter/api/v1", "http://sims.evil.example:8001/sim/openrouter/api/v1",
                                 "http://evil.example/sim/openrouter/api/v1", "http://localhost:8101/sim/openrouter/api/v1"])
def test_sim_scorer_refuses_any_other_host(url):
    with pytest.raises(ValueError):
        sim_module().SimScorer(url=url)


def test_sim_scorer_accepts_only_its_two_hosts():
    module = sim_module()
    for url in (module.SIM_URL, SIM_FAKE):
        assert module.SimScorer(url=url).model_code == "sim-v1"


def test_sim_scorer_is_free_and_not_live():
    screening = need("app.core.screening", "C-15-006")
    scorer = sim_module().SimScorer(url=SIM_FAKE)
    assert scorer.price_prompt == 0 and scorer.price_completion == 0
    assert screening.is_live(scorer) is False
    assert scorer._key != FAKE_KEY, "a dummy key of its own"


def test_sim_scorer_run_never_reaches_openrouter(sim, client, monkeypatch):
    monkeypatch.setenv("OPENROUTER_URL", "https://openrouter.ai/api/v1")
    tries = len(conftest.NETWORK_TRIES)
    run_with(client, 3)
    run_worker()
    assert sim.count() == 3, "every call went to the sims fake"
    assert len(conftest.NETWORK_TRIES) == tries, "the socket guard saw no try to reach openrouter.ai"


# AC-16-03 -------------------------------------------------------------------------------------------------------------


def test_sim_scorer_run_costs_nothing(sim, client):
    spend_before = SPEND_FILE.read_bytes() if SPEND_FILE.exists() else None
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        ledger_before = ledger(a)
        reservations_before = a.execute("select count(*) from scoring_reservations").fetchone()[0]
    rid, run_id, ids = run_with(client, 5)
    run_worker()
    assert sim.count() == 5
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        results = run_results(a, run_id)
        evaluated = events_named(a, "screening_evaluated", run_id=run_id)
        assert ledger(a) == ledger_before, "the ledger is never written"
        assert a.execute("select count(*) from scoring_reservations").fetchone()[0] == reservations_before
    assert len(results) == 5
    assert all(r["status"] in ("scored", "insufficient_evidence") for r in results.values())
    assert all(r["cost_usd"] == Decimal(0) and r["model_code"] == "sim-v1" for r in results.values())
    assert len(evaluated) == 5 and all(e["model"] == "sim-v1" and e["token_cost_usd"] == 0 for e in evaluated)
    spend_after = SPEND_FILE.read_bytes() if SPEND_FILE.exists() else None
    assert spend_after == spend_before, ".live_spend.json not created or changed"
