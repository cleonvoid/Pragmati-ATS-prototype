"""Guest link tokens (row 09, SPEC-09 FR-09-03). Web layer: the core never reads a secret or sees a token, only its SHA-256.

A token is a JWT signed with GUEST_JWT_SECRET (separate from DEV_JWT_SECRET, so a persona token is never a guest token),
HS256 pinned, with exactly the claims typ, tid, lid, n, iat, exp. `n` is a 128-bit random nonce, so the token can't be
rebuilt from the claims even with the secret. `exp` must be present but isn't enforced here: the link row's expires_at,
compared with the database clock, is the only expiry check (so an expired link always answers 410 with its event).
"""

import base64
import hashlib
import hmac
import secrets
import time
import uuid

import jwt

from app import settings

ALGORITHM = "HS256"
CLAIMS = ("typ", "tid", "lid", "n", "iat", "exp")


def sha256(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()


def ref(link_id: str, value: str) -> str:
    """value (an item or shortlist id) as this link names it on guest pages and URLs (Hoang, C-09-005 approval): an HMAC
    of the link id and the value, so two links to the same candidate share no identifier and no internal id is shown.
    Same key as the tokens, so the input is domain-separated: "guest-ref:" and ':' separators, which a JWT's signing input
    (base64url header "." payload) can never contain (tests: test_refs_and_tokens_never_stand_in_for_each_other)."""
    mac = hmac.new(settings.guest_jwt_secret().encode(), f"guest-ref:{link_id}:{value}".encode(), hashlib.sha256)
    return base64.urlsafe_b64encode(mac.digest()[:16]).rstrip(b"=").decode()


def mint(tenant_id: str, link_id: str, hours: int) -> tuple[str, bytes]:
    """(token, its SHA-256). The token is shown once; only the hash is stored."""
    now = int(time.time())
    claims = {"typ": "guest", "tid": tenant_id, "lid": str(link_id), "n": secrets.token_urlsafe(16), "iat": now,
              "exp": now + hours * 3600}
    token = jwt.encode(claims, settings.guest_jwt_secret(), algorithm=ALGORITHM)
    return token, sha256(token)


def verify(token: str | None) -> tuple[str, str] | None:
    """(tenant id, link id) of a token this app signed, or None. Never raises for a bad token, and touches no database."""
    if not token:
        return None
    try:
        claims = jwt.decode(token, settings.guest_jwt_secret(), algorithms=[ALGORITHM],  # pinned: no "none", no swap
                            options={"require": list(CLAIMS), "verify_exp": False})
    except (jwt.InvalidTokenError, UnicodeError):
        return None
    if set(claims) != set(CLAIMS) or claims["typ"] != "guest" or not isinstance(claims["tid"], str) or not claims["tid"]:
        return None
    try:
        link_id = str(uuid.UUID(claims["lid"]))  # the policies cast app.guest_link_id to uuid: only a real one gets that far
    except (ValueError, TypeError, AttributeError):
        return None
    return claims["tid"], link_id
