"""JobBoardPort (row 13, SPEC-13 FR-13-01): publish/remove job postings and read public careers listings."""

from typing import Protocol

from app.ports.hiring_events import Delivery


class BoardUnavailable(Exception):
    """Raised by read-only careers lookups when the board simulator cannot be reached."""


class JobBoardPort(Protocol):
    """Outbound port for job board syndication. Implementations never receive a DB connection."""

    def publish(self, channel: str, payload: dict, idempotency_key: str) -> Delivery: ...

    def remove(self, channel: str, external_id: str, idempotency_key: str, *, requisition_ref: str | None = None) -> Delivery: ...

    def list_careers(self, tenant_id: str) -> list[dict]: ...
