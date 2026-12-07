"""Masking CVs for guests and model calls (SPEC-08).

C-08-003: the rules. Private: _strip_boilerplate, _mask_text and KnownValues; only mask() (C-08-004) and tests use them.
The rules are this module's own: nothing but find_leftovers is taken from leftover_check, and no list is shared with it,
so a blind spot here isn't a blind spot there. The tenant's profile ({"salary": bool, "employers": bool}, from
app/config/tenants.py) is passed in; no tenant is named here.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from app.core.leftover_check import find_leftovers  # noqa: F401  (used by mask(), C-08-004)

MASK_RULES_VERSION = "m1"


@dataclass(frozen=True)
class KnownValues:
    """The candidate's own values, as the database holds them. Tuples of strings."""

    names: tuple
    emails: tuple
    phones: tuple
    national_ids: tuple


# Page header and footer lines: "--- Trang 1 / Page 1 ---", "Page 2 of 3", "Trang 2/5" (removed before any rule runs).
_PAGE_MARKER = re.compile(
    r"^[ \t]*-*[ \t]*(?:trang[ \t]+\d+[ \t]*/[ \t]*page[ \t]+\d+|page[ \t]+\d+(?:[ \t]+of[ \t]+\d+)?"
    r"|trang[ \t]+\d+(?:[ \t]*/[ \t]*\d+)?)[ \t]*-*[ \t]*(?:\n|$)",
    re.IGNORECASE | re.MULTILINE,
)

# Labelled lines (FR-08-05, FR-08-06): kind -> the labels whose value, up to the end of the line, is replaced.
_LABELS = {
    "ADDRESS": ("địa chỉ", "nơi ở", "quê quán", "address", "hometown"),
    "BIRTH_DATE": ("ngày sinh", "năm sinh", "date of birth", "dob", "born"),
    "AGE": ("tuổi", "age"),
    "GENDER": ("giới tính", "gender", "sex"),
    "ETHNICITY": ("dân tộc", "ethnicity"),
    "RELIGION": ("tôn giáo", "religion"),
    "MARITAL_STATUS": ("tình trạng hôn nhân", "hôn nhân", "marital status"),
    "REFEREE": ("người tham chiếu", "tham chiếu", "referee", "reference"),
}
_SALARY_LABELS = ("lương mong muốn", "lương hiện tại", "mức lương", "lương", "expected salary", "current salary", "salary")


def _label_rule(labels) -> re.Pattern:
    """A label at the start of a line (after a bullet or a table pipe), an optional "/ English gloss", a separator,
    then the value: "Địa chỉ / Address: 12 …", "| Giới tính | Nữ |", "DOB  01/02/1998"."""
    names = "|".join(re.escape(label) for label in sorted(labels, key=len, reverse=True))
    return re.compile(
        r"^([ \t]*(?:[-•*|][ \t]*)?(?:" + names + r")(?:[ \t]*/[ \t]*[^:：|\t\n]{1,40}?)?(?: ?[:：\-–|]|\t| {2,})[ \t]*)"
        r"(.*\S.*)$",
        re.IGNORECASE | re.MULTILINE,
    )


_LABEL_RULES = [(kind, _label_rule(labels)) for kind, labels in _LABELS.items()]
_SALARY_RULE = _label_rule(_SALARY_LABELS)
_AGE_IN_TEXT = re.compile(r"(?<!\w)\d{1,2}\s*(?:tuổi|years old)(?!\w)", re.IGNORECASE)

# Pattern rules (FR-08-04). Digit rules need a word boundary on both sides, so "SĐT0977000116" is left (CV-PII-16).
_PATTERNS = (
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("URL", re.compile(r"https?://\S+|www\.\S+|(?<![\w.])(?:github|gitlab|linkedin|facebook|fb)\.com/\S+", re.I)),
    ("PHONE", re.compile(r"(?<![\w+])(?:\+84|84|0)(?:[ .-]?\d){9,10}(?!\w)")),
    ("PHONE", re.compile(r"(?<![\w+])\+\d(?:[ .-]?\d){7,14}(?!\w)")),
    ("NATIONAL_ID", re.compile(r"(?<!\w)(?:\d{12}|\d{9})(?!\w)")),
)

_HONORIFICS = ("Anh", "Chị", "Ông", "Bà", "Em", "Mr", "Mrs", "Ms", "Miss")
_TONES = {chr(0x300), chr(0x301), chr(0x303), chr(0x309), chr(0x323)}  # the five tone marks; only these move (A1)

# A work-experience entry: "<employer> (<years>)", the employer possibly "VN name / EN name" (FR-08-06).
_EMPLOYER_LINE = re.compile(r"^([ \t]*(?:[-•*][ \t]*)?)(\S.*?)([ \t]*\((?:19|20)\d\d[ \t]*[–-][^)\n]*\)[ \t]*)$", re.M)


def _strip_boilerplate(text: str) -> str:
    """Remove whole lines that are only a page marker."""
    return _PAGE_MARKER.sub("", text)


def _plain(word: str) -> str:
    """Without diacritics, lower case ('Đức' -> 'duc')."""
    word = word.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", word) if unicodedata.category(c) != "Mn").casefold()


def _tone_free(word: str) -> str:
    """Lower case, with the tone mark moved to the end, so 'Hoà' and 'Hòa' compare equal (A1)."""
    parts = unicodedata.normalize("NFD", word)
    return ("".join(c for c in parts if c not in _TONES) + "".join(c for c in parts if c in _TONES)[:1]).casefold()


def _is_name(word: str, part: str) -> bool:
    """A1: a word with diacritics matches the part as written; a word without them matches the plain part."""
    if _plain(word) != word.casefold():
        return _tone_free(word) == _tone_free(part)
    return word.casefold() == _plain(part)


def _capitalised(word: str) -> bool:
    """Title-case or ALL CAPS (A2)."""
    return word[:1].isupper() and (word[1:].islower() or word.isupper())


def _replace(text: str, pattern: re.Pattern, kind: str, counts: Counter, group: int = 0) -> str:
    """Replace each match (or one group of it) with [KIND] and count it."""

    def sub(m: re.Match) -> str:
        counts[kind] += 1
        if group == 0:
            return f"[{kind}]"
        return m.string[m.start() : m.start(group)] + f"[{kind}]" + m.string[m.end(group) : m.end()]

    return pattern.sub(sub, text)


def _phone_forms(phone: str) -> list[str]:
    """A known phone in the forms the boards write it: 0977000105, 84977000105, +84977000105, 0977 000 105, …"""
    digits = re.sub(r"\D", "", phone)
    rest = digits[2:] if digits.startswith("84") else digits[1:] if digits.startswith("0") else ""
    if len(rest) != 9:
        return [phone]
    spaced = f"{rest[:3]} {rest[3:6]} {rest[6:]}"
    return [phone, "0" + rest, "84" + rest, "+84" + rest, "0" + spaced, "+84 " + spaced, "84-" + spaced.replace(" ", "-")]


def _known(text: str, known: KnownValues, counts: Counter) -> str:
    """The candidate's own emails, phones and national IDs, as whole words, longest first."""
    values = [(v, "EMAIL") for v in known.emails if v] + [(v, "NATIONAL_ID") for v in known.national_ids if v]
    values += [(form, "PHONE") for phone in known.phones if phone for form in _phone_forms(phone)]
    for value, kind in sorted(set(values), key=lambda vk: (-len(vk[0]), vk)):
        text = _replace(text, re.compile(r"(?<!\w)" + re.escape(value) + r"(?!\w)", re.I), kind, counts)
    return text


def _names(text: str, full_name: str, emails: tuple, counts: Counter) -> str:
    """FR-08-03: the full name in three orders (any case), a lone given or middle name (Title-case or ALL CAPS),
    handles made of the name parts or the email local part; an honorific just before a masked name goes with it."""
    parts = unicodedata.normalize("NFC", full_name).split()
    if not parts:
        return text
    orders = [parts]
    if len(parts) > 1:
        orders += [[parts[-1], *parts[:-1]], [*parts[1:], parts[0]]]
    handles = {_plain(sep.join(order)) for order in orders for sep in ("", ".", "_", "-")} if len(parts) > 1 else set()
    handles |= {_plain(e.split("@")[0]) for e in emails if e and len(e.split("@")[0]) >= 4}
    if handles:
        handle_rule = re.compile(
            r"(?<![\w.@-])(?:" + "|".join(re.escape(h) for h in sorted(handles, key=lambda h: (-len(h), h))) + r")"
            r"(?![\w@-])(?!\.\w)",
            re.IGNORECASE,
        )
        text = _replace(text, handle_rule, "NAME", counts)
    words = [(m.start(), m.end(), m.group()) for m in re.finditer(r"\w+", text)]
    spans, taken, n = [], set(), len(parts)
    for i in range(len(words) - n + 1):  # full sequences first (longest form)
        run = words[i : i + n]
        if any(text[a[1] : b[0]].strip() for a, b in zip(run, run[1:])):
            continue  # only whitespace may sit between the parts
        if any(all(_is_name(w[2], p) for w, p in zip(run, order)) for order in orders):
            spans.append([run[0][0], run[-1][1]])
            taken |= set(range(i, i + n))
    lone = parts[1:] if n > 1 else parts  # a lone family name is never masked (Q3)
    for i, (start, end, word) in enumerate(words):
        if i not in taken and _capitalised(word) and any(_is_name(word, p) for p in lone):
            spans.append([start, end])
    for span in spans:  # fold "Anh", "Mr." … into the [NAME] right after it
        m = re.search(r"(?<!\w)(" + "|".join(_HONORIFICS) + r")\.?\s+$", text[: span[0]])
        if m:
            span[0] = m.start(1)
    out, pos = [], 0
    for start, end in sorted(spans):
        if start >= pos:
            out += [text[pos:start], "[NAME]"]
            pos = end
            counts["NAME"] += 1
    return "".join(out) + text[pos:]


def _employers(text: str, counts: Counter) -> str:
    """When the profile masks employers (D1): on a work-experience entry line the employer becomes [EMPLOYER] (each half of "VN / EN")."""

    def sub(m: re.Match) -> str:
        halves = m.group(2).split(" / ")
        counts["EMPLOYER"] += len(halves)
        return m.group(1) + " / ".join("[EMPLOYER]" for _ in halves) + m.group(3)

    return _EMPLOYER_LINE.sub(sub, text)


def _mask_text(text: str, known: KnownValues, profile: dict) -> tuple[str, dict]:
    """The masked text and the count per placeholder kind. Same input, same output, byte for byte (FR-08-07)."""
    text = unicodedata.normalize("NFC", text)
    counts: Counter = Counter()
    for kind, rule in _LABEL_RULES:
        text = _replace(text, rule, kind, counts, group=2)
    if profile["salary"]:
        text = _replace(text, _SALARY_RULE, "SALARY", counts, group=2)
    text = _replace(text, _AGE_IN_TEXT, "AGE", counts)
    text = _known(text, known, counts)
    for kind, pattern in _PATTERNS:
        text = _replace(text, pattern, kind, counts)
    for name in sorted(known.names):
        text = _names(text, name, known.emails, counts)
    if profile["employers"]:
        text = _employers(text, counts)
    return text, dict(sorted(counts.items()))
