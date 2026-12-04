"""The ATS's one signature helper (SPEC-03): shared by the outbound `BenchErpEvents` and the inbound `erp_events`.
No database, no network. The Bench ERP simulator has its own copy of this scheme on purpose, so a bug in one side's
signing can't pass by agreeing with itself.

    X-Pragmati-Timestamp: unix seconds
    X-Pragmati-Signature: "sha256=" + hex(HMAC-SHA256(secret, f"{timestamp}.{idempotency_key}.{raw_body}"))
    Idempotency-Key:      signed too, so a request whose key was changed fails verification

The signature covers the raw bytes that were sent, so callers pass the body bytes, never a re-serialised dict.
"""

import hashlib
import hmac
import time

MAX_SKEW_SECONDS = 300
BAD_SIGNATURE = "bad_signature"
CLOCK_SKEW = "clock_skew"


def sign(secret: str, timestamp: str | int, key: str, body: bytes) -> str:
    message = f"{timestamp}.{key}.".encode() + body
    return "sha256=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify(secret: str, headers, body: bytes, now: float | None = None) -> str | None:
    """None if the request was signed with `secret` and its timestamp is within MAX_SKEW_SECONDS of now.
    Otherwise a code: "bad_signature" (a header is missing, or the signature doesn't match), or "clock_skew" (the
    signature is right but the timestamp is too far off). The signature is checked first, so a caller without the
    secret learns nothing about the clock. `headers` is any mapping with case-insensitive lookup (a request's headers)."""
    timestamp = headers.get("x-pragmati-timestamp")
    given = headers.get("x-pragmati-signature")
    key = headers.get("idempotency-key")
    if not timestamp or not given or not key or not timestamp.isdigit():
        return BAD_SIGNATURE
    if not hmac.compare_digest(given.encode(), sign(secret, timestamp, key, body).encode()):
        return BAD_SIGNATURE
    if abs((time.time() if now is None else now) - int(timestamp)) > MAX_SKEW_SECONDS:
        return CLOCK_SKEW
    return None
