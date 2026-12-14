"""Contact normalization for dedupe (CLAUDE.md Rules: Dedupe).

Two records are the same person if the normalized email OR the normalized phone
matches. Candidates keep the contact as entered plus these normalized copies
(email_norm, phone_norm). Names are never used to match.
"""

import re


# FIX-17: one @, something before it, a dot in the domain, no spaces. "N/A", "-" or "none" are no email, so two strangers
# with a placeholder in the email column are never merged.
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def normalize_email(raw: str | None) -> str | None:
    """Trim and lower-case. Empty, or not shaped like an email → None."""
    if raw is None:
        return None
    email = raw.strip().lower()
    return email if _EMAIL.fullmatch(email) else None


def normalize_phone(raw: str | None) -> str | None:
    """A phone → E.164, or None when it is empty or can't be read. Never guesses. Spaces, dots, dashes and brackets are
    ignored.

    - Vietnamese mobile: 0 + 9 digits, or 84 / +84 + 9 digits → +84xxxxxxxxx (ASSUMPTION, as before).
    - Vietnamese landline (FIX-03, Dec 5): 0 + 2 + 9 digits (an area code starting 2, e.g. 024 3826 1234), or
      84 / +84 + 2 + 9 digits → +842xxxxxxxxx.
    - Any other country (FIX-03): a leading + and a country code, 8–15 digits, the first not 0 → + and the digits
      (+1 415 555 0100 → +14155550100). +84 is Vietnamese only: a +84 number of another length is not read.
    Anything else (e.g. 09012333210: 11 digits but not a landline) → None. Callers use phone_unrecognised to tell
    "no phone" from "a phone we can't read".
    """
    if raw is None:
        return None
    text = raw.strip()
    digits = re.sub(r"\D", "", text)
    local = not text.startswith("+")  # a local Vietnamese number is written without +
    if local and len(digits) == 10 and digits.startswith("0"):
        return "+84" + digits[1:]
    if local and len(digits) == 11 and digits.startswith("02"):
        return "+84" + digits[1:]
    if len(digits) == 11 and digits.startswith("84"):
        return "+" + digits
    if len(digits) == 12 and digits.startswith("842"):
        return "+" + digits
    if not local and not digits.startswith("84") and 8 <= len(digits) <= 15 and not digits.startswith("0"):
        return "+" + digits
    return None


def phone_unrecognised(raw: str | None) -> bool:
    """True for a phone that was given but can't be read (FIX-03): the fix form refuses it rather than store it unread."""
    return bool(raw and raw.strip()) and normalize_phone(raw) is None

