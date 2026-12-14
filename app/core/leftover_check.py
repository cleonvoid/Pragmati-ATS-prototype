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
# A3: 9+ digits, also joined by one dot, dash, en dash or slash, or around a bracket, each with any run of spaces or tabs
# around it, or by spaces or tabs alone: "(0977) 000 105", "0977 - 000 - 105", "0977  000  105" (audit, Dec 7).
DIGITS = re.compile(r"\d(?:(?:[ \t]*[-–./()][ \t]*|[_,]|[ \t]+)?\d){8,}")  # FIX-18: also "0912_345_678", "0912,345,678" (not ", ")
DATE_RANGE = re.compile(r"\d{1,2}[./]\d{4}[ \t]*[-–][ \t]*\d{1,2}[./]\d{4}")  # "01.2019 - 12.2021": two dates, not an id
EMAIL = re.compile(r"\S+@\S+\.\S+")
# FIX-04, disguised emails. SPOKEN_EMAIL: "[at]", "(at)" or "a còng", then a host whose dot is written or said, any 2-6
# letter ending; or "@" or " at " with a said dot ("dot", "chấm", "[dot]", "(dot)"). Screening reuses it for criteria.
SAID = r"(?:\s*[\[(]\s*dot\s*[\])]\s*|\s+(?:dot|chấm)\s+)"
SPOKEN_EMAIL = re.compile(
    r"(?<![\w.+-])[\w.+-]+(?:"
    r"(?:\s*\[\s*at\s*\]\s*|\s*\(\s*at\s*\)\s*|\s+a\s+còng\s+)\w[\w-]*(?:(?:" + SAID + r"|\.)\w[\w-]*)*"
    r"(?:" + SAID + r"|\.)[a-z]{2,24}(?![^\W\d_])"
    r"|(?:\s*@\s*|\s+at\s+)\w[\w-]*(?:(?:" + SAID + r"|\.)\w[\w-]*)*" + SAID + r"[a-z]{2,24}(?![^\W\d_])"
    r"|(?:\s*\n\s*@|@\s*\n)\s*\w[\w-]*(?:(?:" + SAID + r"|\.)\w[\w-]*)*(?:" + SAID + r"|\.)[a-z]{2,24}(?![^\W\d_])"  # split by a line break
    r"|[ \t]+@[ \t]+\w[\w-]*(?:[ \t]*\.[ \t]*\w[\w-]*)*[ \t]*\.[ \t]*[a-z]{2,24}(?![^\W\d_])"  # FIX-18: "x @ host.vn" ("@team" is a mention)
    r"|[ \t]*@[ \t]*\w[\w-]*(?:[ \t]*\.[ \t]*\w[\w-]*)*(?:[ \t]+\.[ \t]*|\.[ \t]+)[a-z]{2,24}(?![^\W\d_]))",  # FIX-18: "x@host . vn"
    re.IGNORECASE,
)
# Broader on purpose (Hoang, Dec 9): a lowercase word, " at ", a dotted host ("nguyenvana at company.vn"). It also holds
# back "engineer at Tiki.vn": an unclear case is held back, not shown.
# Each email form has one: "@", "[", "(", the whole word at / dot / còng, or "chấm" and an ending ("chấm vn", not "chấm công").
EMAIL_CUE = re.compile(r"[@\[(]|\b(?:at|dot|còng)\b|\bchấm\s+[a-z]{2,6}\b", re.IGNORECASE)
LOWERCASE_AT_HOST = re.compile(r"(?<![\w.+-])[a-z0-9._+-]*[a-z][a-z0-9._+-]*\s+(?i:at)\s+\w[\w-]*(?:\.\w[\w-]*)*\.[A-Za-z]{2,6}(?![^\W\d_])")
URL = re.compile(r"https?://|www\.|(?<![^\W\d_])(?:linkedin|github|facebook)\.com(?![^\W\d_])"
                 r"|(?<![\w.])(?:x|twitter|instagram|tiktok)\.com/|(?<![\w.])(?:t|zalo)\.me/", re.IGNORECASE)  # FIX-18
# A label line: at the start (after a bullet or a table pipe), the label, an optional "/ English gloss", then a separator
# (":", "-", "–", "|", a tab, or 2+ spaces of a PDF table). "IP address" in a sentence or "Địa chỉ IP:" is not one.
# A dash separates only after a space ("Address-space" is not a label). A label that ends its line has its value on the
# next non-empty line ("Địa chỉ:" then "12 Lê Lợi").
LABEL_LINE = re.compile(
    r"[ \t]*(?:[-•*|][ \t]*)?"
    r"(?:ngày sinh|năm sinh|sinh ngày|sinh năm|date of birth|birthday|dob|giới tính|gender|dân tộc|ethnicity|tôn giáo|religion"
    r"|tình trạng hôn nhân|marital status|địa chỉ|address|nơi ở|số hộ chiếu|hộ chiếu|passport number|passport no|passport)"
    r"(?:[ \t]*/[ \t]*[^:：|\t\n]{1,30}?)?"
    r"(?:(?: ?[:：|]| [-–]|\t| {2,})(.*)|[ \t]*$)",
    re.IGNORECASE,
)
BIRTH_LABEL_DATE = re.compile(  # a date right after a birth label, anywhere: "Ngày sinh 01/02/1998"
    r"(?<![^\W\d_])(?:ngày sinh|năm sinh|sinh ngày|sinh năm|date of birth|birthday|dob)[ \t]+"
    r"(?:(?:19|20)\d\d[/.-]\d{1,2}[/.-]\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|(?:19|20)\d\d)(?!\d)",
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


def _keys(word: str) -> tuple[str, str, str]:
    """What _same_name compares: (lower case, folded, tone key)."""
    return word.casefold(), _fold(word), _tone_key(word)


def _same_name(word: tuple, part: tuple, plain_name: bool) -> bool:
    """word and part are _keys() tuples, so nothing is folded here.
    A1: a word with diacritics is compared with the part as written; a word without them, with the folded part.
    A name stored with no diacritics at all ("Ly Minh Binh") is compared with the folded word ("Bình")."""
    word_lower, word_folded, word_tone = word
    part_lower, part_folded, part_tone = part
    if plain_name:
        return word_folded == part_lower
    if word_folded != word_lower:
        return word_tone == part_tone
    return word_lower == part_folded


def _accented_name(text: str, name_parts: list[str]) -> list[str] | None:
    """For a name stored without diacritics: the CV's accented writing of the full name (as stored, or given name
    first), as parts in stored order; None if the CV never writes it with diacritics."""
    words = [(m.start(), m.end(), m.group()) for m in re.finditer(r"\w+", text)]
    n = len(name_parts)
    folded = {word: _fold(word) for word in {*name_parts, *(w for _, _, w in words)}}  # once per word, this call only
    for order in ([*range(n)], [n - 1, *range(n - 1)]):
        for i in range(len(words) - n + 1):
            run = words[i : i + n]
            if any(text[a[1] : b[0]].strip() for a, b in zip(run, run[1:])):
                continue
            accented = any(folded[w] != w.casefold() for _, _, w in run)
            if accented and all(folded[w] == folded[name_parts[k]] for (_, _, w), k in zip(run, order)):
                found = [""] * n
                for (_, _, w), k in zip(run, order):
                    found[k] = w
                return found
    return None


def _name_sequences(parts: list[str]) -> list[list[str]]:
    """Runs of name parts that are personal in any case, longest first: the full name (as stored, given name first,
    middle + given + family) and family + given in either order. Parts are stored family first, given last."""
    if len(parts) < 2:
        return []
    family, middle, given = parts[0], parts[1:-1], parts[-1]
    full = [[*parts], [given, family, *middle], [*middle, given, family]] if middle else []
    return [*full, [family, given], [given, family]]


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


def _is_ipv4(digits: str) -> bool:
    """"10.10.100.254": four dot-separated numbers 0-255 without leading zeros (a dotted CCCD starts with 0)."""
    groups = digits.split(".")
    return len(groups) == 4 and all(g.isdigit() and int(g) <= 255 and (g == "0" or not g.startswith("0")) for g in groups)


def _has_value(text: str) -> bool:
    """Anything but placeholders and punctuation."""
    return re.search(r"[^\W_]", PLACEHOLDER.sub("", text)) is not None


def _is_amount(text: str, start: int, end: int) -> bool:
    """A grouped number right next to a currency is money, not an id (SPEC-08, '2.000.000.000 VND')."""
    return text[max(0, start - 2) : start].rstrip().endswith("$") or bool(re.match(r"\s*" + CURRENCY, text[end:], re.I))


def _email_count(text: str) -> int:
    """Plain and disguised emails. For speed (FIX-04) the patterns run only on two-line windows: a line with an
    EMAIL_CUE and the line after it, and a line that starts with a cue and the line before it. Never more than two lines."""
    lines = text.split("\n")
    starts = [0]
    for line in lines[:-1]:
        starts.append(starts[-1] + len(line) + 1)
    windows = set()
    for i, line in enumerate(lines):
        if EMAIL_CUE.search(line):
            windows.add((i, min(i + 1, len(lines) - 1)))
            if i and EMAIL_CUE.match(line.lstrip()):
                windows.add((i - 1, i))
    found = set()  # (which pattern, start, end): a hit seen from two windows counts once
    for first, last in windows:
        for n, pattern in enumerate((EMAIL, SPOKEN_EMAIL, LOWERCASE_AT_HOST)):
            found |= {(n, m.start(), m.end()) for m in pattern.finditer(text, starts[first], starts[last] + len(lines[last]))}
    return len(found)


def find_leftovers(text: str, name_parts: list[str], *, check_money: bool, source_text: str | None = None) -> list[str]:
    """One code per hit, in ORDER. Empty means nothing personal was found.
    source_text: the CV before masking. For a name stored without diacritics, the check looks there (its own search) for
    the CV's accented writing of the full name, because in `text` the masker has already replaced it."""
    text = unicodedata.normalize("NFKC", text)  # as mask() does: full-width "＠" and digits are plain (FIX-06)
    name_parts = [unicodedata.normalize("NFKC", p) for p in name_parts]
    plain_name = bool(name_parts) and all(_fold(p) == p.casefold() for p in name_parts)
    if plain_name and (accented := _accented_name(unicodedata.normalize("NFKC", source_text or text), name_parts)):
        name_parts, plain_name = accented, False
    # Alone, only the given name counts (Hoang, Dec 7): a lone family name ("Đại học Tôn Đức Thắng", "đường Nguyễn Huệ")
    # or middle name is not personal on its own. Inside a name sequence every part counts, in any case.
    given = [p for p in name_parts[-1:] if len(_fold(p)) >= 3]
    words = [(m.start(), m.end(), m.group()) for m in re.finditer(r"\w+", text)]
    keys = {word: _keys(word) for word in {*name_parts, *(w for _, _, w in words)}}  # once per word, this call only
    hits, in_sequence = [], set()
    for seq in _name_sequences(name_parts):
        for i in range(len(words) - len(seq) + 1):
            run = words[i : i + len(seq)]
            if in_sequence & set(range(i, i + len(seq))) or any(text[a[1] : b[0]].strip() for a, b in zip(run, run[1:])):
                continue
            if all(_same_name(keys[w], keys[p], plain_name) for (_, _, w), p in zip(run, seq)):
                hits.append("leftover_name_part")
                in_sequence |= set(range(i, i + len(seq)))
    for i, (_, _, word) in enumerate(words):
        if i not in in_sequence and _title_or_caps(word) and any(_same_name(keys[word], keys[p], plain_name) for p in given):
            hits.append("leftover_name_part")  # A2: a lowercase lone given name is left
    hits += ["leftover_email"] * _email_count(text)
    hits += ["leftover_digits" for m in DIGITS.finditer(text)
             if not (_is_amount(text, m.start(), m.end()) or _is_ipv4(m.group()) or DATE_RANGE.fullmatch(m.group()))]
    hits += ["leftover_url"] * len(URL.findall(text))
    if check_money:
        hits += ["leftover_money" for m in AMOUNT.finditer(text) if _near_salary_cue(text, m.start(), m.end())]
    lines = text.splitlines()
    for i, line in enumerate(lines):
        # FIX-18: a label may open any column of a "a | b | c" line, not only the first
        hits += ["leftover_label" for col in line.split("|")[1:] if (c := LABEL_LINE.match(col)) and _has_value(c.group(1) or "")]
        label = LABEL_LINE.match(line)
        value = (label.group(1) or "") if label else ""
        if label and _has_value(value):  # a value other than a placeholder
            hits.append("leftover_label")
        elif label and not value.strip():  # the label ends its line: the next non-empty line is its value
            if _has_value(next((later for later in lines[i + 1 :] if later.strip()), "")):
                hits.append("leftover_label")
        hits += ["leftover_label"] * len(BIRTH_LABEL_DATE.findall(line))
    return sorted(hits, key=ORDER.index)
