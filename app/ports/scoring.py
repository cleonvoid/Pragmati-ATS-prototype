from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int | None  # None: the provider sent no usable usage
    completion_tokens: int | None
    cost_usd: Decimal | None  # the billed cost when the provider reports it; None = unknown (settlement fails closed)


@dataclass(frozen=True)
class RawScore:
    """The model's answer, not yet trusted: content is a JSON string the core validates (app/core/screening.py)."""
    content: str
    usage: Usage
    cacheable: bool = True  # False only for a SimScorer fault answer (SPEC-16 FR-16-04): the core never caches it


class ScoringError(Exception):
    """A call that gave no answer. `code` is from a fixed list (events.py); the message holds no values.
    cost_unknown: the request may have reached the provider (a timeout after sending, a connection lost mid-request), so
    the core counts the full reservation (SPEC-15 FR-15-17); False when nothing can have been billed."""

    def __init__(self, code: str, retryable: bool, cost_unknown: bool = False):
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.cost_unknown = cost_unknown


class ScoringPort(Protocol):
    """Scores masked CV text against criteria (SPEC-15 FR-15-06). Client-neutral: chosen by a flag, not per tenant.
    Never receives a DB connection. Prices are USD per token, so the core can bound the cost of the exact bytes sent
    (FR-15-14) before calling send()."""

    model_code: str
    prompt_version: str
    price_prompt: Decimal
    price_completion: Decimal
    max_tokens: int

    def build(self, masked_text: str, criteria: list[str]) -> bytes:
        """The exact request body that send() will send."""
        ...

    def send(self, body: bytes) -> RawScore:
        """Raises ScoringError."""
        ...

    def score(self, masked_text: str, criteria: list[str]) -> RawScore:
        """= send(build(masked_text, criteria))."""
        ...

    counts_as_live: bool  # a demo fault on a live run: counts towards the fallback like the provider's own failure

    def this_call(self) -> "ScoringPort":
        """The scorer for the next call (asked with no transaction open): itself, or a free stand-in for a demo fault."""
        ...
