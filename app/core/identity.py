"""Contact normalization and hashing for dedupe (CLAUDE.md Rules: Dedupe).

Two records are the same person if the normalized email OR the normalized phone
matches. We store only SHA-256 hashes of both, never the raw values, and never
use names to match.
"""

import hashlib
import re


def normalize_email(raw: str | None) -> str | None:
    """Trim and lower-case. Empty → None."""
    if raw is None:
        return None
    email = raw.strip().lower()
    return email or None


def normalize_phone_vn(raw: str | None) -> str | None:
    """Vietnamese phone → E.164 (+84xxxxxxxxx). Empty or unrecognised → None.

    Accepts 0xxxxxxxxx and 84xxxxxxxxx / +84xxxxxxxxx, with any spaces, dots or dashes.
    ASSUMPTION: anything else is treated as "no phone" rather than guessed at.
    """
    if raw is None:
        return None
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 10 and digits.startswith("0"):
        return "+84" + digits[1:]
    if len(digits) == 11 and digits.startswith("84"):
        return "+" + digits
    return None


def contact_hash(normalized: str | None) -> str | None:
    """SHA-256 hex of an already-normalized email or phone. None → None."""
    if normalized is None:
        return None
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
