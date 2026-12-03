"""Contact normalization for dedupe (CLAUDE.md Rules: Dedupe).

Two records are the same person if the normalized email OR the normalized phone
matches. Candidates keep the contact as entered plus these normalized copies
(email_norm, phone_norm). Names are never used to match.
"""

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

