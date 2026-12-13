"""Scoring adapters (row 15). Client-neutral: one for every tenant, chosen by a flag, not by app/config/tenants.py.

check_mode() is the start-up gate (SPEC-22 FR-22-01); select() picks the scorer for a new run (SPEC-15 FR-15-08)."""

import os
import sys

from app import settings

MISSING_KEY = "AI_SCORING_LIVE=1 but OPENROUTER_API_KEY is not set"
PLACEHOLDER_KEY = "AI_SCORING_LIVE=1 but OPENROUTER_API_KEY is a placeholder: put the real key in .env.prod"
UNUSED_KEY = "scoring: OPENROUTER_API_KEY is set but unused (AI_SCORING_LIVE is not 1): remove it from .env.prod"
PLACEHOLDER_WORDS = ("dummy", "placeholder", "example")


def under_pytest() -> bool:
    return "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ  # the env var also covers a worker a test spawns


def _check_caps() -> None:
    """Live needs both caps: explicit in prod (no compose default there), total in (0, 5.00], daily in (0, total]."""
    from app.core import spend

    if settings.is_prod():
        for name, raw in (("SCORING_CAP_USD", settings.scoring_cap_usd()),
                          ("SCORING_DAILY_CAP_USD", settings.scoring_daily_cap_usd())):
            if raw is None:
                raise RuntimeError(f"AI_SCORING_LIVE=1 in prod needs {name} in .env.prod")
    total = spend.parse_usd(settings.scoring_cap_usd(), "SCORING_CAP_USD")
    if total is not None and (total <= 0 or (settings.is_prod() and total > spend.HARD_CAP_USD)):
        raise RuntimeError(f"SCORING_CAP_USD must be above 0 and at most {spend.HARD_CAP_USD}")
    daily = spend.parse_usd(settings.scoring_daily_cap_usd(), "SCORING_DAILY_CAP_USD")
    if daily is not None and (daily <= 0 or daily > spend.cap()):
        raise RuntimeError("SCORING_DAILY_CAP_USD must be above 0 and at most SCORING_CAP_USD")


def _check_key() -> None:
    key = settings.openrouter_api_key()
    if not key:
        raise RuntimeError(MISSING_KEY)
    if settings.placeholder(key) or any(word in key.lower() for word in PLACEHOLDER_WORDS):
        raise RuntimeError(PLACEHOLDER_KEY)


def check_mode(worker: bool = False) -> str:
    """"standin", "sim" or "live", or raise with a message naming the variable, never a value. The app and the worker
    call it at start-up; only the worker (worker=True) needs the key. Flag off: a key left in prod's env is never used,
    and says so once, so going back to sim is an env change and a restart (SPEC-22 FR-22-01)."""
    mode = settings.ai_scoring()  # an unknown AI_SCORING raises
    if not settings.ai_scoring_live():
        if settings.is_prod() and settings.openrouter_api_key():
            print(UNUSED_KEY, flush=True)
        return mode
    _check_caps()
    if worker:
        _check_key()
    return "live"


def fallback():
    """The simulator: a live run's fallback after provider failures, and the scorer of pre-runs (SPEC-22 FR-22-06, 10)."""
    from app.adapters.scoring.sim import SimScorer
    return SimScorer()


def for_run(model_code: str, in_fallback: bool):
    """The scorer a run's next try uses (SPEC-22 FR-22-10): the simulator once the run is in fallback; else the scorer
    configured now if it is the run's model; else the run's own sim or stand-in; else (the run's model is no longer
    configured, say live switched off mid-run) the scorer configured now."""
    if in_fallback:
        return fallback()
    current = select()
    if current.model_code == model_code:
        if settings.demo_inspector() and settings.ai_scoring_live():  # demo faults never reach the provider (FR-22-15)
            current.demo_faults = fallback().base_url
        return current
    if model_code == "sim-v1":
        return fallback()
    if model_code == "standin-v1":
        from app.adapters.scoring.standin import StandInScorer
        return StandInScorer()
    return current


def select():
    """The scorer a new run is started with. Live when AI_SCORING_LIVE == "1" (the key only in the worker: the app's
    scorer plans and never sends); else SimScorer for AI_SCORING=sim (prod and pytest too: it never leaves the compose
    network), else the stand-in. Live under pytest raises (tests build OpenRouterScorer against the fake endpoint)."""
    if settings.ai_scoring_live():
        if under_pytest():
            raise RuntimeError("live scoring selected under pytest: build OpenRouterScorer against the fake endpoint")
        from app.adapters.scoring.openrouter import OpenRouterScorer  # C-15-005
        return OpenRouterScorer(url=settings.openrouter_url(), api_key=settings.openrouter_api_key())
    if settings.ai_scoring() == "sim":
        return fallback()
    from app.adapters.scoring.standin import StandInScorer
    return StandInScorer()
