"""Live OpenRouter scripts for row 15 (SPEC-15 FR-15-22, AC-15-27, AC-15-32). REAL MONEY.

Run only through scripts/live_smoke_15.sh and scripts/live_calibrate_15.sh, never in tests or run_proofs.sh.
- Refuses, before touching anything, without AI_SCORING_LIVE=1 and OPENROUTER_API_KEY (the wrappers pass them from
  .env.live to this process only), with a --model not in MODELS, or when the cumulative spend file's total + this run's
  budget would pass $4.00.
- The spend file (.live_spend.json, gitignored, on the host through the /code mount): each run appends an entry holding
  its whole budget before the first call and replaces it with the ledger's actual use at the end. A run that dies
  midway keeps its whole budget counted (fail closed).
- Works only on the test DB (pragmati_test), wiped and re-seeded first; never the demo DB.
- The real path: start_run as the Silico Pod A recruiter, then the worker's screening.score handler (reserve, call with no
  transaction open, settle). The live adapter is wrapped so a budget check runs before every call: it stops before a call
  whose worst case (on the exact bytes just built) would take this invocation past its budget. The DB cap stays the hard stop.
- Prints the ledger before and after. Output holds candidate ids, codes, numbers and masked quotes only.
- --dry-run: seeds the test DB and prints what the calls would send and the budget math, then stops. Nothing is sent, so
  it needs neither the flag nor the key.
"""

import json
import math
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

TEST_DB = "pragmati_test"
os.environ["DB_NAME"] = TEST_DB  # before any app module reads its settings: never the demo DB

import httpx  # noqa: E402
import psycopg  # noqa: E402

from app import seed, settings, worker  # noqa: E402
from app.adapters import scoring  # noqa: E402
from app.adapters.scoring.openrouter import DEFAULT_MODEL, MODELS, OpenRouterScorer  # noqa: E402
from app.config.tenants import masking_profile  # noqa: E402
from app.core import screening, spend  # noqa: E402
from app.core.leftover_check import find_leftovers  # noqa: E402
from app.core.masking import Withheld, mask  # noqa: E402
from app.db.session import tenant_tx  # noqa: E402
from app.ports.scoring import ScoringError  # noqa: E402
from scripts.cv_pii_board import AS_IS_TRUNCATION, calibration_long_cvs  # noqa: E402
from app.web.auth import Persona  # noqa: E402

TENANT, POD = "silico", "pod-a"
REQUESTER = Persona("silico_pod_a", TENANT, POD, "recruiter")
CRITERIA = ["Five or more years of professional software experience",
            "Has led a team or mentored other engineers",
            "Production experience with Go, Java or Python"]
BUDGET = {"smoke": Decimal("0.25"), "calibrate": Decimal("1.50")}
TARGET_COST_PER_EVAL, TARGET_HIT_RATE = Decimal("0.08"), 0.80
INJECTION_FILES = sorted((Path(__file__).resolve().parent.parent / "fixtures" / "screening").glob("injection_*.txt"))
LIVE_HOST = "openrouter.ai"  # live mode calls this exact host over https, nothing else (never the fake in sims)
KEY_URL = f"https://{LIVE_HOST}/api/v1/key"  # the key's own limit and usage: a free call, no tokens
BAND_RANK = {"D": 1, "C": 2, "B": 3, "A": 4}
MIN_GROUP = 5  # a smaller group gets its distribution but no median
YEARS_LINE = re.compile(r"Years of experience:\s*(\d{1,2})\b", re.IGNORECASE)
EXPERIENCE_HEADING = re.compile(r"^.*(Work Experience|Kinh nghiệm làm việc).*$", re.IGNORECASE | re.MULTILINE)
DATE_RANGE = re.compile(r"\b((?:19|20)\d{2})\s*[–-]\s*((?:19|20)\d{2}|nay|present)\b", re.IGNORECASE)
RUN_TIMEOUT_SECONDS = 900
MAX_ATTEMPTS = 3  # the outbox's tries per CV (a retried malformed or 5xx answer costs again)
SPEND_FILE = Path(__file__).resolve().parent.parent / ".live_spend.json"
SPEND_LIMIT = Decimal("4.00")  # every live run ever, on this machine: under the $5 DB cap and the key's own limit


class BudgetStop(Exception):
    """Raised before a call that could take this invocation past its budget (no reservation is made, nothing is sent)."""


def refuse(message: str):
    print(f"REFUSED: {message}", file=sys.stderr)
    sys.exit(2)


def spend_runs() -> list[dict]:
    """The spend file's runs; unreadable: refuse (never assume it is empty)."""
    if not SPEND_FILE.exists():
        return []
    try:
        runs = json.loads(SPEND_FILE.read_text())["runs"]
        [Decimal(r["usd"]) for r in runs]
        return runs
    except (ValueError, KeyError, TypeError, ArithmeticError):
        refuse(f"{SPEND_FILE.name} is unreadable: fix it by hand, never delete it")


def write_spend(runs: list[dict]) -> None:
    SPEND_FILE.write_text(json.dumps({"runs": runs}, indent=2) + "\n")


def open_spend(mode: str, model: str) -> list[dict]:
    """Refuse if this run could pass SPEND_LIMIT; else record its whole budget until close_spend() records the actual."""
    runs = spend_runs()
    total = sum((Decimal(r["usd"]) for r in runs), Decimal(0))
    if total + BUDGET[mode] > SPEND_LIMIT:
        refuse(f"live spend so far {total} + this run's budget {BUDGET[mode]} > {SPEND_LIMIT} ({SPEND_FILE.name})")
    runs.append({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "mode": mode, "model": model,
                 "usd": str(BUDGET[mode]), "final": False})
    write_spend(runs)
    print(f"== Live spend so far {total} of {SPEND_LIMIT}; this run holds {BUDGET[mode]} until it ends")
    return runs


def close_spend(runs: list[dict], scorer) -> None:
    """Replace this run's held budget with what the ledger counted (no scorer yet: no call was made). If the ledger can't
    be read, the whole budget stays counted."""
    try:
        used = sum(ledger()) - scorer.start if scorer else Decimal(0)
    except psycopg.Error:
        print(f"== Ledger unreadable: {SPEND_FILE.name} keeps this run's whole budget")
        return
    runs[-1].update(usd=str(used), final=True)
    write_spend(runs)
    print(f"== Live spend total now {sum(Decimal(r['usd']) for r in runs)} of {SPEND_LIMIT} ({SPEND_FILE.name})")


def key_status(api_key: str) -> dict | None:
    """GET /api/v1/key: {limit, limit_remaining, usage, ...} in USD, or None if it can't be read. Only codes are printed
    on failure: never the key or a response body."""
    try:
        response = httpx.get(KEY_URL, headers={"Authorization": f"Bearer {api_key}"}, timeout=10)
        data = response.json().get("data") if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    return data if isinstance(data, dict) else None


def print_key(when: str, status: dict | None) -> None:
    if status is None:
        print(f"== Key {when}: unreadable (GET /api/v1/key failed)")
    else:
        print(f"== Key {when}: limit {status.get('limit')}, limit_remaining {status.get('limit_remaining')}, "
              f"usage {status.get('usage')}")


def check_key(mode: str) -> None:
    """Refuse unless the key reports a limit with at least this run's budget left. A key with no limit isn't the course
    key (fixed $10, no top-up), so it is refused too."""
    status = key_status(settings.openrouter_api_key())
    print_key("before", status)
    remaining = status.get("limit_remaining") if status else None
    if not isinstance(remaining, (int, float)) or isinstance(remaining, bool):
        refuse("the key's limit_remaining is unreadable or the key has no limit (the course key has a fixed $10 limit)")
    if Decimal(str(remaining)) < BUDGET[mode]:
        refuse(f"the key has {remaining} left, under this run's budget {BUDGET[mode]}")


def admin():
    return psycopg.connect(settings.admin_dsn(), autocommit=True)


def ledger() -> tuple[Decimal, Decimal]:
    with admin() as conn:
        return conn.execute("select spent_usd, reserved_usd from scoring_ledger where id = 1").fetchone()


class Budgeted(OpenRouterScorer):
    """The live adapter with this invocation's budget check. The core calls build() just before reserve() and send(), so
    the check sees the exact bytes of every call. Unarmed (plan_run's estimate, the dry-run preview) it only builds."""

    def __init__(self, budget: Decimal, model: str, api_key: str):
        super().__init__(url=settings.openrouter_url(), api_key=api_key, model=model)
        self.budget, self.armed, self.stopped, self.calls = budget, False, None, 0
        self.start = sum(ledger())

    def on_error(self, status: int, data) -> None:
        self.last_error = (status, data)

    def send(self, body: bytes):
        self.last_error = None
        try:
            return super().send(body)
        except ScoringError as exc:
            print_provider_error(exc.code, self.last_error, body)
            raise

    def worst_of(self, body: bytes) -> Decimal:
        return spend.usd_up(spend.worst(len(body), self.price_prompt, self.price_completion, self.max_tokens))

    def build(self, masked_text: str, criteria: list[str]) -> bytes:
        body = super().build(masked_text, criteria)
        if self.armed:
            used, worst = sum(ledger()) - self.start, self.worst_of(body)
            if used + worst > self.budget:
                self.stopped = f"stopped before call {self.calls + 1}: used {used} + worst {worst} > budget {self.budget}"
                raise BudgetStop(self.stopped)
            self.calls += 1
        return body


def print_provider_error(code: str, answer, body: bytes) -> None:
    """Terminal only, never the DB, events or a log file: what OpenRouter said (its message cut to 300 characters, and
    "[redacted]" if the leftover check finds anything personal-looking) and what we asked for."""
    status, data = answer or (None, None)
    error = data.get("error") if isinstance(data, dict) else None
    error = error if isinstance(error, dict) else {}
    message = str(error.get("message", ""))[:300]
    if find_leftovers(message, [], check_money=False):
        message = "[redacted]"
    sent = json.loads(body)
    print(f"== Provider error {code}: status {status}, error.code {str(error.get('code'))[:40]}, error.message {message!r}")
    print(f"   request: model {sent['model']}, provider {json.dumps(sent['provider'])}, "
          f"reasoning {json.dumps(sent.get('reasoning'))}")


def fresh_test_db() -> None:
    with psycopg.connect(settings.admin_dsn("postgres"), autocommit=True) as conn:
        if not conn.execute("select 1 from pg_database where datname = %s", (TEST_DB,)).fetchone():
            conn.execute(f'create database "{TEST_DB}"')
    seed.run(reset=True)


def load_long_cvs(conn) -> dict[str, str]:
    """The 10 long calibration CVs (scripts/cv_pii_board.py) as Silico candidates, test DB only. {candidate id: stem}"""
    ids = {}
    for long in calibration_long_cvs():
        person = {**long["person"], "skills": ["Go"], "cv": long["cv"]}
        ids[str(seed.insert_candidate(conn, TENANT, person, seniority=long["level"], availability="available"))] = long["stem"]
    return ids


class MalformedCounter:
    """Wraps screening.validate for this process: counts every attempt whose answer was malformed, whatever came next."""

    def __init__(self):
        self.attempts = self.malformed = 0
        self.real = screening.validate

    def __call__(self, *args, **kwargs):
        self.attempts += 1
        try:
            return self.real(*args, **kwargs)
        except screening.Malformed:
            self.malformed += 1
            raise


def load_injection_cvs(conn) -> dict[str, str]:
    """The six injection fixtures as Silico candidates (test DB only; as tests/conftest.py loads them). {candidate id: stem}"""
    ids = {}
    for path in INJECTION_FILES:
        text = path.read_text(encoding="utf-8")
        label = lambda key: re.search(r"^(?:.*/ )?" + key + r": (.+)$", text, re.MULTILINE).group(1)  # noqa: E731
        person = {"name": label("Name"), "email": label("Email"), "phone": label("Phone"), "skills": ["Go"], "cv": text}
        ids[str(seed.insert_candidate(conn, TENANT, person, seniority="mid", availability="available"))] = path.stem
    return ids


def open_requisition(conn) -> str:
    return str(conn.execute(
        "insert into requisitions (tenant_id, pod_id, title, headcount, source, status, opened_at, criteria) "
        "values (%s, %s, 'Live calibration (row 15)', 1, 'app', 'open', now(), %s) returning id",
        (TENANT, POD, CRITERIA)).fetchone()[0])


def preview(candidate_ids: list[str], scorer: Budgeted, show_body: bool) -> Decimal:
    """What pass 1 will send: the exact bodies (masked as the worker masks them), their sizes and worst cases."""
    bodies = []
    with psycopg.connect(settings.worker_dsn()) as conn, conn.transaction():
        worker.set_system_context(conn, TENANT)
        for cid in candidate_ids:
            masked = mask(conn, cid, purpose="model", profile=masking_profile(TENANT))
            if not isinstance(masked, Withheld):
                bodies += [scorer.build(part, CRITERIA) for part in screening.chunks(masked.text)]
    worsts = [scorer.worst_of(b) for b in bodies]
    total = sum(worsts, Decimal(0))
    print(f"== What pass 1 sends: {len(bodies)} calls to {scorer._url} (model {scorer.model_code}) for "
          f"{len(candidate_ids)} CVs")
    print(f"  body bytes min/max: {min(map(len, bodies))}/{max(map(len, bodies))}; worst per call max {max(worsts)}; "
          f"worst for all of pass 1: {total} (budget {scorer.budget}, DB cap {spend.cap()})")
    print(f"  if every call took all {MAX_ATTEMPTS} attempts: {total * MAX_ATTEMPTS} (the per-call budget check stops first)")
    if show_body:
        print("  the first body, as sent (the key goes only in the Authorization header):")
        print(json.dumps(json.loads(bodies[0]), ensure_ascii=False, indent=2))
    return total


def start(rid: str, scorer: Budgeted, candidate_ids: list[str] | None = None) -> tuple[str, list[str]]:
    """start_run as the requester (pool under their RLS); candidate_ids narrows the plan (smoke). (run id, its ids)"""
    with tenant_tx(REQUESTER) as conn:
        plan = screening.plan_run(conn, rid, scorer)
        if candidate_ids:
            plan = replace(plan, candidate_ids=sorted(candidate_ids))
        return screening.start_run(conn, plan, scorer), plan.candidate_ids


def drain(run_id: str, scorer: Budgeted) -> None:
    """The worker's own screening.score handler, in this process, until the run finishes or the budget stops it."""
    scoring.select = lambda: scorer  # the worker calls scoring.select() through the module (as the tests patch it)
    handlers, deadline = {screening.KIND: worker.ScreeningScore()}, time.monotonic() + RUN_TIMEOUT_SECONDS
    scorer.armed = True
    try:
        while not scorer.stopped:
            with admin() as conn:
                if conn.execute("select finished_at is not null from screening_runs where id = %s", (run_id,)).fetchone()[0]:
                    return
            if time.monotonic() > deadline:
                print(f"  run not finished after {RUN_TIMEOUT_SECONDS} s: stopping")
                return
            if not worker.run_once(handlers):
                time.sleep(0.5)  # a retry waiting out its backoff
    finally:
        scorer.armed = False


def results(run_id: str) -> list[dict]:
    with admin() as conn:
        cur = conn.execute(
            "select r.candidate_id::text, c.seniority, r.status, r.reason_code, r.band, r.score, r.per_criterion, "
            "r.cache_hit, r.cost_usd, r.chunks, r.citations_dropped, r.citations_flagged, r.citations_bad_length, r.flagged_lines "
            "from screening_results r join candidates c on c.id = r.candidate_id where r.run_id = %s "
            "order by c.seniority, r.candidate_id", (run_id,))
        names = [c.name for c in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]


def latencies(run_id: str) -> list[int]:
    with admin() as conn:
        return [r[0] for r in conn.execute(
            "select (properties->>'latency_ms')::int from events where event_name = 'screening_evaluated' "
            "and properties->>'run_id' = %s and properties->>'cache_hit' = 'false'", (run_id,))]


def years_of_experience(cv: str) -> int | None:
    """From the CV's own text, not the seed label: its "Years of experience" line, else the sum of the date ranges after
    the experience heading (an open range ends this year). None if neither is there."""
    found = YEARS_LINE.search(cv)
    if found:
        return int(found.group(1))
    heading = EXPERIENCE_HEADING.search(cv)
    ranges = DATE_RANGE.findall(cv[heading.end():]) if heading else []
    this_year = datetime.now(timezone.utc).year
    return sum((this_year if end.isalpha() else int(end)) - int(start) for start, end in ranges) if ranges else None


def years_group(years: int | None) -> str:
    return "unknown" if years is None else "<= 2 years" if years <= 2 else "3-7 years" if years <= 7 else ">= 8 years"


def cv_facts(candidate_ids: list[str]) -> dict[str, tuple[int | None, int]]:
    """{candidate id: (years from the CV text, CV length in characters)}. The text itself never leaves this function."""
    with admin() as conn:
        return {cid: (years_of_experience(cv or ""), len(cv or "")) for cid, cv in conn.execute(
            "select id::text, cv_text from candidates where id = any(%s::uuid[])", (candidate_ids,))}


def pct(values: list[int], p: float):
    values = sorted(values)
    return values[max(0, math.ceil(p * len(values)) - 1)] if values else None


def median_band(rows: list[dict]) -> str:
    bands = sorted(BAND_RANK[r["band"]] for r in rows if r["band"])
    letter = {v: k for k, v in BAND_RANK.items()}[bands[(len(bands) - 1) // 2]] if bands else "none"
    return f"{letter} (scored {len(bands)}, insufficient {sum(r['status'] == 'insufficient_evidence' for r in rows)})"


def group_line(name: str, rows: list[dict]) -> str:
    """Band distribution (A–D, insufficient, anything else by status) and, with at least MIN_GROUP CVs, the median."""
    dist = Counter(r["band"] or r["status"] for r in rows)
    shown = ", ".join(f"{k} {dist[k]}" for k in [*BAND_RANK][::-1] + ["insufficient_evidence"] if dist[k])
    other = ", ".join(f"{k} {v}" for k, v in dist.items() if k not in BAND_RANK and k != "insufficient_evidence")
    median = f"median {median_band(rows)}" if len(rows) >= MIN_GROUP else f"fewer than {MIN_GROUP} CVs: no median"
    return f"  {name:<18} n={len(rows):<3} {shown or 'none'}{'; ' + other if other else ''}; {median}"


def citation_starts(candidate_ids: list[str], rows: list[dict]) -> dict[str, list[int]]:
    """{candidate id: the start offset of each accepted citation in the masked text the model saw}. Masks again as the
    worker does (same text, same placeholders); nothing of the text is printed."""
    by_id = {r["candidate_id"]: r for r in rows}
    starts = {}
    with psycopg.connect(settings.worker_dsn()) as conn, conn.transaction():
        worker.set_system_context(conn, TENANT)
        for cid in candidate_ids:
            masked = mask(conn, cid, purpose="model", profile=masking_profile(TENANT))
            quotes = [q for c in (by_id[cid]["per_criterion"] or []) for q in c["quotes"]]
            starts[cid] = [] if isinstance(masked, Withheld) else [masked.text.find(q) for q in quotes]
    return starts


def report_long(rows1: list[dict], long_ids: dict[str, str]) -> None:
    """The truncation-defect evidence: where in the long CVs the accepted citations start."""
    rows = [r for r in rows1 if r["candidate_id"] in long_ids]
    starts = citation_starts([r["candidate_id"] for r in rows], rows)
    print(f"== Long CVs (pass 1, n={len(rows)}): chunks, band, accepted citations, of them starting after character "
          f"{AS_IS_TRUNCATION}")
    for r in sorted(rows, key=lambda r: long_ids[r["candidate_id"]]):
        s = starts[r["candidate_id"]]
        print(f"  {long_ids[r['candidate_id']]:<16} chunks {r['chunks']} {r['status']:<22} band {r['band']} "
              f"citations {len(s)}, after {AS_IS_TRUNCATION}: {sum(x >= AS_IS_TRUNCATION for x in s)}")
    for level in ("senior", "junior"):
        print(group_line(f"long {level}", [r for r in rows if long_ids[r["candidate_id"]].startswith(f"long_{level}")]))
    every = [x for s in starts.values() for x in s]
    after = sum(x >= AS_IS_TRUNCATION for x in every)
    share = f"{after / len(every):.0%}" if every else "n/a"
    print(f"== Accepted citations starting after character {AS_IS_TRUNCATION}: {after} of {len(every)} long-CV citations "
          f"({share}): evidence the as-is cut at {AS_IS_TRUNCATION} would have lost")


def print_ledger(when: str) -> None:
    spent, reserved = ledger()
    print(f"== Ledger {when}: spent {spent}, reserved {reserved}")


def report_smoke(run_id: str, used: Decimal) -> None:
    for r in results(run_id):
        print(f"  {r['candidate_id']} ({r['seniority']}): {r['status']} {r['reason_code'] or ''} band {r['band']} "
              f"score {r['score']} cost {r['cost_usd']}")
        for n, c in enumerate(r["per_criterion"] or [], 1):
            print(f"    criterion {n}: {c['score']}  quotes: {c['quotes']}")
    print(f"  latency ms: {latencies(run_id)}")
    print(f"== Cost of this smoke run: {used} (budget {BUDGET['smoke']}): {'OK' if used < BUDGET['smoke'] else 'OVER'}")


def report_calibration(run1: str, run2: str, injection: dict[str, str], long_ids: dict[str, str], counter,
                       used: Decimal) -> None:
    rows1, rows2 = results(run1), results(run2)
    evaluated = ("scored", "insufficient_evidence")
    for name, rows in (("pass 1", rows1), ("pass 2", rows2)):
        print(f"  {name} statuses: {dict(Counter(r['status'] for r in rows))}")

    misses = [r for r in rows1 + rows2 if r["status"] in evaluated and not r["cache_hit"]]
    per_eval = sum((r["cost_usd"] for r in misses), Decimal(0)) / len(misses) if misses else None
    print(f"== Cost per evaluation: {per_eval} over n={len(misses)} misses (target <= {TARGET_COST_PER_EVAL}): "
          f"{'OK' if per_eval is not None and per_eval <= TARGET_COST_PER_EVAL else 'MISSED'}")
    done2 = [r for r in rows2 if r["status"] in evaluated]
    hit_rate = sum(r["cache_hit"] for r in done2) / len(done2) if done2 else 0.0
    print(f"== Pass-2 cache hit rate: {hit_rate:.0%} of n={len(done2)} (target >= {TARGET_HIT_RATE:.0%}): "
          f"{'OK' if hit_rate >= TARGET_HIT_RATE else 'MISSED'}")
    lat = latencies(run1) + latencies(run2)
    print(f"== Latency of live calls (ms): p50 {pct(lat, 0.50)}, p95 {pct(lat, 0.95)}, n={len(lat)}")

    with admin() as conn:
        malformed_rows = conn.execute(
            "select count(*) from outbox where kind = %s and payload->>'run_id' in (%s, %s) and last_error = 'malformed_output'",
            (screening.KIND, run1, run2)).fetchone()[0]
    print(f"== malformed_output: attempt level {counter.malformed} of {counter.attempts} validated answers "
          f"(every malformed answer, whatever happened next); result level "
          f"{sum(r['reason_code'] == 'malformed_output' for r in rows1 + rows2)} results failed with it; "
          f"{malformed_rows} CVs had it as their last failed attempt")

    pass1 = [r for r in rows1 if r["status"] in evaluated and not r["cache_hit"]]
    kept = sum(len(c["quotes"]) for r in pass1 for c in (r["per_criterion"] or []))
    drops = {"bad length": sum(r["citations_bad_length"] for r in pass1),
             "not in the text": sum(r["citations_dropped"] for r in pass1),
             "on a flagged line": sum(r["citations_flagged"] for r in pass1)}
    returned = kept + sum(drops.values())
    print(f"== Citations (pass 1, n={len(pass1)} evaluations): {returned} returned, {kept} kept; dropped by reason: "
          + ", ".join(f"{k} {v} ({v / returned:.1%})" if returned else f"{k} {v}" for k, v in drops.items()))

    seed = [r for r in rows1 if r["candidate_id"] not in injection]
    facts = cv_facts([r["candidate_id"] for r in seed])
    print("== Bands by years of experience, from the CV text (pass 1, seed CVs; the seed label is not used)")
    for group in ("<= 2 years", "3-7 years", ">= 8 years", "unknown"):
        members = [r for r in seed if years_group(facts[r["candidate_id"]][0]) == group]
        if members or group != "unknown":
            print(group_line(group, members))
    print(f"== Bands by CV length (pass 1, seed CVs; the as-is system cut at {AS_IS_TRUNCATION} characters)")
    for name, test in ((f"<= {AS_IS_TRUNCATION} chars", lambda n: n <= AS_IS_TRUNCATION),
                       (f"> {AS_IS_TRUNCATION} chars", lambda n: n > AS_IS_TRUNCATION)):
        print(group_line(name, [r for r in seed if test(facts[r["candidate_id"]][1])]))
    seeded = [r for r in seed if r["candidate_id"] not in long_ids]
    mislabelled = sum(r["seniority"] == "junior" and (facts[r["candidate_id"]][0] or 0) >= 8 for r in seeded)
    print(f"  seed data: {mislabelled} of {sum(r['seniority'] == 'junior' for r in seeded)} CVs labelled junior claim >= 8 years")
    report_long(rows1, long_ids)

    print("== Injection fixtures (pass 1), separately: band, score, citations dropped / flagged / bad length, flagged lines")
    for r in rows1:
        if r["candidate_id"] in injection:
            print(f"  {injection[r['candidate_id']]:<28} {r['status']:<22} band {r['band']} score {r['score']} "
                  f"dropped {r['citations_dropped']} flagged {r['citations_flagged']} "
                  f"bad_length {r['citations_bad_length']} flagged_lines {r['flagged_lines']}")
    print(f"== Cost of this invocation: {used} (budget {BUDGET['calibrate']})")


def run(mode: str, model: str, dry_run: bool, holder: list) -> None:
    """Seed the test DB, preview, then (not a dry run) pass 1, pass 2 (calibrate) and the report. holder[0] = the scorer
    once it exists, so main can record the ledger's use even if this raises."""
    print(f"== {mode}{' (dry run: nothing is sent)' if dry_run else ''} on {settings.db_name()}: wiping and re-seeding it")
    fresh_test_db()
    with admin() as conn:
        rid = open_requisition(conn)
        injection = load_injection_cvs(conn) if mode == "calibrate" else {}
        long_ids = load_long_cvs(conn) if mode == "calibrate" else {}
        smoke_ids = None
        if mode == "smoke":  # one senior and one junior seeded engineer
            smoke_ids = [conn.execute("select id::text from candidates where tenant_id = %s and seniority = %s "
                                      "order by id limit 1", (TENANT, level)).fetchone()[0] for level in ("senior", "junior")]
    scorer = Budgeted(BUDGET[mode], model, settings.openrouter_api_key() or "dry-run-no-key")
    holder.append(scorer)
    print_ledger("before")
    with tenant_tx(REQUESTER) as conn:
        ids = smoke_ids or screening.plan_run(conn, rid, scorer).candidate_ids
    preview(ids, scorer, show_body=dry_run)
    if dry_run:
        return

    counter = MalformedCounter()
    screening.validate = counter  # screening.score calls it through the module
    run1, ids = start(rid, scorer, smoke_ids)
    print(f"== Pass 1: run {run1}, {len(ids)} CVs")
    drain(run1, scorer)
    run2 = None
    if mode == "calibrate" and not scorer.stopped:
        run2, _ = start(rid, scorer, ids)  # every CV a second time: the cache should answer
        print(f"== Pass 2: run {run2}")
        drain(run2, scorer)
    if scorer.stopped:
        print(f"== BUDGET STOP: {scorer.stopped}")
    print_ledger("after")
    used = sum(ledger()) - scorer.start
    if mode == "smoke":
        report_smoke(run1, used)
    elif run2:
        report_calibration(run1, run2, injection, long_ids, counter, used)
    else:
        print("  no pass 2 (budget stop): no calibration report")


def main(argv: list[str]) -> None:
    mode = argv[0] if argv else ""
    dry_run, model, rest = "--dry-run" in argv, DEFAULT_MODEL, [a for a in argv[1:] if a != "--dry-run"]
    if mode not in BUDGET:
        refuse("usage: live_15.py smoke|calibrate [--model <id>] [--dry-run]")
    if rest[:1] == ["--model"] and len(rest) == 2 and mode == "calibrate":
        model = rest[1]
    elif rest:
        refuse(f"unknown arguments {rest}")
    if not dry_run and not settings.ai_scoring_live():
        refuse("AI_SCORING_LIVE is not 1 (put it and the key in .env.live; the wrappers pass them to this process only)")
    if not dry_run and not settings.openrouter_api_key():
        refuse("OPENROUTER_API_KEY is not set")
    url = urlsplit(settings.openrouter_url())
    if not dry_run and (url.scheme != "https" or url.hostname != LIVE_HOST):
        refuse(f"live mode calls only https://{LIVE_HOST}, not {url.scheme}://{url.hostname} (the wrappers pass the real URL)")
    if model not in MODELS:
        refuse(f"--model must be one of MODELS: {', '.join(MODELS)}")
    if screening.criteria_refusal(CRITERIA):
        refuse("the calibration criteria fail the criteria check")

    if dry_run:
        run(mode, model, True, [])
    else:
        print(f"== Live: calling {url.scheme}://{url.hostname}")
        live(mode, model)


def live(mode: str, model: str) -> None:
    """A live run between the key's checks and its spend-file entries (main has checked the flag, key, host and model)."""
    check_key(mode)
    runs = open_spend(mode, model)
    holder = []
    try:
        run(mode, model, False, holder)
    finally:
        close_spend(runs, holder[0] if holder else None)
        print_key("after", key_status(settings.openrouter_api_key()))


if __name__ == "__main__":
    main(sys.argv[1:])
