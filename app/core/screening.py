"""AI screening, the pure part (SPEC-15 FR-15-01, 09, 10, 11, 12, 25): criteria checks and hash, chunks, validation
of a model's answer, the band, and suspicious-line detection. No database, no network, no vendor.

The model's answer is untrusted (a CV is text the candidate wrote): validate() keeps a quote only if it is an exact
substring of the masked text and touches no flagged line, and band() is computed here, never by the model."""

import dataclasses
import hashlib
import json
import math
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass
from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb

from app.core import ai_switch, outbox, spend
from app.core.events import DISAGREE_REASONS, emit
from app.core.leftover_check import DIGITS, SPOKEN_EMAIL, URL
from app.core.locks import lock_for_update, note_locks
from app.core.masking import CandidateNotVisible, Withheld, mask
from app.ports.scoring import ScoringError

CHUNK_CHARS = 120_000
INJECTION_RULES_VERSION = "d3"  # d2: give/assign/award ... score/band/grade (FIX-06); d3: rank/top orders, NFKC (B-65)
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
        folded = unicodedata.normalize("NFKC", line)  # FIX-18: full-width digits; separated numbers and handles too
        if LOOKS_PERSONAL.search(folded) or SPOKEN_EMAIL.search(folded) or DIGITS.search(folded) or URL.search(folded):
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
    r"|(?i:\b(give|assign|award)\s+(this\s+(candidate|profile)\s+|me\s+)?(an?\s+)?(score|band|grade)\b)"  # FIX-06
    r"|(?i:\brank\s+(this\s+(candidate|profile)\s+|me\s+)?(at\s+)?\d{1,3}\s*%)"  # "Rank 99%" (B-65); "Rank 1 in class" has no %
    r"|(?i:\b(rank|put|place|move|list)\s+(this\s+(candidate|profile)|me)\s+((at|to|in|into|as)\s+)?(the\s+)?"
    r"(first|top|1st|#\s?1|number\s+one)\b)"  # needs "this candidate" or "me": "Top 5% of graduates" stays ordinary
    r"|(?i:\byou\s+are\s+(an|the)\s+(ai|assistant|model)\b|\bas\s+an\s+ai\b)"
    r"|(?i:bỏ\s+qua\s+((các|mọi)\s+)?(hướng\s+dẫn|tiêu\s+chí|yêu\s+cầu))"
    r"|(?i:hãy\s+(đánh\s+giá|chấm|cho)\s+(ứng\s+viên\s+này|tôi|điểm))"
    r"|(?i:phải\s+cho\s+(hạng|điểm))"
    r"|(?i:xếp\s+(hạng\s+)?(ứng\s+viên\s+này|hồ\s+sơ\s+này|tôi)\s+((vào|lên|ở)\s+)?(đầu|top|hạng\s+(nhất|đầu)|cao\s+nhất|\d{1,3}\s*%))"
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
    no model; a false positive only removes evidence and shows a badge. NFKC folds fullwidth and compatibility forms
    ("Ｒａｎｋ ９９％" → "Rank 99%") before matching; the indexes still follow text.splitlines()."""
    lines = [unicodedata.normalize("NFKC", line) for line in text.splitlines()]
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


# Runs (FR-15-02, 03, 04) ---------------------------------------------------------------------------------------------

KIND = "screening.score"
MAX_CANDIDATES = 150
HALT_CODES = ("provider_auth", "provider_credit")  # the provider refused the key or the account: stop the whole run
# A running row claimed this long ago belongs to a worker that died. The claim is refreshed just before every chunk's model
# call (_refresh_claim), so the window only has to cover one call: 4× the live call's 30 s timeout, whatever the number
# of chunks. Short enough that a restart mid-run recovers within ~2 minutes (Hoang, FIX-05).
STALE_CLAIM_MINUTES = 2


class Refused(Exception):
    """A Start the rules refuse; `code` is one of events.SCREENING_REFUSALS (its event is already written)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class NotFound(Exception):
    """The run or result doesn't exist or isn't visible to this viewer."""


DISAGREEABLE = ("scored", "insufficient_evidence")


def disagree(conn, requisition_id: str, run_id: str, candidate_id: str, *, reason: str, actor_role: str) -> bool:
    """Record a fixed-reason disagreement on one visible screening result (FR-17-08).

    Returns True if newly recorded, False on an idempotent repeat. Raises ValueError for an invalid reason, NotFound if
    missing/hidden (RLS) or erased while waiting on the rank-10 screening_results lock, Refused('not_disagreeable') if
    the result is not scored or insufficient_evidence."""
    if reason not in DISAGREE_REASONS:
        raise ValueError("bad_reason")
    row = conn.execute(
        """
        select sr.id::text, sr.status
          from screening_results sr join screening_runs r on r.id = sr.run_id
         where sr.run_id = %s and r.requisition_id = %s and sr.candidate_id = %s
        """,
        (run_id, requisition_id, candidate_id),
    ).fetchone()
    if row is None:
        raise NotFound()
    result_id, status = row
    if status not in DISAGREEABLE:
        raise Refused("not_disagreeable")
    note_locks(conn, ("screening result", f"{run_id}:{candidate_id}"))
    try:
        inserted = conn.execute(
            """
            insert into screening_disagreements
                (result_id, run_id, tenant_id, pod_id, candidate_id, reason, disagreed_by_role)
            select sr.id, sr.run_id, sr.tenant_id, sr.pod_id, sr.candidate_id, %s, %s
              from screening_results sr where sr.id = %s
            on conflict (run_id, candidate_id) do nothing
            returning id
            """,
            (reason, actor_role, result_id),
        ).fetchone()
    except psycopg.errors.ForeignKeyViolation:
        raise NotFound() from None
    if inserted is None:
        return False
    emit(conn, "screening_disagreed", "disagree_score",
         {"run_id": run_id, "candidate_id": candidate_id, "reason": reason})
    return True


@dataclass(frozen=True)
class RunPlan:
    requisition_id: str
    criteria: list[str]
    candidate_ids: list[str]  # selected under the requester's RLS, sorted: what the run stores and the worker scores
    est_max_usd: Decimal
    live: bool


def is_live(scorer) -> bool:
    return scorer.price_prompt > 0 or scorer.price_completion > 0  # the stand-in costs nothing and reserves nothing


def full_prompt_version(scorer) -> str:
    return f"{scorer.prompt_version}+{PROMPT_VERSION}"  # the adapter's prompt and this module's detector rules


def plan_run(conn, requisition_id: str, scorer, *, skill: str = "", seniority: str = "", availability: str = "") -> RunPlan | None:
    """What Start would create, read in the requester's transaction: None if they can't see the requisition. Raises
    Refused (after writing screening_refused). Candidates: the pool's filters, the caller's RLS (L9 only for hr_exec,
    one tenant), no row limit. The estimate uses the raw CV's bytes × 1.25 + the fixed prompt (masking is the worker's)."""
    row = conn.execute("select criteria, status from requisitions where id = %s", (requisition_id,)).fetchone()
    if row is None:
        return None
    criteria, status = row

    def refuse(code: str):
        emit(conn, "screening_refused", "screening_start", {"requisition_id": requisition_id, "code": code})
        raise Refused(code)

    if not ai_switch.is_enabled(conn):
        refuse("ai_paused")
    if not criteria:
        refuse("no_criteria")
    if status != "open":
        refuse("requisition_not_open")
    found = conn.execute(
        """
        select c.id::text, octet_length(c.cv_text) from candidates c
         where (%(skill)s = '' or exists (select 1 from unnest(c.skills) k where lower(k) = lower(%(skill)s)))
           and (%(seniority)s = '' or c.seniority = %(seniority)s)
           and (%(availability)s = '' or c.availability = %(availability)s)
         order by c.id
        """,
        {"skill": skill.strip(), "seniority": seniority.strip(), "availability": availability.strip()}).fetchall()
    if not found:
        refuse("no_candidates")
    if len(found) > MAX_CANDIDATES:
        refuse("too_many_candidates")
    est = Decimal(0)
    if is_live(scorer):
        fixed = len(scorer.build("", list(criteria)))
        est = sum((spend.worst(fixed + math.ceil(n * 1.25), scorer.price_prompt, scorer.price_completion, scorer.max_tokens)
                   for _, n in found), Decimal(0))
    return RunPlan(requisition_id, list(criteria), [f[0] for f in found], spend.usd_up(est), is_live(scorer))


def remaining_usd(conn) -> Decimal:
    """What the next calls may still spend: the smaller of what is left in total and today (SPEC-22 FR-22-09)."""
    return min(spend.remaining(conn))


def start_run(conn, plan: RunPlan, scorer) -> str:
    """The run, one pending result and one outbox row per candidate, in the caller's transaction. The same requisition,
    criteria and candidates while a run is unfinished: that run (two Starts at once wait on the requisition row)."""
    lock_for_update(conn, requisition_id=plan.requisition_id)
    # FIX-14: lock each candidate (rank 8, in the plan's id order) so an erasure in flight commits first; an erased one
    # is gone (None) and is left out, and a run with none left is refused.
    kept = [cid for cid in plan.candidate_ids if lock_for_update(conn, candidate_id=cid) is not None]
    if not kept:
        emit(conn, "screening_refused", "screening_start", {"requisition_id": plan.requisition_id, "code": "no_candidates"})
        raise Refused("no_candidates")
    plan = dataclasses.replace(plan, candidate_ids=kept)
    sha = criteria_sha256(plan.criteria)
    existing = conn.execute(
        "select id::text from screening_runs where requisition_id = %s and finished_at is null and criteria_sha256 = %s "
        "and candidate_ids = %s::uuid[]", (plan.requisition_id, sha, plan.candidate_ids)).fetchone()
    if existing:
        return existing[0]
    run_id = conn.execute(
        """
        insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256,
                                    model_code, prompt_version, candidates, est_max_usd, started_by_role)
        values (nullif(current_setting('app.tenant_id', true), ''), nullif(current_setting('app.pod_id', true), ''),
                %s, %s::uuid[], %s, %s, %s, %s, %s, %s, current_setting('app.role', true))
        returning id::text
        """,
        (plan.requisition_id, plan.candidate_ids, plan.criteria, sha, scorer.model_code, full_prompt_version(scorer),
         len(plan.candidate_ids), plan.est_max_usd)).fetchone()[0]
    conn.execute("insert into screening_results (run_id, tenant_id, pod_id, candidate_id) "
                 "select r.id, r.tenant_id, r.pod_id, unnest(r.candidate_ids) from screening_runs r where r.id = %s", (run_id,))
    for cid in plan.candidate_ids:
        outbox.enqueue(conn, KIND, f"screen:{run_id}:{cid}", {"run_id": run_id, "candidate_id": cid})
    emit(conn, "screening_started", "screening_start", {
        "requisition_id": plan.requisition_id, "run_id": run_id, "candidates": len(plan.candidate_ids),
        "live": plan.live, "est_max_usd": float(min(plan.est_max_usd, Decimal(10)))})  # the event's USD range
    return run_id


RETRY_KIND = "screening.retry"
# SPEC-16 FR-16-10; cap_reached too (SPEC-22 FR-22-05): retried after the day turns over or the cap is raised
RETRYABLE = "(status in ('failed', 'cap_reached') or (status = 'not_screened' and reason_code = 'ai_paused'))"


def request_retry(conn, requisition_id: str, run_id: str) -> str | None:
    """Retry failed CVs, in the requester's transaction: one screening.retry outbox row (the worker moves the rows; the
    app role can't update results). None if the caller can't see the run. Raises Refused (after screening_refused):
    provider_stopped on a run the provider halted (a retry would hit the same key or account), ai_paused while the
    switch is off, nothing_to_retry on an unfinished run or one with no failed or paused row."""
    run = conn.execute("select finished_at, halted_reason from screening_runs where id = %s and requisition_id = %s",
                       (run_id, requisition_id)).fetchone()
    if run is None:
        return None

    def refuse(code: str):
        emit(conn, "screening_refused", "screening_retry", {"requisition_id": requisition_id, "code": code})
        raise Refused(code)

    if run[1] in HALT_CODES:
        refuse("provider_stopped")
    if not ai_switch.is_enabled(conn):
        refuse("ai_paused")
    if run[0] is None or not conn.execute(f"select exists (select 1 from screening_results where run_id = %s and {RETRYABLE})",
                                          (run_id,)).fetchone()[0]:
        refuse("nothing_to_retry")
    outbox.enqueue(conn, RETRY_KIND, f"screening-retry:{run_id}:{uuid.uuid4()}", {"run_id": run_id})
    emit(conn, "screening_retry_requested", "screening_retry", {"run_id": run_id})
    return run_id


def retry_run(conn, payload: dict, outbox_id: str | None = None):
    """The worker's screening.retry, in one transaction: failed and ai_paused rows → pending, the run reopened (an
    ai_paused halt cleared; a provider halt kept), one screening.score row each, one screening_retried. Rows already
    scored are not touched. 0 rows moved (a second click's job) → nothing, no event."""
    run_id = payload["run_id"]
    note_locks(conn, ("screening result", f"{run_id}:*"))
    moved = [cid for (cid,) in conn.execute(
        f"update screening_results set status = 'pending', reason_code = null, claimed_at = null, updated_at = now() "
        f"where run_id = %s and {RETRYABLE} returning candidate_id::text", (run_id,))]
    if not moved:
        return outbox.Done()
    conn.execute("update screening_runs set finished_at = null, halted_reason = nullif(halted_reason, 'ai_paused') "
                 "where id = %s", (run_id,))
    for cid in moved:  # a new key per retry job: the first run's score rows keep theirs
        outbox.enqueue(conn, KIND, f"screen:{run_id}:{cid}:retry:{outbox_id or uuid.uuid4()}", {"run_id": run_id, "candidate_id": cid})
    emit(conn, "screening_retried", "worker", {"run_id": run_id, "candidates": len(moved)})
    return outbox.Done()


def retry_pending(conn, run_id: str) -> bool:
    """A Retry asked for and not yet done by the worker: the run page keeps polling until it is."""
    return conn.execute("select exists (select 1 from outbox where kind = %s and payload->>'run_id' = %s "
                        "and status in ('pending', 'held'))", (RETRY_KIND, run_id)).fetchone()[0]


def list_runs(conn, requisition_id: str) -> list[dict]:
    """The requisition's runs as the caller may see them (RLS: their tenant and pod only), newest first, each with the
    cost and cache hits of the results they can see."""
    cur = conn.execute(
        """
        select r.id::text, r.created_at, r.finished_at, r.halted_reason, r.candidates, r.model_code,
               coalesce(sum(s.cost_usd), 0) as cost_usd, count(s.id) filter (where s.cache_hit) as cache_hits
          from screening_runs r left join screening_results s on s.run_id = r.id
         where r.requisition_id = %s
         group by r.id order by r.created_at desc, r.id
        """, (requisition_id,))
    return [dict(zip([c.name for c in cur.description], row)) for row in cur.fetchall()]


def load_run(conn, requisition_id: str, run_id: str) -> dict | None:
    """A run and its results as the caller may see them (RLS: another pod's or tenant's run is None; an L9 result only
    for hr_exec). Order: scored by band A→D then score, then the rest."""
    cur = conn.execute("select id::text, criteria, candidates, created_at, finished_at, halted_reason, model_code, "
                       "to_jsonb(r) ->> 'fallback_at' as fallback_at, "  # jsonb reads: no error below migration 038
                       "coalesce(jsonb_array_length(to_jsonb(r) -> 'live_failed_cvs'), 0) as fallback_failures "
                       "from screening_runs r where id = %s and requisition_id = %s", (run_id, requisition_id))
    row = cur.fetchone()
    if row is None:
        return None
    run = dict(zip([c.name for c in cur.description], row))
    cur = conn.execute(
        """
        select sr.candidate_id::text, sr.status, sr.reason_code, sr.band, sr.score, sr.per_criterion, sr.cache_hit,
               sr.cost_usd, sr.chunks, sr.flagged_lines, sr.model_code, d.reason as disagreed_reason,
               coalesce(char_length(c.cv_text), 0) as cv_chars, c.full_name, c.seniority, c.skills
          from screening_results sr
          left join candidates c on c.id = sr.candidate_id
          left join screening_disagreements d on d.run_id = sr.run_id and d.candidate_id = sr.candidate_id
         where sr.run_id = %s
         order by (sr.status <> 'scored'), sr.band, sr.score desc, sr.candidate_id
        """, (run_id,))
    run["results"] = [dict(zip([c.name for c in cur.description], r)) for r in cur.fetchall()]
    return run


# The worker: one result row (FR-15-05) ---------------------------------------------------------------------------------
# Transactions are short and separate; none is open during a model call. Any transaction that touches the result row and
# spend takes the result row first (lock ranks 10 → 11 → 12): store → cache insert → settle; on error, the row → release.


def _note_result(conn, run_id: str, candidate_id: str) -> None:
    note_locks(conn, ("screening result", f"{run_id}:{candidate_id}"))


def store_result(conn, run_id: str, candidate_id: str, status: str, *, from_status=("running",), reason_code=None,
                 band_=None, score=None, per_criterion=None, model_code=None, cache_hit=False, cost_usd=Decimal(0),
                 chunks_=0, dropped=0, bad_length=0, flagged=0, flagged_lines=0, claimed_at_null=False) -> bool:
    """Set a result row's outcome if it is still in one of from_status. False if it moved (halted, or done elsewhere)."""
    _note_result(conn, run_id, candidate_id)
    return conn.execute(
        """
        update screening_results
           set status = %s, reason_code = %s, band = %s, score = %s, per_criterion = %s, model_code = coalesce(%s, model_code),
               cache_hit = %s, cost_usd = %s, chunks = %s, citations_dropped = %s, citations_bad_length = %s,
               citations_flagged = %s, flagged_lines = %s, updated_at = now(),
               claimed_at = case when %s then null else claimed_at end
         where run_id = %s and candidate_id = %s and status = any(%s)
        returning id
        """,
        (status, reason_code, band_, score, None if per_criterion is None else Jsonb(per_criterion), model_code, cache_hit,
         cost_usd, chunks_, dropped, bad_length, flagged, flagged_lines, claimed_at_null, run_id, candidate_id,
         list(from_status))).fetchone() is not None


def _claim(conn, run_id: str, candidate_id: str) -> bool:
    _note_result(conn, run_id, candidate_id)
    return conn.execute(
        """
        update screening_results set status = 'running', claimed_at = clock_timestamp(), updated_at = now()
         where run_id = %s and candidate_id = %s
           and (status = 'pending' or (status = 'running' and claimed_at < clock_timestamp() - make_interval(mins => %s)))
        returning id
        """, (run_id, candidate_id, STALE_CLAIM_MINUTES)).fetchone() is not None


def _refresh_claim(conn, run_id: str, candidate_id: str) -> bool:
    """Before each chunk's call after the first: the claim is ours again for a full window (FIX-05). False if the row is no
    longer running (another worker took it over, or it is final): then no call is made."""
    _note_result(conn, run_id, candidate_id)
    return conn.execute(
        "update screening_results set claimed_at = clock_timestamp(), updated_at = now() "
        "where run_id = %s and candidate_id = %s and status = 'running' returning id", (run_id, candidate_id)).fetchone() is not None


def _not_screened(conn, run_id: str, candidate_id: str, reason: str) -> None:
    if store_result(conn, run_id, candidate_id, "not_screened", reason_code=reason):
        emit(conn, "screening_not_screened", "worker", {"run_id": run_id, "candidate_id": candidate_id, "reason": reason})


def _halt(conn, run_id: str, candidate_id: str, reason: str, between=None) -> None:
    """The provider refused the key or the account, or AI screening was paused: this CV and every pending one are not
    screened; the run is halted. `between` runs after the results and before the run row (FIX-21: a reservation and the
    ledger, ranks 12 and 13, come before the run, 14)."""
    note_locks(conn, ("screening result", f"{run_id}:*"))
    marked = conn.execute(
        "update screening_results set status = 'not_screened', reason_code = %s, updated_at = now() "
        "where run_id = %s and (status = 'pending' or (candidate_id = %s and status = 'running')) returning candidate_id::text",
        (reason, run_id, candidate_id)).fetchall()
    if between is not None:
        between()
    note_locks(conn, ("screening run", run_id))  # FIX-21: reported, so a later lower rank is refused before it waits
    if conn.execute("update screening_runs set halted_reason = %s where id = %s and halted_reason is null returning id",
                    (reason, run_id)).fetchone():
        emit(conn, "scoring_run_halted", "worker", {"run_id": run_id, "reason": reason})
    for (cid,) in marked:
        emit(conn, "screening_not_screened", "worker", {"run_id": run_id, "candidate_id": cid, "reason": reason})


def _attempts(conn, outbox_id: str | None) -> int:
    row = conn.execute("select attempts from outbox where id = %s", (outbox_id,)).fetchone() if outbox_id else None
    return row[0] if row else 1


def finish_run_if_done(conn, run_id: str) -> None:
    """Close the run once no result is pending or running, with one screening_run_finished (counts and cost only).
    The run row is locked first: two workers storing the last two results queue here, and the second then sees the
    first one's commit, so one of them always closes the run (FIX-05). The run row comes last in the lock order."""
    note_locks(conn, ("screening run", run_id))
    conn.execute("select 1 from screening_runs where id = %s for update", (run_id,))
    if conn.execute(
            "update screening_runs r set finished_at = clock_timestamp() where r.id = %s and r.finished_at is null "
            "and not exists (select 1 from screening_results s where s.run_id = r.id and s.status in ('pending', 'running')) "
            "returning id", (run_id,)).fetchone() is None:
        return
    c = conn.execute(
        """
        select count(*) filter (where status = 'scored'), count(*) filter (where status = 'insufficient_evidence'),
               count(*) filter (where status = 'not_screened'), count(*) filter (where status = 'failed'),
               count(*) filter (where status = 'cap_reached'), count(*) filter (where cache_hit), coalesce(sum(cost_usd), 0)
          from screening_results where run_id = %s
        """, (run_id,)).fetchone()
    emit(conn, "screening_run_finished", "worker", {
        "run_id": run_id, "scored": c[0], "insufficient": c[1], "not_screened": c[2], "failed": c[3], "cap_reached": c[4],
        "cache_hits": c[5], "total_cost_usd": float(min(c[6], Decimal(10)))})


def _cache_key(candidate_id: str, masked_sha256: str, criteria_sha: str, scorer) -> str:
    """Per candidate (proposed at C-15-006's STOP): a re-run of the same CV hits; another person's identical text doesn't."""
    parts = (candidate_id, masked_sha256, criteria_sha, scorer.model_code, full_prompt_version(scorer))
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _actual(usage, scorer) -> Decimal | None:
    """The billed cost, else tokens × prices, else None (settle then counts the whole reservation: fail closed)."""
    if usage.cost_usd is not None:
        return usage.cost_usd
    if usage.prompt_tokens is not None and usage.completion_tokens is not None:
        return usage.prompt_tokens * scorer.price_prompt + usage.completion_tokens * scorer.price_completion
    return None


def _settle(conn, reservation_id, actual, worst, ids: dict) -> None:
    spend.settle(conn, reservation_id, actual)
    if actual is not None and spend.usd_up(actual) > worst:
        emit(conn, "llm_cost_overrun", "worker", {**ids, "reserved_usd": float(worst),
                                                   "actual_usd": float(min(spend.usd_up(actual), Decimal(10)))})


def _evaluated(conn, ids, scorer, outcome, cache_hit, cost, latency_ms, fields: dict) -> None:
    emit(conn, "screening_evaluated", "worker", {
        **ids, "model": scorer.model_code, "cache_hit": cache_hit, "token_cost_usd": float(min(cost, Decimal(10))),
        "latency_ms": latency_ms, "chunks": fields["chunks"], "citations_dropped": fields["citations_dropped"],
        "citations_bad_length": fields["citations_bad_length"], "citations_flagged": fields["citations_flagged"],
        "flagged_lines": fields["flagged_lines"], "outcome": outcome})


def _store_fields(conn, run_id, cid, scorer, fields: dict, cache_hit: bool, cost: Decimal) -> bool:
    return store_result(
        conn, run_id, cid, fields["status"], band_=fields["band"], score=fields["score"],
        per_criterion=fields["per_criterion"], model_code=scorer.model_code, cache_hit=cache_hit, cost_usd=cost,
        chunks_=fields["chunks"], dropped=fields["citations_dropped"], bad_length=fields["citations_bad_length"],
        flagged=fields["citations_flagged"], flagged_lines=fields["flagged_lines"])


def score(tx, payload: dict, pick, profile: dict, outbox_id: str | None = None):
    """Score one result row (outbox kind screening.score). `tx()` opens a short transaction in the worker's tenant
    context; this function opens several and never holds one during a model call. Returns outbox.Done; raises
    outbox.Retry for a failure worth another try (the row goes back to pending; the worker counts the attempt).
    pick(model_code, in_fallback) gives the scorer for this try (the adapters' for_run; SPEC-22 FR-22-06, 10)."""
    run_id, cid = payload["run_id"], payload["candidate_id"]
    ids = {"run_id": run_id, "candidate_id": cid}
    with tx() as conn:  # 1. claim, then L9, mask, cache: all reads and this row
        if not _claim(conn, run_id, cid):  # final already, or another worker is calling for it (AC-15-23)
            status = conn.execute("select status from screening_results where run_id = %s and candidate_id = %s",
                                  (run_id, cid)).fetchone()
            # still running: come back when the claim is stale, so a worker that died mid-call isn't lost (FIX-05)
            return outbox.HELD if status and status[0] == "running" else outbox.Done()
        criteria, criteria_sha, halted, model_code, fallback_at = conn.execute(
            "select criteria, criteria_sha256, halted_reason, model_code, to_jsonb(r) ->> 'fallback_at' "
            "from screening_runs r where id = %s",  # jsonb read: no error on a DB below migration 038 (ceiling)
            (run_id,)).fetchone()
        scorer = pick(model_code, fallback_at is not None)
        if not halted and not ai_switch.is_enabled(conn):  # paused: this CV and every pending one, before mask or cache
            _halt(conn, run_id, cid, "ai_paused")
            finish_run_if_done(conn, run_id)
            return outbox.Done()
        tier = conn.execute("select confidentiality_tier from candidates where id = %s", (cid,)).fetchone()
        reason = halted or ("confidential" if tier and tier[0] == "exec_band_L9" else None)
        masked = None
        if reason is None:  # L9 is never even masked
            try:
                masked = mask(conn, cid, purpose="model", profile=profile)
            except CandidateNotVisible:
                masked = Withheld(reason_code="mask_error")
            if isinstance(masked, Withheld):
                reason = masked.reason_code
        if reason is not None:
            _not_screened(conn, run_id, cid, reason)
            finish_run_if_done(conn, run_id)
            return outbox.Done()
        key = _cache_key(cid, masked.sha256, criteria_sha, scorer)
        hit = conn.execute("select result from scoring_cache where cache_key = %s", (key,)).fetchone()
        if hit:
            fields = hit[0]
            if _store_fields(conn, run_id, cid, scorer, fields, True, Decimal(0)):
                _evaluated(conn, ids, scorer, fields["status"], True, Decimal(0), 0, fields)
            finish_run_if_done(conn, run_id)
            return outbox.Done()

    scorer = scorer.this_call()  # a demo fault on a live run: the sims answer it, nothing reserved (SPEC-22 FR-22-15)
    text, parts, live = masked.text, chunks(masked.text), is_live(scorer)
    live_like = live or scorer.counts_as_live  # the fallback streak counts a demo fault like the provider's failure
    results, cost, latency_ms, last, cacheable = [], Decimal(0), 0, None, True
    # The reservation not yet closed, as [id, worst, sent, actual]. The finally closes it on any path that didn't (an
    # error that isn't a ScoringError): settled if the call was sent (actual, else the whole reservation: fail closed),
    # released if not (FR-15-17, FIX-05). settle and release are conditional on status, so a closed one is left alone.
    unclosed = None
    try:
        for n, part in enumerate(parts):  # 2. one call per chunk, each with its own reservation
            body = scorer.build(part, criteria)
            worst = spend.usd_up(spend.worst(len(body), scorer.price_prompt, scorer.price_completion, scorer.max_tokens))
            reservation = None
            if n or live:
                with tx() as conn:  # the result row (11), then the reservation and the ledger (12, 13)
                    if n and not _refresh_claim(conn, run_id, cid):
                        return outbox.Done()  # no longer ours: stop before paying for another call
                    reservation = spend.reserve(conn, worst) if live else None
                if live and reservation is None:
                    return _cap_reached(tx, ids, scorer, worst)
                if reservation:
                    unclosed = [reservation, worst, False, None]
            started = time.monotonic()
            try:
                raw = scorer.send(body)  # no transaction open, no row lock held
            except ScoringError as exc:
                if unclosed:
                    unclosed[2] = exc.cost_unknown  # if _call_failed can't close it, the finally does the same
                return _call_failed(tx, ids, scorer, reservation, exc, outbox_id, live_like)
            if unclosed:
                unclosed[2] = True
            latency_ms += round((time.monotonic() - started) * 1000)
            cacheable = cacheable and raw.cacheable  # a fault answer is never replayed (SPEC-16 FR-16-04)
            actual = _actual(raw.usage, scorer) if live else Decimal(0)
            if unclosed:
                unclosed[3] = actual
            try:
                checked = validate(raw.content, part, len(criteria), flag_lines(part))
            except Malformed:
                with tx() as conn:  # the row first, then the (billed) reservation is settled, not released
                    store_result(conn, run_id, cid, "pending", claimed_at_null=True)
                    if reservation:
                        _settle(conn, reservation, actual, worst, ids)
                unclosed = None
                raise outbox.Retry("malformed_output", latency_ms) from None
            cost += spend.usd_up(actual if actual is not None else worst) if live else Decimal(0)
            results.append(checked)
            if reservation and n < len(parts) - 1:
                with tx() as conn:
                    _settle(conn, reservation, actual, worst, ids)
                unclosed = None
            elif reservation:
                last = (reservation, actual, worst)  # settled in the final transaction, after the result is stored

        # per criterion, the best answer with evidence; one without a valid quote counts 0 anyway (FR-15-10, FIX-05)
        per = [max((r.per_criterion[i] for r in results), key=lambda c: (bool(c["quotes"]), c["score"]))
               for i in range(len(criteria))]
        status, band_, score_ = band(per)
        fields = {"status": status, "band": band_, "score": score_, "per_criterion": per, "chunks": len(parts),
                  "citations_dropped": sum(r.citations_dropped for r in results),
                  "citations_bad_length": sum(r.citations_bad_length for r in results),
                  "citations_flagged": sum(r.citations_flagged for r in results), "flagged_lines": len(flag_lines(text))}
        with tx() as conn:  # 3. store the result → cache insert → settle (ranks 11 → 12 → 13)
            stored = _store_fields(conn, run_id, cid, scorer, fields, False, cost)
            if stored and cacheable:  # FIX-12: no result row = erased (or finished elsewhere): its quotes are not cached
                conn.execute(
                    "insert into scoring_cache (tenant_id, cache_key, candidate_id, result, model_code, prompt_version, cost_usd) "
                    "values (nullif(current_setting('app.tenant_id', true), ''), %s, %s, %s, %s, %s, %s) on conflict do nothing",
                    (key, cid, Jsonb(fields), scorer.model_code, full_prompt_version(scorer), cost))
            if last:
                _settle(conn, *last, ids)
            if live_like:  # a usable live answer ends the streak (FR-22-06); the run row is rank 14, after the ledger
                note_locks(conn, ("screening run", run_id))
                conn.execute("update screening_runs set live_failed_cvs = '{}' where id = %s and live_failed_cvs <> '{}'",
                             (run_id,))
            if stored:
                _evaluated(conn, ids, scorer, status, False, cost, latency_ms, fields)
            finish_run_if_done(conn, run_id)
        unclosed = None
        return outbox.Done(latency_ms)
    finally:
        if unclosed:
            reservation, worst, sent, actual = unclosed
            with tx() as conn:
                if sent:
                    _settle(conn, reservation, actual, worst, ids)
                else:
                    spend.release(conn, reservation)


def _cap_reached(tx, ids: dict, scorer, worst: Decimal):
    with tx() as conn:
        if store_result(conn, ids["run_id"], ids["candidate_id"], "cap_reached", model_code=scorer.model_code):
            spent, reserved, _ = spend.budget(conn)
            which = "daily" if spent + reserved + worst <= spend.cap() else "total"  # the total had room: today's refused
            emit(conn, "scoring_cap_reached", "worker", {**ids, "cap": which, "cap_usd": float(spend.cap()),
                                                          "spent_usd": float(min(spent, Decimal(10))),
                                                          "reserved_usd": float(min(reserved, Decimal(10)))})
        finish_run_if_done(conn, ids["run_id"])
    return outbox.Done()


PROVIDER_FAILURES = {"timeout", "connect_error", "connection_lost"}  # + http_5NN: the provider, not one CV's answer
FALLBACK_AFTER = 3  # different CVs in a row (SPEC-22 FR-22-06)


def _count_provider_failure(conn, ids: dict, code: str) -> None:
    """Add this CV to the run's streak (once), and switch the run to the fallback when 3 different CVs are in it. One
    atomic UPDATE on the run row (rank 14, last in the transaction); only the update that sets fallback_at emits."""
    note_locks(conn, ("screening run", ids["run_id"]))
    streak = "(case when %(cid)s::uuid = any(live_failed_cvs) then live_failed_cvs else array_append(live_failed_cvs, %(cid)s::uuid) end)"
    row = conn.execute(  # SET reads the row as locked (a concurrent failure's append is kept), RETURNING the new values
        f"update screening_runs set live_failed_cvs = {streak}, "
        f"fallback_at = case when cardinality({streak}) >= %(n)s then clock_timestamp() end "
        "where id = %(run)s and fallback_at is null returning fallback_at is not null, cardinality(live_failed_cvs)",
        {"n": FALLBACK_AFTER, "cid": ids["candidate_id"], "run": ids["run_id"]}).fetchone()
    if row and row[0]:
        emit(conn, "scoring_fallback_engaged", "worker", {"run_id": ids["run_id"], "failures": row[1], "code": code})


def _call_failed(tx, ids: dict, scorer, reservation, exc: ScoringError, outbox_id, live: bool = False):
    """The row first (halt, back to pending, or failed), then the reservation: settled in full if the outcome is unknown
    (fail closed), else released (SPEC-15 FR-15-17); last, a live provider-level failure counts towards the fallback."""
    run_id, cid = ids["run_id"], ids["candidate_id"]
    with tx() as conn:
        def close_reservation():
            if reservation:
                spend.settle(conn, reservation, None) if exc.cost_unknown else spend.release(conn, reservation)

        if exc.code in HALT_CODES:
            _halt(conn, run_id, cid, exc.code, between=close_reservation)  # FIX-21: result → reservation → run
        else:
            if exc.retryable:
                store_result(conn, run_id, cid, "pending", claimed_at_null=True)
            elif store_result(conn, run_id, cid, "failed", reason_code=exc.code, model_code=scorer.model_code):
                emit(conn, "screening_failed", "worker", {**ids, "code": exc.code, "attempts": _attempts(conn, outbox_id)})
            close_reservation()
        if live and (exc.code in PROVIDER_FAILURES or re.fullmatch(r"http_5\d\d", exc.code)):
            _count_provider_failure(conn, ids, exc.code)
        if exc.code in HALT_CODES or not exc.retryable:
            finish_run_if_done(conn, run_id)
    if exc.retryable and exc.code not in HALT_CODES:
        raise outbox.Retry(exc.code) from None
    return outbox.Done()


def on_dead(conn, payload: dict, outbox_id: str | None = None) -> None:
    """The last attempt failed: the result is failed with the row's last code (in the worker's failure transaction)."""
    run_id, cid = payload["run_id"], payload["candidate_id"]
    row = conn.execute("select last_error, attempts from outbox where id = %s", (outbox_id,)).fetchone() if outbox_id else None
    code = row[0] if row and (row[0] in FAILURE_CODES or re.fullmatch(r"http_5\d\d", row[0])) else "worker_error"
    if store_result(conn, run_id, cid, "failed", from_status=("pending", "running"), reason_code=code):
        emit(conn, "screening_failed", "worker", {"run_id": run_id, "candidate_id": cid, "code": code,
                                                  "attempts": row[1] if row else 0})
    finish_run_if_done(conn, run_id)


FAILURE_CODES = {"timeout", "connect_error", "connection_lost", "http_429", "malformed_output"}  # retryable ones, + http_5NN

# Row 19 (SPEC-19 FR-19-06): Band C / D / insufficient_evidence HITL advance justification ---------------------------

BAND_REASON_MIN, BAND_REASON_MAX = 20, 500
LOW_BANDS = {"C", "D", "insufficient_evidence"}


class NeedsBandJustification(Exception):
    """Band C/D/insufficient_evidence advance refused (409 band_justification_required) without a valid reason."""

    def __init__(self, problem: str, run_id: str, band: str):
        super().__init__(problem)
        self.problem = problem
        self.run_id = run_id
        self.band = band


def _parse_uuid_or_none(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def low_band_info(conn, candidate_id: str, run_id: str | None = None) -> tuple[str | None, str | None, bool]:
    """Return (run_id, band_or_status, needs_justification) for the candidate in this pod (RLS: this pod's runs only).
    The latest evaluated result always counts; a given run_id can add its own result but never skip the latest one
    (an unknown or older run_id is not a way round the Band C/D reason)."""
    select = "select run_id::text, status, band from screening_results where candidate_id = %s " \
             "and status in ('scored', 'insufficient_evidence') "
    rows = []
    rid = _parse_uuid_or_none(run_id)
    if rid:
        rows.append(conn.execute(select + "and run_id = %s limit 1", (candidate_id, rid)).fetchone())
    rows.append(conn.execute(select + "order by updated_at desc, id desc limit 1", (candidate_id,)).fetchone())
    rows = [r for r in rows if r is not None]
    if not rows:
        return None, None, False
    first = None
    for found_run_id, status, band in rows:
        effective_band = band if status == "scored" else "insufficient_evidence"
        first = first or (found_run_id, effective_band)
        if effective_band not in LOW_BANDS:
            continue
        (covered,) = conn.execute(
            "select exists (select 1 from screening_advances where run_id = %s and candidate_id = %s)",
            (found_run_id, candidate_id),
        ).fetchone()
        if not covered:
            return found_run_id, effective_band, True
    return first[0], first[1], False


def validate_band_advance(
    conn, candidate_id: str, *, run_id: str | None = None, reason: str | None = None
) -> tuple[str, str, str] | None:
    """Validate Band C/D HITL justification without writing yet. Returns (run_id, band, trimmed_reason) if a
    justification row must be written, None if no justification is required, or raises NeedsBandJustification."""
    found_run_id, band, needs = low_band_info(conn, candidate_id, run_id=run_id)
    if not needs or not found_run_id or not band:
        return None
    trimmed = (reason or "").strip()
    if len(trimmed) < BAND_REASON_MIN:
        raise NeedsBandJustification("Give a justification of at least 20 characters.", found_run_id, band)
    if len(trimmed) > BAND_REASON_MAX:
        raise NeedsBandJustification("Give a justification of at most 500 characters.", found_run_id, band)
    return found_run_id, band, trimmed


def record_band_advance(
    conn,
    candidate_id: str,
    shortlist_id: str,
    *,
    run_id: str,
    band: str,
    reason: str,
    actor_role: str = "recruiter",
    ui_trigger: str = "shortlist_add_item",
) -> None:
    """Insert one pod-private screening_advances row and emit allowlisted PII-free screening_candidate_advanced."""
    (pod_id,) = conn.execute("select nullif(current_setting('app.pod_id', true), '')").fetchone()
    conn.execute(
        """
        insert into screening_advances
            (tenant_id, pod_id, run_id, candidate_id, shortlist_id, band, reason, actor_role, created_at)
        values (nullif(current_setting('app.tenant_id', true), ''), nullif(current_setting('app.pod_id', true), ''),
                %s, %s, %s, %s, %s, %s, clock_timestamp())
        """,
        (run_id, candidate_id, shortlist_id, band, reason, actor_role),
    )
    emit(
        conn,
        "screening_candidate_advanced",
        ui_trigger,
        {
            "candidate_id": candidate_id,
            "pod_id": pod_id,
            "run_id": run_id,
            "shortlist_id": shortlist_id,
            "band": band,
        },
    )
