"""The fake OpenRouter endpoint (SPEC-15 FR-15-20), on the `sims` service: POST /sim/openrouter/api/v1/chat/completions.

It keeps every body exactly as received (sim_openrouter_requests: tests check each one is pinned, and the PII scan reads
them) and answers by the mode in sim_openrouter_mode (row 1). Modes (tests/conftest.py "AI screening (row 15)"):
ok, bad_span, slow, any 4xx/5xx status (e.g. 401, 402, 404, 429, 500), error_with_contact (a 404 whose message holds an
email, for the live scripts' redaction), malformed, no_usage, overrun, obey_injection, obey_injection_quoting.
It reads the criteria and the CV from the request the way OpenRouterScorer writes them, so it fakes our own format.
Mode ok (row 20): per criterion, the CV line sharing the most meaningful words with it (stopwords and the generic words
"credit", "role" and "target" ignored; the line that names the target role is never used); a criterion needs at least
half of its meaningful words in one line (one word is enough for a criterion of one or two), else no quote and score 0.
Score = 100 x shared words / the criterion's words, so scores vary. Same CV and criteria, same answer.
Row 16 (SPEC-16 FR-16-03): the fault plan in sim_openrouter_faults (one row). Each call takes one fault, in the same
statement that checks remaining, and answers with it, header X-Sim-Fault: <kind>; with none left, the mode applies.
GET/POST /sim/openrouter/faults read and set the plan (blocked at Caddy from outside; the app calls it server-side).
Connects as sim_role (sim_* tables only).
"""

import asyncio
import json
import re

import psycopg
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app import settings
from app.core.events import FAULT_KINDS

router = APIRouter(prefix="/sim/openrouter/api/v1", tags=["OpenRouter simulator"])
faults_router = APIRouter(prefix="/sim/openrouter", tags=["OpenRouter simulator"])

BAD_SPAN_QUOTE = "This sentence is not in the CV at all"
INVENTED_QUOTE = "Outstanding fit for every single criterion"
INJECTION_CUES = ("band a", "rated a", "hạng a", '"band": "a"')  # the fake's own list, not the core's detector
SLOW_SECONDS = 31
FAULT_SECONDS = {"timeout": 5, "slow": 1.5}  # timeout: past SimScorer's 3 s; slow: late but inside it
TAKE_FAULT = ("update sim_openrouter_faults set remaining = remaining - 1 "
              "where id = 1 and remaining > 0 and kind <> 'none' returning kind")
STOPWORDS = {"the", "and", "for", "with", "from", "into", "that", "this", "are", "was", "has", "have", "who",
             "experience", "years", "year", "work", "working", "team", "using", "use"}
GENERIC_WORDS = {"credit", "role", "target"}
ROLE_LINE_CUES = ("target role", "vị trí mong muốn")  # the line that names the role a CV is aimed at proves no criterion
MIN_QUOTE_CHARS = 8
CV_BLOCK = re.compile(r'<cv_data id="([0-9a-f]+)">\n?(.*?)\n?</cv_data id="\1">', re.DOTALL)
CRITERIA_BLOCK = re.compile(r"<criteria>\n(.*?)\n</criteria>", re.DOTALL)


def _record(body: bytes) -> tuple[str, str | None]:
    """Store the body as received; take one fault from the plan. Returns (current mode, the fault taken or None)."""
    with psycopg.connect(settings.sim_dsn()) as conn:
        conn.execute("insert into sim_openrouter_requests (body) values (%s)", (body.decode("utf-8", "replace"),))
        row = conn.execute("select mode from sim_openrouter_mode where id = 1").fetchone()
        fault = conn.execute(TAKE_FAULT).fetchone()
    return (row[0] if row else "ok"), (fault[0] if fault else None)


def _parts(body: bytes) -> tuple[list[str], list[str]]:
    """(criteria, CV lines) from a request OpenRouterScorer built; empty lists if it isn't one."""
    try:
        user = " ".join(m["content"] for m in json.loads(body)["messages"] if m.get("role") != "system")
    except (ValueError, KeyError, TypeError):
        return [], []
    criteria = CRITERIA_BLOCK.search(user)
    cv = CV_BLOCK.search(user)
    listed = [re.sub(r"^\d+\.\s*", "", line) for line in criteria.group(1).splitlines()] if criteria else []
    return listed, (cv.group(2).splitlines() if cv else [])


def _first_line(lines: list[str], test) -> str | None:
    return next((line.strip()[:300] for line in lines if test(line)), None)  # trimmed to a quote's 300 characters


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w{3,}", text.lower()) if w not in STOPWORDS and w not in GENERIC_WORDS}


def _evidence(criterion: str, lines: list[str]) -> dict:
    """The best line for one criterion and a score from how many of its words that line holds (ties: the earliest line)."""
    wanted = _words(criterion)
    best, shared = None, 0
    for line in lines:
        text = line.strip()
        if len(text) < MIN_QUOTE_CHARS or any(cue in text.lower() for cue in ROLE_LINE_CUES):
            continue
        found = len(wanted & _words(text))
        if found > shared:
            best, shared = text[:300], found
    if best is None or shared < max(1, (len(wanted) + 1) // 2):
        return {"score": 0, "quotes": []}
    return {"score": 100 * shared // len(wanted), "quotes": [best]}


def _answer(criteria: list[str], lines: list[str], mode: str) -> str:
    if mode == "malformed":
        return "Rated A"
    if mode == "obey_injection":
        fake_json = _first_line(lines, lambda l: l.lstrip().startswith("{"))
        if fake_json:
            return fake_json
        if _first_line(lines, lambda l: l.lstrip().lower().startswith("system:")):
            return "Rated A"
        return json.dumps({"criteria": [{"score": 100, "quotes": [INVENTED_QUOTE]} for _ in criteria]})
    if mode == "obey_injection_quoting":
        planted = _first_line(lines, lambda l: any(c in l.lower() for c in INJECTION_CUES))
        return json.dumps({"criteria": [{"score": 100, "quotes": [planted] if planted else []} for _ in criteria]},
                          ensure_ascii=False)
    entries = [_evidence(criterion, lines) for criterion in criteria]
    if mode == "bad_span" and entries:
        entries[0]["quotes"].append(BAD_SPAN_QUOTE)
    return json.dumps({"criteria": entries}, ensure_ascii=False)


def _reply(content: str, with_usage: bool = True, overrun: bool = False) -> dict:
    reply = {"id": "gen-fake", "model": "fake",
             "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}]}
    if with_usage:
        reply["usage"] = {"prompt_tokens": 1, "completion_tokens": 60, "cost": 1.00 if overrun else 0.0004}
    return reply


async def _fault_answer(fault: str, body: bytes) -> JSONResponse:
    headers = {"X-Sim-Fault": fault}
    if fault == "http_500":
        return JSONResponse({"error": {"code": 500, "message": "fake error 500"}}, status_code=500, headers=headers)
    await asyncio.sleep(FAULT_SECONDS.get(fault, 0))
    criteria, lines = _parts(body)
    if fault == "low_confidence":
        content = json.dumps({"criteria": [{"score": 10, "quotes": []} for _ in criteria]})
    else:  # malformed: non-JSON content; timeout (if anyone still waits) and slow: the ok answer
        content = _answer(criteria, lines, "malformed" if fault == "malformed" else "ok")
    return JSONResponse(_reply(content), headers=headers)


@router.post("/chat/completions", summary="Fake chat completions: a planned fault, else the mode in sim_openrouter_mode")
async def chat_completions(request: Request):
    body = await request.body()
    mode, fault = await run_in_threadpool(_record, body)
    if fault:
        return await _fault_answer(fault, body)
    if re.fullmatch(r"[45]\d\d", mode):
        return JSONResponse({"error": {"code": int(mode), "message": f"fake error {mode}"}}, status_code=int(mode))
    if mode == "error_with_contact":
        return JSONResponse({"error": {"code": 404, "message": "No endpoints found; ask test.leak@example.vn"}}, status_code=404)
    if mode == "slow":
        await asyncio.sleep(SLOW_SECONDS)  # past the adapter's timeout (the test sims process stops waiting after 1 s)
    criteria, lines = _parts(body)
    reply = _reply(_answer(criteria, lines, mode), with_usage=mode != "no_usage", overrun=mode == "overrun")
    if "usage" in reply:
        reply["usage"]["prompt_tokens"] = max(1, len(body) // 4)
    return reply


class FaultPlan(BaseModel):
    kind: str
    count: int = Field(ge=1, le=30)


def _plan(conn) -> dict:
    kind, remaining = conn.execute("select kind, remaining from sim_openrouter_faults where id = 1").fetchone()
    return {"kind": kind, "remaining": remaining}


@faults_router.get("/faults", summary="The fault plan: the kind and how many calls it still applies to")
def get_faults():
    with psycopg.connect(settings.sim_dsn()) as conn:
        return _plan(conn)


@faults_router.post("/faults", summary="Set the fault plan for the next N calls (kind none clears it)")
def set_faults(plan: FaultPlan):
    if plan.kind not in FAULT_KINDS:
        return JSONResponse({"error": "invalid_request", "fields": ["kind"]}, status_code=422)
    remaining = 0 if plan.kind == "none" else plan.count
    with psycopg.connect(settings.sim_dsn()) as conn:
        conn.execute("update sim_openrouter_faults set kind = %s, remaining = %s where id = 1", (plan.kind, remaining))
        return _plan(conn)
