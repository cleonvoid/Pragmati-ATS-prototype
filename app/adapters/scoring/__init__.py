"""Scoring adapters (row 15). Client-neutral: one for every tenant, chosen by a flag, not by app/config/tenants.py.

select() is the only place that decides stand-in or live (SPEC-15 FR-15-08). The worker calls it as scoring.select()."""

import os
import sys

from app import settings

MISSING_KEY = "AI_SCORING_LIVE=1 but OPENROUTER_API_KEY is not set"
SIM_AND_LIVE = "AI_SCORING=sim and AI_SCORING_LIVE=1 together: pick one"
LIVE_IN_PROD = "DEPLOY_ENV=prod allows the stand-in or sim, never live: unset AI_SCORING_LIVE and OPENROUTER_API_KEY"


def under_pytest() -> bool:
    return "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ  # the env var also covers a worker a test spawns


def refuse_live_in_prod() -> None:
    """The hosted demo never makes real model calls: a live flag or any key there refuses to start (app and worker)."""
    if settings.is_prod() and (settings.ai_scoring_live() or settings.openrouter_api_key()):
        raise RuntimeError(LIVE_IN_PROD)


def check_mode() -> str:
    """The scorer mode, or raise: live in prod, an unknown AI_SCORING, or sim with live (SPEC-16 FR-16-01). The app and
    the worker call it at start-up, so a bad setting refuses to start."""
    refuse_live_in_prod()
    mode = settings.ai_scoring()
    if mode == "sim" and settings.ai_scoring_live():
        raise RuntimeError(SIM_AND_LIVE)
    return mode


def select():
    """SimScorer when AI_SCORING=sim (prod and pytest too: it never leaves the compose network); else the stand-in
    unless AI_SCORING_LIVE == "1". Live with no key raises (never falls back to the stand-in); live under pytest raises
    (tests build OpenRouterScorer directly against the fake endpoint)."""
    if check_mode() == "sim":
        from app.adapters.scoring.sim import SimScorer
        return SimScorer()
    if not settings.ai_scoring_live():
        from app.adapters.scoring.standin import StandInScorer
        return StandInScorer()
    key = settings.openrouter_api_key()
    if not key:
        raise RuntimeError(MISSING_KEY)
    if under_pytest():
        raise RuntimeError("live scoring selected under pytest: build OpenRouterScorer against the fake endpoint")
    from app.adapters.scoring.openrouter import OpenRouterScorer  # C-15-005
    return OpenRouterScorer(url=settings.openrouter_url(), api_key=key)
