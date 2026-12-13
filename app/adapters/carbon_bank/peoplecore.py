"""Carbon Bank's HcmDirectoryPort and HiringEventsPort, talking to the PeopleCore simulator over HTTP.

Outbound adapters never get a database connection (CLAUDE.md; tests/test_adapters_no_db.py). They are handed what the
core read, in memory. The national ID and name legitimately travel in the one hand-off request; they never go into an
error message, a detail or a log line here: everything returned is a code.
"""

import re
import time

import httpx

from app import settings
from app.ports.hcm_directory import DirectoryUnavailable, HireCheck
from app.ports.hiring_events import Delivery

TIMEOUT_SECONDS = 2.0
CCCD = re.compile(r"[0-9]{12}")  # a Vietnamese CCCD is exactly 12 digits (ASSUMPTION in CLAUDE.md)


def http_client() -> httpx.Client:
    """One client per call: base URL, bearer key, 2 s timeout. Tests wrap this function to record requests."""
    return httpx.Client(
        base_url=settings.peoplecore_url(),
        headers={"Authorization": f"Bearer {settings.peoplecore_api_key()}"},
        timeout=TIMEOUT_SECONDS,
    )


def response_error_code(response: httpx.Response) -> str | None:
    """The `error` code of a PeopleCore answer, if it is a plain lowercase code; None otherwise."""
    try:
        code = response.json().get("error")
    except (ValueError, AttributeError):
        return None
    return code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,40}", code) else None


class PeopleCoreDirectory:
    """HcmDirectoryPort for Carbon Bank: PeopleCore needs a national ID and a branch code."""

    def check_hire(self, national_id: str | None, branch_code: str | None, hire_ref: str) -> HireCheck:
        national_id = (national_id or "").strip()
        branch_code = (branch_code or "").strip()
        # Local checks first, so nothing is sent to PeopleCore for a form that can't be valid.
        if not national_id:
            return HireCheck(False, "national_id_missing")
        if not branch_code:
            return HireCheck(False, "branch_code_missing")
        if not CCCD.fullmatch(national_id):
            return HireCheck(False, "national_id_malformed")

        body = {"national_id": national_id, "branch_code": branch_code, "hire_ref": hire_ref}
        try:
            with http_client() as client:
                response = client.post("/api/directory/check", json=body)
        except httpx.HTTPError:
            raise DirectoryUnavailable("PeopleCore did not answer") from None  # `from None`: the cause may quote the URL
        if response.status_code != 200:
            raise DirectoryUnavailable(f"PeopleCore answered {response.status_code}")
        answer = response.json()
        if not answer["branch_known"]:
            return HireCheck(False, "branch_code_unknown")
        if answer["national_id_taken"]:
            return HireCheck(False, "national_id_duplicate_hcm")
        return HireCheck(True)

    def check_branch(self, branch_code: str | None) -> HireCheck:
        """A requisition's branch (row 10): the same directory read, with no national ID to check."""
        branch_code = (branch_code or "").strip()
        if not branch_code:
            return HireCheck(False, "branch_code_missing")
        try:
            with http_client() as client:
                response = client.post("/api/directory/check", json={"branch_code": branch_code})
        except httpx.HTTPError:
            raise DirectoryUnavailable("PeopleCore did not answer") from None
        if response.status_code != 200:
            raise DirectoryUnavailable(f"PeopleCore answered {response.status_code}")
        return HireCheck(True) if response.json()["branch_known"] else HireCheck(False, "branch_code_unknown")


class PeopleCoreHandoff:
    """HiringEventsPort for Carbon Bank: send an accepted hire to PeopleCore. Held while payroll is locked."""

    def send(self, event_type: str, payload: dict, idempotency_key: str) -> Delivery:
        started = time.perf_counter()

        def done(status: str, retryable: bool, detail: str | None = None) -> Delivery:
            return Delivery(status, round((time.perf_counter() - started) * 1000), retryable=retryable, detail=detail)

        body = {
            "hire_ref": str(payload["hire_id"]),
            "national_id": payload["national_id"],
            "full_name": payload["full_name"],
            "branch_code": payload["branch_code"],
            "start_date": str(payload["start_date"]),
        }
        try:
            with http_client() as client:
                response = client.post("/api/hires", json=body, headers={"Idempotency-Key": idempotency_key})
        except httpx.TimeoutException:
            return done("failed", retryable=True, detail="timeout")
        except httpx.HTTPError:
            return done("failed", retryable=True, detail="unreachable")

        code = response.status_code
        # 201 = created. 200 = PeopleCore had this hire already (same Idempotency-Key or same hire_ref, same body: an
        # earlier try whose answer we never saw, e.g. the worker died before saving `sent`) and replays the original
        # result: that is delivered too.
        if code in (200, 201):
            return done("delivered", retryable=False)
        if code == 423:  # the payroll lock: a hold, not a failure
            return done("held", retryable=False, detail="system_locked")
        # A failed answer. Worth another try only if it may pass by itself: a 5xx, or a 429 (slow down).
        # Every other answer (the other 4xx, and anything unexpected such as a 3xx) is permanent.
        # The detail is a code: PeopleCore's own when it is code-shaped (e.g. `hire_ref_conflict`), never a value.
        retryable = code >= 500 or code == 429
        return done("failed", retryable=retryable, detail=response_error_code(response) or f"http_{code}")
