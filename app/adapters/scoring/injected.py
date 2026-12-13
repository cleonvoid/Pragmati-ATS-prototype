"""Demo faults on a live run (SPEC-22 FR-22-15). With DEMO_INSPECTOR=1, a call made while the sims fault plan still has
calls left goes to the sims fake model instead of the provider: the sims take the fault and answer it exactly as in sim
mode (timeout, 500, malformed, low_confidence, slow). Prices 0, so the core reserves nothing; never cached. It keeps the
live model id, so the row and the fallback streak read as a live call (counts_as_live). No DB connection here."""

import json

import httpx

from app.adapters.scoring.sim import SimScorer


def planned(sim_url: str) -> bool:
    """Does the sims fault plan have calls left? Unreachable or unreadable: no (the call goes to the provider as usual)."""
    try:
        r = httpx.get(sim_url.removesuffix("/api/v1") + "/faults", timeout=1.0)
        return r.json()["remaining"] > 0
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return False


class InjectedFault(SimScorer):
    counts_as_live = True

    def __init__(self, sim_url: str, model_code: str):
        super().__init__(sim_url)
        self.model_code = model_code  # stored on the row: the run stays a live run

    def __repr__(self) -> str:
        return f"InjectedFault(model={self.model_code!r})"

    def build(self, masked_text: str, criteria: list[str]) -> bytes:
        body = json.loads(super().build(masked_text, criteria))
        body["model"] = "sim-v1"  # the sims get a sim request, never the provider's model id
        return json.dumps(body, ensure_ascii=False).encode("utf-8")

    def cacheable(self, response: httpx.Response) -> bool:
        return False  # even if another worker took the last fault and the sims answered ok
