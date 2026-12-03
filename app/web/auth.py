"""The dev JWT stub (CLAUDE.md: "RLS / guest JWT stubs"). Not real auth: anyone may pick any persona.

What it proves is the other half: once a persona is chosen, the database (RLS) decides what
that persona can see. The token only carries tenant_id / pod_id / role, and we accept it only
if it is signed with our secret, unexpired, HS256, and names a persona we actually issue.
"""

import time
from dataclasses import dataclass

import jwt

from app import settings
from app.config.tenants import PERSONAS, find_persona

COOKIE_NAME = "pragmati_session"
TOKEN_SECONDS = 8 * 3600
ALGORITHM = "HS256"


@dataclass(frozen=True)
class Persona:
    key: str
    tenant_id: str
    pod_id: str
    role: str

    @property
    def label(self) -> str:
        return PERSONAS[self.key]["label"]


def issue_token(persona_key: str) -> str:
    p = PERSONAS[persona_key]
    now = int(time.time())
    claims = {
        "tenant_id": p["tenant_id"],
        "pod_id": p["pod_id"],
        "role": p["role"],
        "persona": persona_key,
        "iat": now,
        "exp": now + TOKEN_SECONDS,
    }
    return jwt.encode(claims, settings.jwt_secret(), algorithm=ALGORITHM)


def read_token(token: str | None) -> Persona | None:
    """The persona in a valid token, or None. Never raises for a bad token."""
    if not token:
        return None
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret(),
            algorithms=[ALGORITHM],  # pinned: rejects "none" and algorithm swaps
            options={"require": ["exp", "iat", "tenant_id", "pod_id", "role"]},
        )
    except jwt.InvalidTokenError:
        return None
    key = find_persona(claims["tenant_id"], claims["pod_id"], claims["role"])
    if key is None:
        return None  # validly signed, but not a combination we issue
    return Persona(key, claims["tenant_id"], claims["pod_id"], claims["role"])
