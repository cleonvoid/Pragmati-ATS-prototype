"""Masking CVs for guests and model calls (SPEC-08).

One entry point: mask(conn, candidate_id, *, purpose) -> Masked | Withheld. It reads the candidate through the caller's
connection (the caller's RLS), except for purpose="guest" (row 09, FR-09-16): a guest's connection can't read raw values,
so it reads them through its own short pragmati_masker connection, opened and closed inside mask(). It masks, runs the leftover check on the final text, writes one event
and returns. No caller ever gets a bare string, and Withheld has no text at all.
The rules (_normalise, _strip_boilerplate, _mask_text, KnownValues) are private to this module and its tests. They are
this module's own: nothing but find_leftovers is taken from leftover_check, and no list is shared with it, so a blind spot
here isn't a blind spot there. The tenant's profile ({"salary": bool, "employers": bool}) is passed in by the web layer
(app/config/tenants.py masking_profile); app/core/ never reads the config, and no tenant is named here.
"""

import hashlib
import re
import time
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass

import psycopg

from app.core.events import PLACEHOLDER_KINDS, emit
from app.core.leftover_check import find_leftovers

MASK_RULES_VERSION = "m4"  # m2: disguised emails (FIX-04); m3: NFKC (full-width ＠ and digits) and passports (FIX-06); m4: FIX-18 gaps


class CandidateNotVisible(Exception):
    """The caller can't read this candidate: unknown, another tenant's, or hidden from their role (exec_band_L9)."""


@dataclass(frozen=True)
class Masked:
    text: str
    counts: dict  # placeholder kind ("name", "email" …) -> how many
    rule_version: str

    @property
    def sha256(self) -> str:
        """For row 15's cache and row 09's audit: the masked text's hash."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Withheld:
    """Nothing is shown. Deliberately no text field, so no code path can render a half-masked CV."""

    reason_code: str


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
    "BIRTH_DATE": ("ngày sinh", "năm sinh", "sinh ngày", "sinh năm", "date of birth", "birthday", "dob", "born"),
    "AGE": ("tuổi", "age"),
    "GENDER": ("giới tính", "gender", "sex"),
    "ETHNICITY": ("dân tộc", "ethnicity"),
    "RELIGION": ("tôn giáo", "religion"),
    "MARITAL_STATUS": ("tình trạng hôn nhân", "hôn nhân", "marital status"),
    "REFEREE": ("người tham chiếu", "tham chiếu", "referee", "reference"),
    "NATIONAL_ID": ("số hộ chiếu", "hộ chiếu", "passport number", "passport no", "passport"),  # FIX-06: "C1234567" fits no number rule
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
_DATE = r"(?:19|20)\d\d[/.-]\d{1,2}[/.-]\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|(?:19|20)\d\d"  # FIX-18: ISO first
_BIRTH_DATE = re.compile(  # a birth label followed directly by a date, anywhere: "Ngày sinh 01/02/1998", "born in 1995"
    r"(?<![^\W\d_])(?:" + "|".join(_LABELS["BIRTH_DATE"]) + r")[ \t]+(?:(?:on|in|vào|năm|ngày)[ \t]+)?(" + _DATE + r")(?!\d)",
    re.IGNORECASE,
)
# FIX-18: a line right after an address value that starts with a ward, district or city word is the address's next line.
_ADDRESS_LINE = re.compile(r"[ \t]*(?:phường|quận|huyện|xã|thị xã|thị trấn|tp\.?|thành phố|tỉnh|ward|district)(?![^\W\d_])",
                           re.IGNORECASE)
_AGE_IN_TEXT = re.compile(r"(?<!\w)\d{1,2}\s*(?:tuổi|years old)(?!\w)", re.IGNORECASE)

# Pattern rules (FR-08-04). Digit rules need a word boundary on both sides, so "SĐT0977000116" is left (CV-PII-16).
# Disguised emails (FIX-04): "x[at]host.vn", "x (at) host (dot) com", "x a còng host chấm vn", "x@host dot com",
# "x at host dot com", and a plain " at " with a written dot when the left part has a dot, underscore, plus or digit
# ("nguyen.van.a at host.vn") or the host is a webmail ("x at gmail.com"). An explicit at sign takes any 2-6 letter ending
# ("chấm ai"); a plain " at " only a known one. "engineer at Tiki.vn" is left; the check holds that CV back.
_SAID_DOT = r"(?:\s*[\[(]\s*dot\s*[\])]\s*|\s+(?:dot|chấm)\s+)"
_ANY_DOT = r"(?:" + _SAID_DOT + r"|\.)"
_HOST = r"[^\W_][\w-]*"
_ENDING = r"[a-z]{2,24}(?![^\W\d_])"  # FIX-18: ".digital", ".technology"
_KNOWN_ENDING = r"(?:com|vn|net|org|edu|io)(?![^\W\d_])"
_DISGUISED_EMAIL = re.compile(  # one pass per word start: the left part is read once, then the forms are tried
    r"(?<![\w.+-])(?:"
    r"(?=[^\W\d_][\w+-]*[._+\d])[\w.+-]+\s+at\s+" + _HOST + r"(?:\." + _HOST + r")*\." + _KNOWN_ENDING
    + r"|[\w.+-]+(?:"
    r"(?:\s*[\[(]\s*at\s*[\])]\s*|\s+a\s+còng\s+)" + _HOST + r"(?:" + _ANY_DOT + _HOST + r")*" + _ANY_DOT + _ENDING
    + r"|\s*@\s*" + _HOST + r"(?:" + _ANY_DOT + _HOST + r")*" + _SAID_DOT + _ENDING
    + r"|[ \t]+@[ \t]+" + _HOST + r"(?:[ \t]*\.[ \t]*" + _HOST + r")*[ \t]*\.[ \t]*" + _ENDING  # FIX-18: "x @ host.vn"
    + r"|[ \t]*@[ \t]*" + _HOST + r"(?:[ \t]*\.[ \t]*" + _HOST + r")*(?:[ \t]+\.[ \t]*|\.[ \t]+)" + _ENDING  # FIX-18: "x@host . vn"
    + r"|(?:\s*\n\s*@\s*|\s*@\s*\n\s*)" + _HOST + r"(?:" + _ANY_DOT + _HOST + r")*" + _ANY_DOT + _ENDING  # "x\n@host.vn"
    + r"|\s+at\s+(?:" + _HOST + r"(?:" + _ANY_DOT + _HOST + r")*" + _SAID_DOT + _KNOWN_ENDING
    + r"|(?:gmail|yahoo|outlook|hotmail|icloud)(?:\." + _KNOWN_ENDING + r")+)))",
    re.IGNORECASE,
)
# Every disguised form has one of these: "@", "[", "(", the whole word "at", "dot" or "còng", or "chấm" before a 2-6
# letter ending ("chấm com"; not "chấm công"). "data", "that" and "management" are not triggers.
_EMAIL_TRIGGER = re.compile(r"@|\[|\(|(?<!\w)(?:at|dot|còng)(?!\w)|(?<!\w)chấm\s+[a-z]{2,6}(?![^\W\d_])", re.IGNORECASE)
_CONTACTS = (  # first, so a phone inside an email or a URL goes with it
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("URL", re.compile(r"https?://\S+|www\.\S+|(?<![\w.])(?:github|gitlab|linkedin|facebook|fb|x|twitter|instagram|tiktok)\.com/\S+"
                       r"|(?<![\w.])(?:t|zalo)\.me/\S+", re.I)),  # FIX-18: Telegram, Zalo, X handles
)
_NUMBERS = (  # after the VN phones
    ("PHONE", re.compile(r"(?<![\w+])\+[1-9](?:[ .-]?\d){7,14}(?!\w)")),
    ("NATIONAL_ID", re.compile(r"(?<!\w)(?:\d{12}|\d{9})(?!\w)")),
    ("NATIONAL_ID", re.compile(r"(?<![\w,])\d{3}(?:_\d{3}){2,3}(?![\w,])")),  # FIX-18: "001_299_012_001"
)

# A VN phone, the first group possibly in brackets: "0977 000 105", "(0977) 000 105", "(024) 3826 1234", "+84-977…".
# Groups are joined by one dot, dash, en dash or slash with any run of spaces or tabs around it, or by spaces or tabs
# alone: "0977 - 000 - 105", "0977  000  105", "0977/000/105" (audit, Dec 7). Its digits are checked in _vn_phones, so a
# run of the wrong length is left alone.
_VN_PHONE = re.compile(
    r"(?<![\w+(])(?:\([ \t]?(?:\+84|84|0)\d{0,3}[ \t]?\)|(?:\+84|84|0))(?:(?:[ \t]*[-–./][ \t]*|[_,]|[ \t]+)?\d){1,11}(?![^\W_])")  # FIX-18: "_" and "," with no space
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
    """mask() runs this first, before the masker and the check: NFKC (full-width "＠" and digits become plain ones, FIX-06),
    every Unicode space as a plain space, and invisible format characters (zero-width spaces, joiners, the BOM) removed.
    Tabs and line breaks stay."""
    text = unicodedata.normalize("NFKC", text)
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


def _forms(word: str) -> tuple[str, str, str]:
    """The word's three forms for name matching: (lower case, plain, tone-free)."""
    return word.casefold(), _plain(word), _tone_free(word)


def _is_name(word: tuple, part: tuple, plain_name: bool = False, lone: bool = False) -> bool:
    """word and part are _forms() tuples, so nothing is folded here.
    A1: a word with diacritics matches the part as written; a word without them matches the plain part.
    plain_name (stored without diacritics, none recovered from the CV): in a full sequence any word matches folded; a
    lone word matches only if it has no diacritics itself ("Nam" yes, "Năm" never)."""
    word_lower, word_plain, word_tone_free = word
    part_lower, part_plain, part_tone_free = part
    has_marks = word_plain != word_lower
    if plain_name:
        return not (lone and has_marks) and word_plain == part_lower
    if has_marks:
        return word_tone_free == part_tone_free
    return word_lower == part_plain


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
    lines, waiting, after_address = text.split("\n"), None, False
    for i, line in enumerate(lines):
        if waiting and line.strip():
            lines[i] = line[: len(line) - len(line.lstrip())] + f"[{waiting}]"
            counts[waiting] += 1
            waiting = None
            continue
        if after_address and _ADDRESS_LINE.match(line):  # FIX-18: "Phường Bến Nghé, Quận 1": the address goes on
            lines[i] = line[: len(line) - len(line.lstrip())] + "[ADDRESS]"
            counts["ADDRESS"] += 1
            continue
        after_address = False
        m = rule.fullmatch(line)
        if not m and "|" in line:  # FIX-18: "Skills: Go | Địa chỉ: 12 … | Giới tính: Nam": a label opens any column
            parts = re.split(r"([ \t]*\|[ \t]*)", line)
            for j in range(2, len(parts), 2):
                col = rule.fullmatch(parts[j])
                if col and col.group(4) and col.group(4).strip():
                    kind = _KIND_OF_LABEL[col.group(2).lower()]
                    parts[j] = col.group(1) + col.group(3) + f"[{kind}]"
                    counts[kind] += 1
            lines[i] = "".join(parts)
            continue
        if not m:
            continue
        kind = _KIND_OF_LABEL[m.group(2).lower()]
        if m.group(4) and m.group(4).strip():
            lines[i] = m.group(1) + m.group(3) + f"[{kind}]"
            counts[kind] += 1
            after_address = kind == "ADDRESS"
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


def _recover_accents(words: list, text: str, parts: list) -> list | None:
    """A name stored without diacritics ("Nguyen Thanh Long"): the CV's own accented writing of the full name
    ("Nguyễn Thành Long", in any of the three orders), as parts in stored order; None if the CV never writes it so."""
    n = len(parts)
    orders = [list(range(n))] + ([[n - 1, *range(n - 1)], [*range(1, n), 0]] if n > 1 else [])
    plain = {word: _plain(word) for word in {*parts, *(w[2] for w in words)}}  # each word folded once, local to this call
    for i in range(len(words) - n + 1):
        run = words[i : i + n]
        if any(text[a[1] : b[0]].strip() for a, b in zip(run, run[1:])):
            continue
        if any(plain[w[2]] != w[2].casefold() for w in run):  # at least one word written with diacritics
            for order in orders:
                if all(plain[w[2]] == plain[parts[k]] for w, k in zip(run, order)):
                    recovered = [""] * n
                    for w, k in zip(run, order):
                        recovered[k] = w[2]
                    return recovered
    return None


def _names(text: str, full_name: str, emails: tuple, counts: Counter) -> str:
    """FR-08-03: the full name in three orders (any case), a lone given or middle name (Title-case or ALL CAPS),
    handles made of the name parts or the email local part; an honorific just before a masked name goes with it."""
    parts = unicodedata.normalize("NFC", full_name).split()
    if not parts:
        return text
    plain_name = all(_plain(p) == p.casefold() for p in parts)
    if plain_name:  # use the CV's accented writing of the name if it has one, then match as for an accented name
        recovered = _recover_accents([(m.start(), m.end(), m.group()) for m in re.finditer(r"\w+", text)], text, parts)
        if recovered:
            parts, plain_name = recovered, False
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
    # Each distinct word and name part folded once (SPEC-08 latency). A local dict: nothing outlives this call.
    forms = {word: _forms(word) for word in {*parts, *(w[2] for w in words)}}
    spans, taken, n = [], set(), len(parts)
    sequences = list(orders)
    if n > 2:  # middle + given, either order: a middle name is masked only inside a sequence (Hoang, Dec 7)
        sequences += [[*parts[1:]], [parts[-1], *parts[1:-1]]]
    for seq in sequences:  # longest first: the full name, then middle + given
        for i in range(len(words) - len(seq) + 1):
            run = words[i : i + len(seq)]
            if taken & set(range(i, i + len(seq))) or any(text[a[1] : b[0]].strip() for a, b in zip(run, run[1:])):
                continue  # only whitespace may sit between the parts
            if all(_is_name(forms[w[2]], forms[p], plain_name) for w, p in zip(run, seq)):
                spans.append([run[0][0], run[-1][1]])
                taken |= set(range(i, i + len(seq)))
    lone = parts[-1:]  # alone, only the given name: never the family name (Q3) or a middle name (Hoang, Dec 7)
    for i, (start, end, word) in enumerate(words):
        if i not in taken and _capitalised(word) and any(_is_name(forms[word], forms[p], plain_name, lone=True) for p in lone):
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


def _disguised_emails(text: str, counts: Counter) -> str:
    """FIX-04, before the other contact rules. The full pattern runs only on pairs of lines, so a long CV keeps its
    latency budget (AC-08-10): a line with a trigger read with the next line, and a line that starts with a trigger read
    with the line before ("nguyen.van.a" then "@gmail.com"). A match holds at most one line break."""
    lines = text.split("\n")
    starts = [0]
    for line in lines[:-1]:
        starts.append(starts[-1] + len(line) + 1)
    pairs = set()
    for i, line in enumerate(lines):
        if _EMAIL_TRIGGER.search(line):
            pairs.add((i, min(i + 1, len(lines) - 1)))
            if i > 0 and _EMAIL_TRIGGER.match(line.lstrip()):
                pairs.add((i - 1, i))
    spans = {(m.start(), m.end()) for a, b in pairs
             for m in _DISGUISED_EMAIL.finditer(text, starts[a], starts[b] + len(lines[b]))}
    out, end = [], 0
    for start, stop in sorted(spans, key=lambda s: (s[0], -s[1])):  # two pairs can find the same address: keep one
        if start >= end:
            out += [text[end:start], "[EMAIL]"]
            counts["EMAIL"] += 1
            end = stop
    return "".join(out) + text[end:]


def _mask_text(text: str, known: KnownValues, profile: dict) -> tuple[str, dict]:
    """The masked text and the count per placeholder kind. Same input, same output, byte for byte (FR-08-07)."""
    text = unicodedata.normalize("NFC", text)
    counts: Counter = Counter()
    text = _labels(text, _LABEL_RULE_WITH_SALARY if profile["salary"] else _LABEL_RULE, counts)
    text = _replace(text, _BIRTH_DATE, "BIRTH_DATE", counts, group=1)
    text = _replace(text, _AGE_IN_TEXT, "AGE", counts)
    text = _known(text, known, counts)
    text = _disguised_emails(text, counts)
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


def _known_values(conn: psycopg.Connection, candidate_id: str) -> tuple[str, KnownValues] | None:
    """(cv_text, the candidate's own values), read through the caller's connection, so RLS decides; None if not visible.
    Every email and phone ever recorded (each board row's, in candidate_sources) counts, not only the displayed ones."""
    try:
        candidate_id = str(uuid.UUID(candidate_id))
    except ValueError:
        return None
    row = conn.execute(
        "select full_name, email, phone, email_norm, phone_norm, cv_text from candidates where id = %s", (candidate_id,)
    ).fetchone()
    if row is None:
        return None
    full_name, *contacts, cv_text = row
    emails, phones = {contacts[0], contacts[2]}, {contacts[1], contacts[3]}
    for email, phone, email_norm, phone_norm in conn.execute(
        "select email, phone, email_norm, phone_norm from candidate_sources where candidate_id = %s", (candidate_id,)
    ):
        emails |= {email, email_norm}
        phones |= {phone, phone_norm}
    national_ids = {r[0] for r in conn.execute(
        "select national_id from hires where candidate_id = %s and national_id is not null", (candidate_id,)
    )}
    clean = lambda values: tuple(sorted(v for v in values if v))  # noqa: E731
    return cv_text or "", KnownValues(
        names=clean({full_name}), emails=clean(emails), phones=clean(phones), national_ids=clean(national_ids)
    )


def _known_values_for_guest(conn: psycopg.Connection, candidate_id: str) -> tuple[str, KnownValues] | None:
    """_known_values through a pragmati_masker connection that lives only for this call (FR-09-16). The tenant, pod and
    link come from the guest's own transaction (app.tenant_id, app.pod_id, app.guest_link_id), so a caller can't name
    another link; with no link, nothing.
    The masker's policies (migration 012) let it read only the link's active, standard candidates while the link is valid."""
    from app.db.session import masker_tx  # imported here, not at the top: the session module imports the web layer

    tenant_id, pod_id, link_id = conn.execute(
        "select current_setting('app.tenant_id', true), current_setting('app.pod_id', true), "
        "current_setting('app.guest_link_id', true)"
    ).fetchone()
    if not link_id:
        return None
    with masker_tx(tenant_id, pod_id, link_id) as masker:
        return _known_values(masker, candidate_id)


def mask(conn: psycopg.Connection, candidate_id: str, *, purpose: str, profile: dict) -> Masked | Withheld:
    """The only way to get a CV's masked text (FR-08-01). Raises CandidateNotVisible (and writes no event) when the caller
    can't read the candidate. Otherwise one event: cv_masked or cv_mask_withheld, ids, codes and counts only."""
    found = _known_values_for_guest(conn, candidate_id) if purpose == "guest" else _known_values(conn, candidate_id)
    if found is None:
        raise CandidateNotVisible()
    cv_text, known = found
    ids = {"candidate_id": str(uuid.UUID(candidate_id)), "purpose": purpose, "rules_version": MASK_RULES_VERSION}
    started = time.perf_counter()
    try:  # fail closed: if the masker or the check breaks, nothing is shown
        source = _strip_boilerplate(_normalise(cv_text))
        text, counts = _mask_text(source, known, profile)
        name_parts = known.names[0].split() if known.names else []
        leftovers = find_leftovers(text, name_parts, check_money=profile["salary"], source_text=source)
    except Exception:
        text, counts, leftovers = None, {}, ["mask_error"]
    latency_ms = round((time.perf_counter() - started) * 1000, 2)
    if leftovers:
        emit(conn, "cv_mask_withheld", f"mask_{purpose}",
             {**ids, "reason": leftovers[0], "hits": len(leftovers) if text is not None else 0, "latency_ms": latency_ms})
        return Withheld(reason_code=leftovers[0])
    counts = {kind.lower(): n for kind, n in counts.items()}
    emit(conn, "cv_masked", f"mask_{purpose}",
         {**ids, "latency_ms": latency_ms, **{f"n_{kind}": counts.get(kind, 0) for kind in PLACEHOLDER_KINDS}})
    return Masked(text=text, counts=counts, rule_version=MASK_RULES_VERSION)
