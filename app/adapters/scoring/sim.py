"""SimScorer (SPEC-16 FR-16-02): OpenRouterScorer's request and error handling, sent to the sims fake model endpoint.

Free (prices 0, so screening.is_live() is false: no reservation, no ledger), model "sim-v1", timeout 3 s (connect 1 s).
The URL is the constant SIM_URL, read from no env var; the only other URLs accepted are http on host sims or 127.0.0.1
(the test sims), so a sim run can never reach a paid service. An answer carrying X-Sim-Fault (the sims fault plan) is
returned as not cacheable (FR-16-04). No DB connection here (tests/test_adapters_no_db.py).
"""

from decimal import Decimal
from urllib.parse import urlsplit

import httpx

from app.adapters.scoring.openrouter import OpenRouterScorer

SIM_URL = "http://sims:8001/sim/openrouter/api/v1"
SIM_HOSTS = ("sims", "127.0.0.1")


class SimScorer(OpenRouterScorer):
    def __init__(self, url: str = SIM_URL):
        parts = urlsplit(url)
        if parts.scheme != "http" or parts.hostname not in SIM_HOSTS:
            raise ValueError("SimScorer calls only the sims service")
        super().__init__(url=url, api_key="sim-not-a-key")
        self.base_url = url
        self._timeout = httpx.Timeout(3.0, connect=1.0)
        self.model_code = "sim-v1"
        self.price_prompt = Decimal(0)
        self.price_completion = Decimal(0)

    def __repr__(self) -> str:
        return "SimScorer()"

    def cacheable(self, response: httpx.Response) -> bool:
        return "X-Sim-Fault" not in response.headers
