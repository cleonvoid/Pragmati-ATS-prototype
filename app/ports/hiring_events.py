from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Delivery:
    status: Literal["delivered", "held", "failed"]  # held = the client is locked; not a failure
    latency_ms: int
    detail: str | None = None


class HiringEventsPort(Protocol):
    """Tell the client's system about a hire or placement. Called by the worker from the outbox."""

    def send(self, event_type: str, payload: dict, idempotency_key: str) -> Delivery: ...
