"""Silico's HcmDirectoryPort and HiringEventsPort (SPEC-03 FR-03-05, FR-03-10).

Silico has no HR system to check a placement against (`NoHcmDirectory`), and a confirmed placement goes to the Bench
ERP as a signed webhook (`BenchErpEvents`), over HTTP to the Bench ERP simulator.

Outbound adapters never get a database connection (CLAUDE.md; tests/test_adapters_no_db.py). The webhook carries IDs
only: the core hands this adapter the hire's name too (the payload is the same for every tenant), and it is never put
in the body. Everything returned is a code, never a value.
"""

import json
import time

import httpx

from app import settings
from app.adapters import signing
from app.ports.hcm_directory import HireCheck
from app.ports.hiring_events import Delivery

TIMEOUT_SECONDS = 2.0
ERP_CODES = {signing.BAD_SIGNATURE, signing.CLOCK_SKEW}  # the Bench ERP's own error codes we pass on as the detail
ERP_REF_BOARD = "bench_erp"  # the candidate_sources.board whose external_ref is the engineer's ERP id


def http_client() -> httpx.Client:
    """One client per call: base URL and timeout, read at call time. Tests wrap this function to record requests."""
    return httpx.Client(base_url=settings.bench_erp_url(), timeout=TIMEOUT_SECONDS)


def response_error_code(response: httpx.Response) -> str | None:
    """The ERP's `error` code, if it is one we know; None otherwise (then the detail is http_<status>)."""
    try:
        code = response.json().get("error")
    except (ValueError, AttributeError):
        return None
    return code if code in ERP_CODES else None


class NoHcmDirectory:
    """HcmDirectoryPort for Silico: standalone, no HR system. Every placement is valid; no HTTP call is made."""

    def check_hire(self, national_id: str | None, branch_code: str | None, hire_ref: str) -> HireCheck:
        return HireCheck(True)

    def check_branch(self, branch_code: str | None) -> HireCheck:
        return HireCheck(True)


class BenchErpEvents:
    """HiringEventsPort for Silico: a confirmed placement, as a signed webhook to the Bench ERP.

    The signature covers f"{timestamp}.{idempotency_key}.{raw_body}" over the exact bytes sent (`content=`, never
    `json=`, which would serialise again), so a changed key or a changed byte fails at the ERP."""

    def send(self, event_type: str, payload: dict, idempotency_key: str) -> Delivery:
        started = time.perf_counter()

        def done(status: str, retryable: bool, detail: str | None = None) -> Delivery:
            return Delivery(status, round((time.perf_counter() - started) * 1000), retryable=retryable, detail=detail)

        body = {
            "type": "placement.confirmed",
            "hire_ref": str(payload["hire_id"]),
            "candidate_id": str(payload["candidate_id"]),
            "erp_id": (payload.get("external_refs") or {}).get(ERP_REF_BOARD),  # None if not from the ERP
            "pod_id": payload["pod_id"],
            "start_date": str(payload["start_date"]),  # a date's str() is its ISO form
        }
        raw = json.dumps(body, separators=(",", ":")).encode()
        timestamp = str(int(time.time()))
        headers = {
            "X-Pragmati-Timestamp": timestamp,
            "X-Pragmati-Signature": signing.sign(settings.bench_erp_webhook_secret(), timestamp, idempotency_key, raw),
            "Idempotency-Key": idempotency_key,
            "Content-Type": "application/json",
        }
        try:
            with http_client() as client:
                response = client.post("/api/placements", content=raw, headers=headers)
        except httpx.TimeoutException:
            return done("failed", retryable=True, detail="timeout")
        except httpx.HTTPError:
            return done("failed", retryable=True, detail="unreachable")

        code = response.status_code
        # 201 = recorded. 200 = the ERP had this key with this body already (an earlier try whose answer we never saw)
        # and replays the original result: delivered too.
        if code in (200, 201):
            return done("delivered", retryable=False)
        if code == 423:  # the ERP refuses writes for now: a hold, never a failure (CLAUDE.md Rules)
            return done("held", retryable=False, detail="system_locked")
        # Worth another try only if it may pass by itself: a 5xx, or a 429. Every other answer is permanent.
        retryable = code >= 500 or code == 429
        return done("failed", retryable=retryable, detail=response_error_code(response) or f"http_{code}")

