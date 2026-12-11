"""HTTP outbound adapter for the job board simulators (row 13, SPEC-13 FR-13-01).

Never receives a database connection (tests/test_adapters_no_db.py). Always sets `retryable` explicitly on every
Delivery: timeout, unreachable, 5xx and 429 are retryable; all other 4xx are permanent failures.
"""

import time

import httpx

from app import settings
from app.ports.hiring_events import Delivery
from app.ports.job_boards import BoardUnavailable

TIMEOUT_SECONDS = 3.0


def _retryable_status(status_code: int) -> bool:
    return status_code == 429 or status_code >= 500


def _ms(started: float) -> int:
    return max(int((time.perf_counter() - started) * 1000), 0)


class SimJobBoards:
    """Talks to app/sims/boards.py over HTTP at settings.sims_url()."""

    def _base(self) -> str:
        return settings.sims_url().rstrip("/")

    def publish(self, channel: str, payload: dict, idempotency_key: str) -> Delivery:
        started = time.perf_counter()
        try:
            resp = httpx.post(
                f"{self._base()}/sim/boards/{channel}/jobs",
                json=payload,
                headers={"Idempotency-Key": idempotency_key},
                timeout=TIMEOUT_SECONDS,
            )
        except httpx.TimeoutException:
            return Delivery("failed", _ms(started), retryable=True, detail="timeout")
        except httpx.HTTPError:
            return Delivery("failed", _ms(started), retryable=True, detail="unreachable")

        latency = _ms(started)
        if resp.status_code in (200, 201):
            data = resp.json()
            return Delivery("delivered", latency, retryable=False, external_id=str(data.get("external_id") or ""))
        return Delivery(
            "failed",
            latency,
            retryable=_retryable_status(resp.status_code),
            detail=f"http_{resp.status_code}",
        )

    def remove(self, channel: str, external_id: str, idempotency_key: str, *, requisition_ref: str | None = None) -> Delivery:
        started = time.perf_counter()
        target = external_id or requisition_ref or "unknown"
        params = {"requisition_ref": requisition_ref} if requisition_ref else {}
        try:
            resp = httpx.delete(
                f"{self._base()}/sim/boards/{channel}/jobs/{target}",
                params=params,
                headers={"Idempotency-Key": idempotency_key},
                timeout=TIMEOUT_SECONDS,
            )
        except httpx.TimeoutException:
            return Delivery("failed", _ms(started), retryable=True, detail="timeout")
        except httpx.HTTPError:
            return Delivery("failed", _ms(started), retryable=True, detail="unreachable")

        latency = _ms(started)
        if resp.status_code in (200, 204):
            return Delivery("delivered", latency, retryable=False)
        return Delivery(
            "failed",
            latency,
            retryable=_retryable_status(resp.status_code),
            detail=f"http_{resp.status_code}",
        )

    def list_careers(self, tenant_id: str) -> list[dict]:
        try:
            resp = httpx.get(f"{self._base()}/sim/boards/careers/{tenant_id}", timeout=TIMEOUT_SECONDS)
        except httpx.HTTPError as exc:
            raise BoardUnavailable("board simulator unreachable") from exc
        if resp.status_code != 200:
            raise BoardUnavailable(f"board simulator returned {resp.status_code}")
        return list(resp.json().get("jobs") or [])
