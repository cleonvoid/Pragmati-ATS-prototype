"""The leftover check (SPEC-08 FR-08-08): looks for personal data still in a masked CV.

Written apart from the masker on purpose: its own normalising, its own word and label lists, standard library only.
masking.py imports find_leftovers and nothing else from here, so a blind spot in the masker isn't copied into the check.
It returns codes only, never the text it found.
"""

import re
import unicodedata

# The fixed order of codes; masking.mask() reports the first one as the reason.
ORDER = ("leftover_name_part", "leftover_email", "leftover_digits", "leftover_url", "leftover_money", "leftover_label")

TONE_MARKS = {chr(0x300), chr(0x301), chr(0x303), chr(0x309), chr(0x323)}  # grave, acute, tilde, hook, dot below (A1)
CURRENCY = r"(?:vnd|vnđ|đ|triệu|tỷ|usd)(?![^\W\d_])"
AMOUNT = re.compile(r"\$\s?\d[\d.,]*|\d[\d.,]*\s*" + CURRENCY, re.IGNORECASE)
SALARY_CUES = ("lương", "mức lương", "thu nhập", "đang nhận", "mong muốn", "salary", "income", "expected", "current",
               "gross", "net", "ctc")
SALARY_SUFFIXES = ("/tháng", "/month", "/năm", "/year")
WORD_WINDOW = 6  # "about 6 words" of a salary cue (SPEC-08)
DIGITS = re.compile(r"\d(?:[ .-]?\d){8,}")  # A3: 9+ digits, also joined by single spaces, dots or dashes
EMAIL = re.compile(r"\S+@\S+\.\S+")
URL = re.compile(r"https?://|www\.|(?<![^\W\d_])(?:linkedin|github|facebook)\.com(?![^\W\d_])", re.IGNORECASE)
# A label line: at the start (after a bullet or a table pipe), the label, an optional "/ English gloss", then a separator
# (":", "-", "–", "|", a tab, or 2+ spaces of a PDF table). "IP address" in a sentence or "Địa chỉ IP:" is not one.
LABEL_LINE = re.compile(
    r"\s*(?:[-•*|]\s*)?"
    r"(?:ngày sinh|năm sinh|date of birth|dob|giới tính|gender|dân tộc|ethnicity|tôn giáo|religion"
    r"|tình trạng hôn nhân|marital status|địa chỉ|address|nơi ở)"
    r"(?:\s*/\s*[^:：|\t\n]{1,30}?)?"
    r"(?: ?[:：\-–|]|\t| {2,})(.*)",
    re.IGNORECASE,
)
PLACEHOLDER = re.compile(r"\[[A-Z_]+\]")


def _fold(word: str) -> str:
    """No diacritics, lower case: 'Bình' -> 'binh', 'Đức' -> 'duc'."""
    word = word.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", word) if unicodedata.category(c) != "Mn").casefold()


def _tone_key(word: str) -> str:
    """The word with its tone mark moved to the end, so old and new placement compare equal ('Hoà' = 'Hòa')."""
    decomposed = unicodedata.normalize("NFD", word)
    tones = [c for c in decomposed if c in TONE_MARKS]
    return ("".join(c for c in decomposed if c not in TONE_MARKS) + "".join(tones[:1])).casefold()


def _same_name(word: str, part: str) -> bool:
    """A1: a word with diacritics is compared with the part as written; a word without them, with the folded part."""
    if _fold(word) != word.casefold():
        return _tone_key(word) == _tone_key(part)
    return word.casefold() == _fold(part)


def _title_or_caps(word: str) -> bool:
    return word[:1].isupper() and (word[1:].islower() or word.isupper())


def _near_salary_cue(text: str, start: int, end: int) -> bool:
    """A salary cue on the amount's line, or within WORD_WINDOW words either side of it."""
    line_start, line_end = text.rfind("\n", 0, start) + 1, text.find("\n", end)
    line = text[line_start : line_end if line_end >= 0 else len(text)]
    before, after = text[:start].split()[-WORD_WINDOW:], text[end:].split()[: WORD_WINDOW + 1]
    window = f"{line}\n{' '.join(before)} {text[start:end]} {' '.join(after)}".casefold()
    if any(suffix in window for suffix in SALARY_SUFFIXES):
        return True
    return any(re.search(r"(?<![^\W\d_])" + re.escape(cue) + r"(?![^\W\d_])", window) for cue in SALARY_CUES)


def _is_amount(text: str, start: int, end: int) -> bool:
    """A grouped number right next to a currency is money, not an id (SPEC-08, '2.000.000.000 VND')."""
    return text[max(0, start - 2) : start].rstrip().endswith("$") or bool(re.match(r"\s*" + CURRENCY, text[end:], re.I))


def find_leftovers(text: str, name_parts: list[str], *, check_money: bool) -> list[str]:
    """One code per hit, in ORDER. Empty means nothing personal was found."""
    text = unicodedata.normalize("NFC", text)
    parts = [unicodedata.normalize("NFC", p) for p in name_parts if len(_fold(p)) >= 3]
    hits = []
    for word in re.findall(r"\w+", text):
        if _title_or_caps(word) and any(_same_name(word, p) for p in parts):  # A2: lowercase lone parts are left
            hits.append("leftover_name_part")
    hits += ["leftover_email"] * len(EMAIL.findall(text))
    hits += ["leftover_digits" for m in DIGITS.finditer(text) if not _is_amount(text, m.start(), m.end())]
    hits += ["leftover_url"] * len(URL.findall(text))
    if check_money:
        hits += ["leftover_money" for m in AMOUNT.finditer(text) if _near_salary_cue(text, m.start(), m.end())]
    for line in text.splitlines():
        label = LABEL_LINE.match(line)
        if label and re.search(r"[^\W_]", PLACEHOLDER.sub("", label.group(1))):  # a value other than a placeholder
            hits.append("leftover_label")
    return sorted(hits, key=ORDER.index)
