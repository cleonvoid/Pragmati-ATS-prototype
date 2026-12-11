from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Delivery:
    """What an adapter returns from `send`. Every adapter sets `retryable` on every Delivery it returns: there is no
    default, so forgetting it is a TypeError (and tests/test_adapters_no_db.py reads the adapters' source for it).

    status:    "delivered"; "held" (the client's system is locked for now: not a failure, never counts a try);
               or "failed".
    retryable: only read when status == "failed". True for a timeout, an unreachable host, a 5xx and a 429: worth another
               try. False for anything else (every other 4xx): a permanent failure, which goes straight to `failed` with
               its code after the one attempt. A delivered or held Delivery passes False.
    detail:    a code (never a value): "timeout", "unreachable", "http_<status>" or the client system's own code.
    """

    status: Literal["delivered", "held", "failed"]
    latency_ms: int
    retryable: bool
    detail: str | None = None
    external_id: str | None = None


class HiringEventsPort(Protocol):
    """Tell the client's system about a hire or placement. Called by the worker from the outbox.

    The outbox row stores only an id. The core reads the record fresh at send time and passes it here in memory
    (for "hire.handoff": hire_id, candidate_id, full_name, national_id, branch_code, start_date). An adapter never
    gets a database connection, and never raises for an unhappy answer: it returns a Delivery."""

    def send(self, event_type: str, payload: dict, idempotency_key: str) -> Delivery: ...
