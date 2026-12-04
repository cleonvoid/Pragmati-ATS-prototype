from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Delivery:
    status: Literal["delivered", "held", "failed"]  # held = the client is locked; not a failure
    latency_ms: int
    detail: str | None = None


class HiringEventsPort(Protocol):
    """Tell the client's system about a hire or placement. Called by the worker from the outbox.

    The outbox row stores only an id. The core reads the record fresh at send time and passes it here in memory
    (for "hire.handoff": hire_id, candidate_id, full_name, national_id, branch_code, start_date). An adapter never
    gets a database connection, and never raises for an unhappy answer: it returns a Delivery."""

    def send(self, event_type: str, payload: dict, idempotency_key: str) -> Delivery: ...
