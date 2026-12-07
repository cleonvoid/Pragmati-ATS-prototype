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
    "BIRTH_DATE": ("ngày sinh", "năm sinh", "sinh ngày", "date of birth", "birthday", "dob", "born"),
    "AGE": ("tuổi", "age"),
    "GENDER": ("giới tính", "gender", "sex"),
    "ETHNICITY": ("dân tộc", "ethnicity"),
    "RELIGION": ("tôn giáo", "religion"),
    "MARITAL_STATUS": ("tình trạng hôn nhân", "hôn nhân", "marital status"),
    "REFEREE": ("người tham chiếu", "tham chiếu", "referee", "reference"),
}
_SALARY_LABELS = ("lương mong muốn", "lương hiện tại", "mức lương", "lương", "expected salary", "current salary", "salary")


def _label_rule(labels: dict) -> re.Pattern:
    """A label at the start of a line (after a bullet or a table pipe), an optional "/ English gloss", then a separator
    and the value ("Địa chỉ / Address: 12 …", "| Giới tính | Nữ |", "DOB  01/02/1998", "Nơi ở - Quận 5"), or nothing:
    a label that ends its line has its value on the next non-empty line. A dash separates only after a space
    ("Address-space" is not a label)."""
    names = "|".join(re.escape(label) for label in sorted(labels, key=len, reverse=True))
    return re.compile(
        r"([ \t]*(?:[-•*|][ \t]*)?(" + names + r")(?:[ \t]*/[ \t]*[^:：|\t\n]{1,40}?)?)"
        r"(?:((?: ?[:：|]| [-–]|\t| {2,})[ \t]*)(.*)|[ \t]*)$",
        re.IGNORECASE,
    )


_LABEL_KIND = {label: kind for kind, labels in _LABELS.items() for label in labels}
_SALARY_KIND = {label: "SALARY" for label in _SALARY_LABELS}
_KIND_OF_LABEL = {**_LABEL_KIND, **_SALARY_KIND}
_LABEL_RULE = _label_rule(_LABEL_KIND)
_LABEL_RULE_WITH_SALARY = _label_rule(_KIND_OF_LABEL)
_DATE = r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|(?:19|20)\d\d"
_BIRTH_DATE = re.compile(  # a birth label followed directly by a date, anywhere: "Ngày sinh 01/02/1998", "born in 1995"
    r"(?<![^\W\d_])(?:" + "|".join(_LABELS["BIRTH_DATE"]) + r")[ \t]+(?:(?:on|in|vào|năm|ngày)[ \t]+)?(" + _DATE + r")(?!\d)",
    re.IGNORECASE,
)
_AGE_IN_TEXT = re.compile(r"(?<!\w)\d{1,2}\s*(?:tuổi|years old)(?!\w)", re.IGNORECASE)

# Pattern rules (FR-08-04). Digit rules need a word boundary on both sides, so "SĐT0977000116" is left (CV-PII-16).
_CONTACTS = (  # first, so a phone inside an email or a URL goes with it
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("URL", re.compile(r"https?://\S+|www\.\S+|(?<![\w.])(?:github|gitlab|linkedin|facebook|fb)\.com/\S+", re.I)),
)
_NUMBERS = (  # after the VN phones
    ("PHONE", re.compile(r"(?<![\w+])\+[1-9](?:[ .-]?\d){7,14}(?!\w)")),
    ("NATIONAL_ID", re.compile(r"(?<!\w)(?:\d{12}|\d{9})(?!\w)")),
)

# A VN phone, the first group possibly in brackets: "0977 000 105", "(0977) 000 105", "(024) 3826 1234", "+84-977…".
# Its digits are checked in _vn_phone, so a run of the wrong length is left alone.
_VN_PHONE = re.compile(r"(?<![\w+(])(?:\([ \t]?(?:\+84|84|0)\d{0,3}[ \t]?\)|(?:\+84|84|0))(?:[ .-]?\d){1,11}(?!\w)")
_CURRENCY_AFTER = re.compile(r"[ \t]*(?:vnd|vnđ|đ|usd|triệu|tỷ)(?![^\W\d_])", re.IGNORECASE)
_SPACES = {"Zs"}  # Unicode space separators: the non-breaking space, thin spaces …
_INVISIBLE = {"Cf"}  # format characters: zero-width spaces and joiners, the BOM, soft hyphens …

_HONORIFICS = ("Anh", "Chị", "Ông", "Bà", "Em", "Mr", "Mrs", "Ms", "Miss")
_TONES = {chr(0x300), chr(0x301), chr(0x303), chr(0x309), chr(0x323)}  # the five tone marks; only these move (A1)

# A work-experience entry: "<employer> (<years>)", the employer possibly "VN name / EN name" (FR-08-06). Never a bullet.
_EMPLOYER_LINE = re.compile(r"([ \t]*)([^\s\-•*].*?)([ \t]*\((?:19|20)\d\d[ \t]*[–-][^)\n]*\)[ \t]*)")
# Employers are masked only between a work-experience heading and the next known heading. Headings are compared after
# _heading (no numbering, bullet or trailing colon, no diacritics, lower case); a "VN / EN" heading matches on either half.
# Known limit (SPEC-08): employers under a heading not listed here stay visible (a client preference, SI-F5, not PII).
_EXPERIENCE_HEADINGS = (
    "kinh nghiem", "kinh nghiem lam viec", "qua trinh cong tac", "qua trinh lam viec", "lich su cong tac",
    "experience", "work experience", "professional experience", "employment history", "work history", "career history",
)
_OTHER_HEADINGS = (
    "hoc van", "education", "du an", "project", "projects", "hoat dong", "activities", "thanh tich", "achievement",
    "achievements", "ky nang", "skills", "chung chi", "certificates", "certifications", "so thich", "interests", "muc tieu",
    "objective", "tom tat", "summary", "thong tin ca nhan", "personal information", "giai thuong", "award", "awards",
    "ngon ngu", "languages", "nguoi tham chieu", "references",
)
_HEADING_LEAD = re.compile(r"[ \t#]*(?:[-•*][ \t]*)?(?:(?:[IVXLC]+|\d+)[.)][ \t]*)?", re.IGNORECASE)


def _normalise(text: str) -> str:
    """mask() runs this first, before the masker and the check: NFC, every Unicode space as a plain space, and
    invisible format characters (zero-width spaces, joiners, the BOM) removed. Tabs and line breaks stay."""
    text = unicodedata.normalize("NFC", text)
    return "".join(" " if unicodedata.category(c) in _SPACES else c for c in text
                   if unicodedata.category(c) not in _INVISIBLE)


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


def _is_name(word: str, part: str, plain_name: bool = False) -> bool:
    """A1: a word with diacritics matches the part as written; a word without them matches the plain part. A name
    stored without any diacritics ("Ly Minh Binh", plain_name) matches the word without its diacritics too ("Bình")."""
    if plain_name:
        return _plain(word) == part.casefold()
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


def _labels(text: str, rule: re.Pattern, counts: Counter) -> str:
    """Replace each labelled value with [KIND]. A label that ends its line takes the next non-empty line as its value."""
    lines, waiting = text.split("\n"), None
    for i, line in enumerate(lines):
        if waiting and line.strip():
            lines[i] = line[: len(line) - len(line.lstrip())] + f"[{waiting}]"
            counts[waiting] += 1
            waiting = None
            continue
        m = rule.fullmatch(line)
        if not m:
            continue
        kind = _KIND_OF_LABEL[m.group(2).lower()]
        if m.group(4) and m.group(4).strip():
            lines[i] = m.group(1) + m.group(3) + f"[{kind}]"
            counts[kind] += 1
        else:
            waiting = kind
    return "\n".join(lines)


def _vn_phones(text: str, counts: Counter) -> str:
    """Mask VN phones (FR-08-04), brackets allowed around the first group. A number of the wrong length, or followed by a
    currency ("84.000.000.000 VND"), is not a phone and stays."""

    def sub(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group())
        local = "0" + digits[2:] if digits.startswith("84") else digits
        is_phone = (len(local) == 10 and local.startswith("0")) or (len(local) == 11 and local.startswith("02"))
        if not is_phone or _CURRENCY_AFTER.match(m.string, m.end()):
            return m.group()
        counts["PHONE"] += 1
        return "[PHONE]"

    return _VN_PHONE.sub(sub, text)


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
    plain_name = all(_plain(p) == p.casefold() for p in parts)
    orders = [parts]
    if len(parts) > 1:
        orders += [[parts[-1], *parts[:-1]], [*parts[1:], parts[0]]]
    joins = [*orders, [parts[-1], parts[0]], [parts[0], parts[-1]]] if len(parts) > 1 else []  # + given and family alone
    handles = {_plain(sep.join(join)) for join in joins for sep in ("", ".", "_", "-")}
    for email in emails:  # the part before @, as a word, only if it can't be an ordinary word ("test", "data")
        local = _plain(email.split("@")[0]) if email else ""
        named = any(len(_plain(p)) >= 3 and _plain(p) in local for p in parts)
        if len(local) >= 4 and (re.search(r"[._\-\d]", local) or named):
            handles.add(local)
    if handles:
        handle_rule = re.compile(  # "@lamgiahuy", "lamgiahuy.dev" and "lamgiahuy98" too
            r"(?<![\w.-])(?:" + "|".join(re.escape(h) for h in sorted(handles, key=lambda h: (-len(h), h))) + r")"
            r"\d*(?![\w-])",
            re.IGNORECASE,
        )
        text = _replace(text, handle_rule, "NAME", counts)
    words = [(m.start(), m.end(), m.group()) for m in re.finditer(r"\w+", text)]
    spans, taken, n = [], set(), len(parts)
    for i in range(len(words) - n + 1):  # full sequences first (longest form)
        run = words[i : i + n]
        if any(text[a[1] : b[0]].strip() for a, b in zip(run, run[1:])):
            continue  # only whitespace may sit between the parts
        if any(all(_is_name(w[2], p, plain_name) for w, p in zip(run, order)) for order in orders):
            spans.append([run[0][0], run[-1][1]])
            taken |= set(range(i, i + n))
    lone = parts[1:] if n > 1 else parts  # a lone family name is never masked (Q3)
    for i, (start, end, word) in enumerate(words):
        if i not in taken and _capitalised(word) and any(_is_name(word, p, plain_name) for p in lone):
            spans.append([start, end])
    for span in spans:  # fold "Anh", "Mr." … into the [NAME] right after it (only the 12 characters before it are read)
        start = max(0, span[0] - 12)
        m = re.search(r"(?<!\w)(" + "|".join(_HONORIFICS) + r")\.?\s+$", text[start : span[0]])
        if m and (m.start(1) > 0 or start == 0 or not text[start - 1].isalnum()):
            span[0] = start + m.start(1)
    out, pos = [], 0
    for start, end in sorted(spans):
        if start >= pos:
            out += [text[pos:start], "[NAME]"]
            pos = end
            counts["NAME"] += 1
    return "".join(out) + text[pos:]


def _heading(line: str) -> str | None:
    """The line as a heading ("II. QUÁ TRÌNH CÔNG TÁC:" -> "qua trinh cong tac"), or None if it holds a value or a date."""
    text = line[_HEADING_LEAD.match(line).end() :].strip().rstrip(":：").strip()
    if not text or re.search(r"[:：(\d]", text):
        return None
    return _plain(text)


def _is_heading(heading: str | None, names: tuple) -> bool:
    """Either half of "VN / EN" starts with one of the names, as whole words ("kinh nghiem bo sung" counts)."""
    return heading is not None and any(
        half.strip() == name or half.strip().startswith(name + " ") for half in heading.split("/") for name in names
    )


def _employers(text: str, counts: Counter) -> str:
    """When the profile masks employers (D1): under a work-experience heading, up to the next known heading, an entry
    line's employer becomes [EMPLOYER] (each half of "VN / EN"). Bullets and other sections are left alone."""
    lines, inside = text.split("\n"), False
    for i, line in enumerate(lines):
        heading = _heading(line)
        if _is_heading(heading, _EXPERIENCE_HEADINGS):
            inside = True
        elif _is_heading(heading, _OTHER_HEADINGS):
            inside = False
        elif inside and (m := _EMPLOYER_LINE.fullmatch(line)):
            halves = m.group(2).split(" / ")
            counts["EMPLOYER"] += len(halves)
            lines[i] = m.group(1) + " / ".join("[EMPLOYER]" for _ in halves) + m.group(3)
    return "\n".join(lines)


def _mask_text(text: str, known: KnownValues, profile: dict) -> tuple[str, dict]:
    """The masked text and the count per placeholder kind. Same input, same output, byte for byte (FR-08-07)."""
    text = unicodedata.normalize("NFC", text)
    counts: Counter = Counter()
    text = _labels(text, _LABEL_RULE_WITH_SALARY if profile["salary"] else _LABEL_RULE, counts)
    text = _replace(text, _BIRTH_DATE, "BIRTH_DATE", counts, group=1)
    text = _replace(text, _AGE_IN_TEXT, "AGE", counts)
    text = _known(text, known, counts)
    for kind, pattern in _CONTACTS:
        text = _replace(text, pattern, kind, counts)
    text = _vn_phones(text, counts)
    for kind, pattern in _NUMBERS:
        text = _replace(text, pattern, kind, counts)
    for name in sorted(known.names):
        text = _names(text, name, known.emails, counts)
    if profile["employers"]:
        text = _employers(text, counts)
    return text, dict(sorted(counts.items()))
