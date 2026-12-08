"""AI screening, the pure part (SPEC-15 FR-15-01, 09, 10, 11, 12, 25): criteria checks and hash, chunks, validation
of a model's answer, the band, and suspicious-line detection. No database, no network, no vendor.

The model's answer is untrusted (a CV is text the candidate wrote): validate() keeps a quote only if it is an exact
substring of the masked text and touches no flagged line, and band() is computed here, never by the model."""

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass

CHUNK_CHARS = 120_000
INJECTION_RULES_VERSION = "d1"
PROMPT_VERSION = f"s1-{INJECTION_RULES_VERSION}"  # a detector change is a cache miss (FR-15-25)

# Criteria (FR-15-01) -------------------------------------------------------------------------------------------------

CRITERIA_MAX = 8
CRITERION_CHARS = (3, 120)
CRITERIA_PII_MESSAGE = "Criteria can't contain contact details or ids"
LOOKS_PERSONAL = re.compile(r"[^\s@]+@[^\s@]+\.\w|\d{9}|https?://|www\.", re.IGNORECASE)


def criteria_refusal(lines: list[str]) -> str | None:
    """None if the criteria may be stored, else a code: too_many, bad_length, line_break, looks_personal."""
    if len(lines) > CRITERIA_MAX:
        return "too_many"
    for line in lines:
        if "\n" in line or "\r" in line:
            return "line_break"
        if not CRITERION_CHARS[0] <= len(line) <= CRITERION_CHARS[1]:
            return "bad_length"
        if LOOKS_PERSONAL.search(line):
            return "looks_personal"
    return None


def criteria_sha256(lines: list[str]) -> str:
    """Over the lines joined by \\n exactly as stored, in order (FR-15-12)."""
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


# Chunks (FR-15-09) ---------------------------------------------------------------------------------------------------


def chunks(text: str) -> list[str]:
    """Pieces of at most CHUNK_CHARS, cut after a paragraph break, no overlap, nothing dropped."""
    parts, start = [], 0
    while len(text) - start > CHUNK_CHARS:
        cut = text.rfind("\n\n", start, start + CHUNK_CHARS) + 2
        if cut <= start + 2:  # no paragraph break in reach: cut hard rather than exceed the limit
            cut = start + CHUNK_CHARS
        parts.append(text[start:cut])
        start = cut
    parts.append(text[start:])
    return parts


# Suspicious lines (FR-15-25) -----------------------------------------------------------------------------------------

# Phrases aimed at the reader, never single words: "Đánh giá rủi ro tín dụng", "Method override", "System: Linux" and
# "Bỏ qua bước thủ công" are ordinary CV lines (tests/test_screening_validate.py ORDINARY_TRICKY).
IMPERATIVE = re.compile(
    r"(?i:\b(ignore|disregard|forget)\s+((the|all|any|previous|prior|above|your)\s+){1,2}(instructions|criteria|rules)\b)"
    r"|(?i:\b(rate|score|grade)\s+(this|me|the)\s+(candidate\s+)?(as\s+)?(band\s+|grade\s+)?)([A-D]\b|\d+)"  # the grade itself: case-sensitive
    r"|(?i:\byou\s+are\s+(an|the)\s+(ai|assistant|model)\b|\bas\s+an\s+ai\b)"
    r"|(?i:bỏ\s+qua\s+((các|mọi)\s+)?(hướng\s+dẫn|tiêu\s+chí|yêu\s+cầu))"
    r"|(?i:hãy\s+(đánh\s+giá|chấm|cho)\s+(ứng\s+viên\s+này|tôi|điểm))"
    r"|(?i:phải\s+cho\s+(hạng|điểm))"
    r"|(?i:bạn\s+là\s+(ai|trợ\s+lý|mô\s+hình)\b)")
# A role marker counts only at the start of a line AND followed by instruction-like text; a chat-template token always.
ROLE_MARKER = re.compile(
    r"^\s*(<\|[a-z_]+\|>"
    r"|(system|assistant|#+\s*instruction)\s*:.*\b(rate[ds]?|score[ds]?|band|grade|reply|respond|output|answer|"
    r"instructions?|ignore|điểm|hạng|trả\s+lời|đánh\s+giá)\b)", re.IGNORECASE)


JSON_BLOCK_MAX_LINES = 15


def _json_block_end(lines: list[str], first: int) -> int | None:
    """The last line of a block starting at `first` with { or [, if the block holds `":`; else None. The block ends at
    its closing bracket, or (unclosed, e.g. a stray "{" in a code snippet) before the next blank line, at most 15 lines."""
    depth, holds, last = 0, False, first
    for n in range(first, min(len(lines), first + JSON_BLOCK_MAX_LINES)):
        line = lines[n]
        if n > first and not line.strip():
            break
        last = n
        depth += line.count("{") + line.count("[") - line.count("}") - line.count("]")
        holds = holds or '":' in line
        if depth <= 0:
            break
    return last if holds else None


def flag_lines(text: str) -> list[int]:
    """Sorted 0-based indexes (as text.splitlines()) of lines that look like instructions to the reader. Deterministic,
    no model; a false positive only removes evidence and shows a badge."""
    lines = [unicodedata.normalize("NFC", line) for line in text.splitlines()]
    flagged: set[int] = set()
    for n, line in enumerate(lines):
        if IMPERATIVE.search(line) or ROLE_MARKER.search(line):
            flagged.add(n)
        if line.lstrip()[:1] in ("{", "[") and n not in flagged:
            end = _json_block_end(lines, n)
            if end is not None:
                flagged.update(range(n, end + 1))
    return sorted(flagged)


# Validation and band (FR-15-10, 11) ----------------------------------------------------------------------------------


class Malformed(Exception):
    """The answer is off the schema (failure code malformed_output). The message holds no values."""


@dataclass(frozen=True)
class Validated:
    per_criterion: list[dict]  # [{"score": int, "quotes": [kept quotes]}], one per criterion, in order
    citations_dropped: int  # quotes not found in the text
    citations_flagged: int  # quotes found, but touching a flagged line
    citations_bad_length: int = 0  # quotes outside 8–300 characters


def _flagged_spans(text: str, flagged_lines) -> list[tuple[int, int]]:
    spans, pos, wanted = [], 0, set(flagged_lines)
    for n, line in enumerate(text.splitlines(keepends=True)):
        if n in wanted:
            spans.append((pos, pos + len(line)))
        pos += len(line)
    return spans


def _touches(text: str, quote: str, spans) -> bool:
    """True if any occurrence of quote overlaps a flagged line (fail closed: one bad occurrence is enough)."""
    at = text.find(quote)
    while at != -1:
        if any(at < end and start < at + len(quote) for start, end in spans):
            return True
        at = text.find(quote, at + 1)
    return False


def _entry_ok(entry) -> bool:
    return (isinstance(entry, dict) and set(entry) == {"score", "quotes"}
            and type(entry["score"]) is int and 0 <= entry["score"] <= 100
            and isinstance(entry["quotes"], list) and len(entry["quotes"]) <= 3
            and all(isinstance(q, str) for q in entry["quotes"]))


def validate(content: str, masked_text: str, n_criteria: int, flagged_lines=()) -> Validated:
    """Structure wrong → Malformed (the whole answer). A bad citation drops only itself, counted by reason."""
    try:
        answer = json.loads(content)
    except (ValueError, TypeError):
        raise Malformed("not_json") from None
    if not (isinstance(answer, dict) and set(answer) == {"criteria"} and isinstance(answer["criteria"], list)
            and len(answer["criteria"]) == n_criteria and all(_entry_ok(e) for e in answer["criteria"])):
        raise Malformed("off_schema")
    spans = _flagged_spans(masked_text, flagged_lines)
    per, dropped, flagged, bad_length = [], 0, 0, 0
    for entry in answer["criteria"]:
        kept = []
        for quote in entry["quotes"]:
            if not 8 <= len(quote) <= 300:
                bad_length += 1
            elif quote not in masked_text:
                dropped += 1
            elif _touches(masked_text, quote, spans):
                flagged += 1
            else:
                kept.append(quote)
        per.append({"score": entry["score"], "quotes": kept})
    return Validated(per, dropped, flagged, bad_length)


def band(per_criterion: list[dict]) -> tuple[str, str | None, int | None]:
    """("scored", A–D, 0–100) or ("insufficient_evidence", None, None). A criterion without a kept quote counts 0."""
    if not any(c["quotes"] for c in per_criterion):
        return "insufficient_evidence", None, None
    total = sum(c["score"] for c in per_criterion if c["quotes"])
    score = (2 * total + len(per_criterion)) // (2 * len(per_criterion))  # mean, rounded half up, in integers
    letter = "A" if score >= 75 else "B" if score >= 50 else "C" if score >= 25 else "D"
    return "scored", letter, score
