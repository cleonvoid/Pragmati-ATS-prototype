"""Shared test setup.

Tests run against the real Postgres in Compose, but in a separate database
(`pragmati_test`) so running pytest never wipes the demo data in `pragmati`.
App modules are imported inside fixtures, not at the top of a file, so a
missing module fails one test instead of stopping collection.

Row 01 adds: `worker_conn`, `fresh_db`, `run_worker()` and the upload helpers.
Row 02 adds: `sims_server` (a real sims process on the test DB), `peoplecore_requests`, `unlocked`, and the hire helpers.
Row 03 adds: `ats_server` (a real ATS process on the test DB, which the sims' Roll off button calls), `sign()`, the
Bench ERP helpers (`erp_event`, `bench_post`, `bench_requests`, `place`) and the Silico seed helpers.
Row 15 adds: the OpenRouter socket guard (autouse), the fake endpoint (`openrouter`, `live`, `fake_scorer`), the
injection fixture loader (`load_injection_cvs`) and the screening helpers; its contract is pinned above that section.
"""

import csv
import io
import itertools
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

# Must be set before any app module reads its settings.
os.environ["DB_NAME"] = "pragmati_test"
# The test DB has no migration ceiling (CLAUDE.md Rules, Dec 5): docker-compose.yml gives every service MIGRATIONS_MAX
# for the demo DB, and pytest runs in the app container, so remove it before anything migrates. Subprocesses the tests
# start copy os.environ, so they don't get it either. test_migration_ceiling.py fails loudly if it leaks back in.
os.environ.pop("MIGRATIONS_MAX", None)

import psycopg
import pytest

import pii_scan

TEST_DB = "pragmati_test"
COOKIE = "pragmati_session"
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

PERSONAS = {
    "cb_recruiter": ("carbon_bank", "cb-ta", "recruiter"),
    "cb_hr_exec": ("carbon_bank", "cb-ta", "hr_exec"),
    "silico_pod_a": ("silico", "pod-a", "recruiter"),
    "silico_pod_b": ("silico", "pod-b", "recruiter"),
    "silico_pod_c": ("silico", "pod-c", "recruiter"),
    "cb_branch_manager": ("carbon_bank", "cb-ta", "branch_manager"),  # row 10: an approver persona
    "cb_risk_approver": ("carbon_bank", "cb-ta", "risk_approver"),  # row 10: an approver persona
    "cb_panelist_1": ("carbon_bank", "cb-ta", "panelist_1"),  # row 11: panelist persona
    "cb_panelist_2": ("carbon_bank", "cb-ta", "panelist_2"),  # row 11: panelist persona
    "silico_delivery_lead": ("silico", "", "delivery_lead"),  # row 14: tenant-wide, no pod
}


def _dsn(user, password, dbname=TEST_DB):
    host = os.environ.get("DB_HOST", "db")
    return f"host={host} dbname={dbname} user={user} password={password}"


def admin_dsn(dbname=TEST_DB):
    return _dsn("postgres", os.environ["POSTGRES_PASSWORD"], dbname)


def app_dsn():
    return _dsn("pragmati_app", os.environ["APP_DB_PASSWORD"])


def sim_dsn():
    return _dsn("sim_role", os.environ["SIM_DB_PASSWORD"])


def worker_dsn():
    # .get(): until the role and its env var exist (C-01-003) this fails as "role does not
    # exist / password authentication failed", which is the real reason, not a KeyError.
    return _dsn("pragmati_worker", os.environ.get("WORKER_DB_PASSWORD", ""))


# Row 10: each approver persona connects as its own login role (members of the group role pragmati_approver).
APPROVER_LOGINS = {
    "cb_branch_manager": ("pragmati_branch_approver", "BRANCH_APPROVER_DB_PASSWORD"),
    "cb_risk_approver": ("pragmati_risk_approver", "RISK_APPROVER_DB_PASSWORD"),
}


def approver_dsn(persona: str) -> str:
    """The DSN of an approver persona's own login role. .get(): until C-10-003 the role and its env var don't exist, and
    the test fails on "password authentication failed / role does not exist", the real reason."""
    role, env = APPROVER_LOGINS[persona]
    return _dsn(role, os.environ.get(env, ""))


# Row 11: each panelist persona connects as its own login role (members of the group role pragmati_panelist).
PANELIST_LOGINS = {
    "cb_panelist_1": ("pragmati_panelist_1", "PANELIST_1_DB_PASSWORD"),
    "cb_panelist_2": ("pragmati_panelist_2", "PANELIST_2_DB_PASSWORD"),
}


def panelist_dsn(persona: str) -> str:
    """The DSN of a panelist persona's own login role."""
    role, env = PANELIST_LOGINS[persona]
    return _dsn(role, os.environ.get(env, ""))


def set_persona(conn, tenant_id, pod_id, role):
    """Same settings the app's tenant_tx sets, for DB-level tests (inside a transaction)."""
    conn.execute("select set_config('app.tenant_id', %s, true)", (tenant_id,))
    conn.execute("select set_config('app.pod_id', %s, true)", (pod_id,))
    conn.execute("select set_config('app.role', %s, true)", (role,))


def zero_ledger() -> None:
    """--reset keeps the spend ledger (SPEC-22 FR-22-04): tests start at $0 spent, $0 today."""
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        if conn.execute("select to_regclass('public.scoring_ledger')").fetchone()[0] is None:
            return
        conn.execute("update scoring_ledger set spent_usd = 0, reserved_usd = 0 where id = 1")
        if conn.execute("select count(*) from information_schema.columns where table_name = 'scoring_ledger' "
                        "and column_name = 'day_usd'").fetchone()[0]:
            conn.execute("update scoring_ledger set day_usd = 0 where id = 1")


@pytest.fixture(scope="session")
def seeded_db():
    """Create pragmati_test if needed, then reset and seed it once per test run."""
    with psycopg.connect(admin_dsn("postgres"), autocommit=True) as conn:
        exists = conn.execute(
            "select 1 from pg_database where datname = %s", (TEST_DB,)
        ).fetchone()
        if not exists:
            conn.execute(f'create database "{TEST_DB}"')

    from app import seed

    seed.run(reset=True)
    zero_ledger()
    return TEST_DB


@pytest.fixture
def admin_conn(seeded_db):
    # autocommit: an open read transaction here would block seed.run(reset=True)'s DROP SCHEMA.
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        yield conn


@pytest.fixture
def app_conn(seeded_db):
    with psycopg.connect(app_dsn()) as conn:
        yield conn


@pytest.fixture
def sim_conn(seeded_db):
    with psycopg.connect(sim_dsn()) as conn:
        yield conn


@pytest.fixture
def worker_conn(seeded_db):
    """Connected as pragmati_worker, the role only app/worker.py uses (AC-01-22)."""
    try:
        conn = psycopg.connect(worker_dsn())
    except psycopg.OperationalError as exc:
        pytest.fail(
            "cannot connect as pragmati_worker: the role and WORKER_DB_PASSWORD arrive with C-01-003 "
            f"({str(exc).splitlines()[-1]})",
            pytrace=False,
        )
    with conn:
        yield conn


# The PII guard ------------------------------------------------------------------------
# A reset wipes `events`, so a leak could be deleted before the final scan sees it. So the
# scan runs before every reset and after every test that reset. This list remembers which
# tests ran since the last scan, so a failure can name them.
RAN_SINCE_SCAN: list[str] = []


@pytest.fixture(autouse=True)
def _remember_test(request):
    RAN_SINCE_SCAN.append(request.node.nodeid)


SEEN_EVENTS: set[str] = set()  # Row 14 (AC-14-10): every event name written in this run, kept across resets


def assert_no_pii(where: str, skip: str | None = None) -> None:
    """Scan the database now. On a hit, fail and name the tests that ran since the last scan."""
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        hits = pii_scan.find_pii(conn)
        SEEN_EVENTS.update(name for (name,) in conn.execute("select distinct event_name from events"))
    ran = [t for t in RAN_SINCE_SCAN if t != skip]
    RAN_SINCE_SCAN.clear()
    if hits:
        pytest.fail(
            f"PII found in telemetry {where}. Tests since the last scan: {ran}. "
            f"First hits (where, value): {hits[:5]}",
            pytrace=False,
        )


def reset_database(current_test: str | None = None) -> None:
    """Scan first (the reset wipes events), then wipe and re-seed."""
    assert_no_pii("before a reset", skip=current_test)
    from app import seed

    seed.run(reset=True)
    zero_ledger()


@pytest.fixture
def fresh_db(request, seeded_db):
    """A freshly seeded database, for tests that assert exact counts.

    The value is a function: call it to reset again inside the same test.
    The scan runs before each reset and once more when the test ends.
    """
    node = request.node.nodeid
    reset_database(node)
    yield lambda: reset_database(node)
    assert_no_pii(f"after {node}")


@pytest.fixture
def client(seeded_db):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


def login(client, persona):
    """Pick a persona in the header picker; the client keeps the cookie. The jar is cleared first, and the test fails
    unless the app accepted this persona and the session cookie holds exactly it: a persona the app doesn't have (yet)
    fails loudly instead of the test running on as the previous one (C-14-005)."""
    from app.web.auth import read_token

    client.cookies.clear()
    r = client.post("/login", data={"persona": persona}, follow_redirects=False)
    assert r.status_code == 303, f"login as {persona!r} refused: {r.status_code}"
    session = read_token(client.cookies.get(COOKIE))
    assert session is not None and session.key == persona, f"login as {persona!r}: the session holds {session}"
    return r


# The worker --------------------------------------------------------------------------


def make_due(include_held: bool = False) -> bool:
    """Skip the retry wait: make every waiting outbox row due now. True if any was waiting.
    include_held=True also makes `held` rows (row 02: parked by the payroll lock) due, so a test can recheck them
    without sleeping HELD_RETRY_SECONDS."""
    statuses = ["pending", "held"] if include_held else ["pending"]
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        waiting = conn.execute(
            "update outbox set next_try_at = now() where status = any(%s) and next_try_at > now()", (statuses,)
        )
        return waiting.rowcount > 0


def wait_for_backoff(limit_seconds: float = 10) -> bool:
    """Sleep until the next `pending` row waiting out its retry backoff is due, like the real worker loop would.
    True if one was waiting (and is now due); False if none waits within limit_seconds. `held` rows are not waited
    for: they wait on the client's lock, not on time."""
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        wait = conn.execute(
            "select extract(epoch from min(next_try_at) - now()) from outbox "
            "where status = 'pending' and next_try_at > now()"
        ).fetchone()[0]
    if wait is None or wait > limit_seconds:
        return False
    time.sleep(float(wait) + 0.05)
    return True


def run_worker(handlers=None, skip_backoff=False, wait_backoff=False) -> int:
    """Run the worker loop in this process until nothing is due. Returns how many rows it handled.

    The interface this pins for C-01-004 (the real worker, `python -m app.worker`, uses the same):
      app.worker.run_once(handlers=None) -> int   one pass over every tenant: claim and process at
                                                  most one due outbox row per tenant; returns how
                                                  many rows it claimed. None = app.worker.HANDLERS.
      handlers = {kind: obj}, obj.run_job(conn, payload) and obj.on_dead(conn, payload)
    skip_backoff=True makes waiting rows due instead of sleeping (the retry tests).
    wait_backoff=True really sleeps through the backoff (1 s, 2 s), so a test can time the tries (C-03-007).
    With neither, the run stops at the first pass with nothing due, and a row waiting to retry stays pending.
    """
    from app import worker

    handled = 0
    for _ in range(1000):  # a guard, so a worker bug can't hang the run
        claimed = worker.run_once(handlers)
        handled += claimed
        if claimed or (skip_backoff and make_due()) or (wait_backoff and wait_for_backoff()):
            continue
        return handled
    raise AssertionError("worker did not go idle after 1000 passes")


# Uploads and files -------------------------------------------------------------------

BOARD_FILES = [  # in the order the clinic uploads them
    ("itviec", "itviec_export.json", "application/json"),
    ("topdev", "topdev_export.csv", "text/csv"),
    ("linkedin", "linkedin_export.csv", "text/csv"),
]
_next_person = itertools.count(1)


def upload(client, board, content: bytes, filename: str, key: str | None = "", content_type="text/csv"):
    """POST /v1/candidates/import exactly as the SPEC contract says. key="" = a fresh key, None = no header."""
    headers = {} if key is None else {"Idempotency-Key": key or str(uuid.uuid4())}
    return client.post(
        "/v1/candidates/import",
        data={"board": board},
        files={"file": (filename, content, content_type)},
        headers=headers,
    )


def upload_ok(client, board, content: bytes, filename: str, **kw) -> str:
    """Upload, require 202, return the job_id."""
    r = upload(client, board, content, filename, **kw)
    assert r.status_code == 202, r.text
    return r.json()["job_id"]


def import_fixtures(client, drain=True) -> list[str]:
    """Upload the three board exports in the clinic's order; with drain=True run the worker.
    Returns the three job ids (itviec, topdev, linkedin)."""
    jobs = [
        upload_ok(client, board, (FIXTURES / name).read_bytes(), name, content_type=ctype)
        for board, name, ctype in BOARD_FILES
    ]
    if drain:
        run_worker()
    return jobs


def make_people(n: int) -> list[dict]:
    """n obviously fake people with contacts no seed row or earlier test uses."""
    people = []
    for _ in range(n):
        k = next(_next_person)
        people.append({"name": f"Gen Person {k:05d}", "email": f"test.gen{k:05d}@example.vn", "phone": f"0911{k:06d}"})
    return people


def topdev_csv(people: list[dict]) -> bytes:
    """A TopDev export (the shape in tests/test_fixtures.py) for these people."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["topdev_id", "full_name", "email", "phone", "skills", "years_experience", "cv_text"])
    for n, p in enumerate(people):
        w.writerow([f"TD-T{n:04d}", p["name"], p["email"], p["phone"], p.get("skills", "Python;SQL"), 3, "CV text (test data)"])
    return out.getvalue().encode("utf-8")


def job_row(conn, job_id: str) -> dict:
    """An import_jobs row as a dict (conn must be able to see it: use admin_conn)."""
    cur = conn.execute("select * from import_jobs where id = %s", (job_id,))
    names = [c.name for c in cur.description]
    return dict(zip(names, cur.fetchone()))


def review_rows(conn, job_id: str) -> list[tuple]:
    """(status, reason) of every import_rows row of a job, in file order."""
    return conn.execute(
        "select status, reason from import_rows where job_id = %s order by row_no", (job_id,)
    ).fetchall()


# Scenario helpers shared by the import and web tests -----------------------------------

RESTRICTED_NAME = "Probe Restricted"


def l9_record(conn):
    """(id, email, phone) of the seeded exec_band_L9 candidate."""
    return conn.execute(
        "select id, email, phone from candidates where confidentiality_tier = 'exec_band_L9'"
    ).fetchone()


def l9_probe_csv(l9_email: str) -> bytes:
    """One row carrying the L9 candidate's email (in capitals, to prove normalizing) + one ordinary new person."""
    return topdev_csv([{"name": RESTRICTED_NAME, "email": l9_email.upper(), "phone": ""}, *make_people(1)])


def changer_emails() -> tuple[str, str]:
    """(B, A): the email changer's NEW TopDev email, and the old one the ITviec and LinkedIn rows have."""
    lines = (FIXTURES / "topdev_export.csv").read_text(encoding="utf-8").splitlines()
    new = [line for line in lines if ".new@" in line]
    assert len(new) == 1, "the fixtures hold exactly one email changer"
    b = new[0].split(",")[2]
    return b, b.replace(".new@", "@")


def engineer_id(conn, erp_id: str) -> str:
    """The candidate id of a seeded Silico engineer (ERP-ENG-136 is the one active in Pod A and Pod B)."""
    row = conn.execute("select candidate_id from candidate_sources where external_ref = %s", (erp_id,)).fetchone()
    return str(row[0])


# Guard tests (FIX-01) ------------------------------------------------------------------


class Undo(Exception):
    """Raised to roll a test transaction back on purpose."""


def attempt(conn, run) -> str:
    """Run `run` in a transaction that is always rolled back. 'inserted' means the database let it through;
    'refused' means it raised a database error."""
    try:
        with conn.transaction():
            run()
            raise Undo
    except Undo:
        return "inserted"
    except psycopg.Error:
        return "refused"


# The PeopleCore simulator (row 02) ------------------------------------------------------
# CLAUDE.md: the simulators are their own Compose service, `sims`. That service is wired to the demo DB, so the test
# session starts its own sims process from the same entry point (`uvicorn app.sims.main:app`) on the test DB, and the
# adapters reach it over real HTTP. Tests never call simulator code directly.

SIMS_PORT = 8101
SIMS_BASE = f"http://127.0.0.1:{SIMS_PORT}"
SIMS_URL = f"{SIMS_BASE}/sim/peoplecore"
CLOSED_URL = "http://127.0.0.1:8199/sim/peoplecore"  # nothing listens here: "PeopleCore is down", over real HTTP
os.environ.setdefault("PEOPLECORE_API_KEY", "peoplecore_dev_only")
os.environ.setdefault("HELD_RETRY_SECONDS", "2")
# Row 03: the test sims process must call the TEST ATS process (not the Compose `app`), and the adapters must call the
# test sims process. Forced, not setdefault: inside the app container Compose has set them to the demo services.
ATS_PORT = 8100
ATS_BASE = f"http://127.0.0.1:{ATS_PORT}"
BENCH_URL = f"{SIMS_BASE}/sim/bench-erp"
os.environ["ATS_URL"] = ATS_BASE
os.environ["BENCH_ERP_URL"] = BENCH_URL
os.environ.setdefault("BENCH_ERP_WEBHOOK_SECRET", "bench_webhook_dev_only")
os.environ.setdefault("BENCH_ERP_EVENTS_SECRET", "bench_events_dev_only")
SILICO_SEED = json.loads((FIXTURES / "seed" / "silico.json").read_text(encoding="utf-8"))
CB_SEED = json.loads((FIXTURES / "seed" / "carbon_bank.json").read_text(encoding="utf-8"))


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


@pytest.fixture(scope="session")
def sims_server(seeded_db):
    """Start the sims app as its own process on 127.0.0.1:8101 with DB_NAME=pragmati_test, and point the adapters at it.
    Yields the path of the file holding the process's stdout and stderr (AC-02-10 scans it).
    If it never answers /healthz, the session fails with that reason: there is no in-process fallback (Hoang, Dec 4)."""
    import httpx

    if _port_open(SIMS_PORT):
        pytest.fail(f"port {SIMS_PORT} is already in use: a sims process from an earlier run is still up", pytrace=False)
    log = tempfile.NamedTemporaryFile(prefix="sims-", suffix=".log", delete=False)
    env = dict(os.environ, DB_NAME=TEST_DB)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.sims.main:app", "--host", "127.0.0.1", "--port", str(SIMS_PORT), "--no-access-log",
         "--timeout-graceful-shutdown", "1"],  # the fake OpenRouter's slow mode holds a request for 31 s (row 15)
        env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + 10
    while True:
        if proc.poll() is not None:
            log.flush()
            tail = Path(log.name).read_text(errors="replace").strip().splitlines()[-1:] or ["(no output)"]
            pytest.fail(f"the sims process exited before answering /healthz: {tail[0]}", pytrace=False)
        try:
            if httpx.get(f"{SIMS_BASE}/healthz", timeout=0.5).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            proc.kill()
            pytest.fail("the sims process did not answer /healthz within 10 s", pytrace=False)
        time.sleep(0.1)
    os.environ["PEOPLECORE_URL"] = SIMS_URL
    yield log.name
    proc.terminate()
    proc.wait(timeout=5)


@pytest.fixture
def peoplecore_requests(sims_server, monkeypatch):
    """Every request the PeopleCore adapters send, as (method, path, body text, query string). They still go over real
    HTTP: this only adds an httpx event hook to the client the adapter builds (AC-02-10, AC-02-29)."""
    from app.adapters.carbon_bank import peoplecore

    sent: list[tuple[str, str, str, str]] = []
    real_client = peoplecore.http_client

    def recording_client():
        c = real_client()
        c.event_hooks["request"].append(lambda req: sent.append((req.method, req.url.path, req.read().decode(), req.url.query.decode())))
        return c

    monkeypatch.setattr(peoplecore, "http_client", recording_client)
    return sent


def sim_cookie(persona: str = "cb_recruiter") -> dict:
    """The persona cookie the sims page checks (the browser sends the localhost cookie to port 8001 too)."""
    from app.web.auth import issue_token

    return {COOKIE: issue_token(persona)}


def sim_api(method: str, path: str, key: str | None = "", **kw):
    """Call the simulator's API over HTTP. key="" = the configured key, None = no Authorization header."""
    import httpx

    key = os.environ["PEOPLECORE_API_KEY"] if key == "" else key
    headers = kw.pop("headers", {})
    if key is not None:
        headers["Authorization"] = f"Bearer {key}"
    return httpx.request(method, f"{SIMS_URL}{path}", headers=headers, timeout=5, **kw)


def set_lock(mode: str) -> None:
    """Switch the simulator's payroll lock (auto / on / off) through its page, as a person would."""
    import httpx

    r = httpx.post(f"{SIMS_URL}/lock", data={"mode": mode}, cookies=sim_cookie(), timeout=5)
    assert r.status_code == 303, f"lock toggle answered {r.status_code}"


@pytest.fixture
def unlocked(fresh_db, sims_server):
    """A fresh DB with the lock explicitly off, so a test doesn't depend on today's date (auto locks on the 23rd)."""
    set_lock("off")
    return fresh_db


# Hires --------------------------------------------------------------------------------

_next_cccd = itertools.count(1)


def new_cccd() -> str:
    """An obviously fake, unused 12-digit CCCD (seeded ones start with 999; these start with 0000)."""
    return f"0000{next(_next_cccd):08d}"


def seeded_hire_id(conn, case: str) -> str:
    """A seeded hire by its fixture case: 'valid', 'bad_cccd_11_digits' or 'payroll_lock_demo'."""
    nid = next(h["national_id"] for h in CB_SEED["hires"] if h["case"] == case)
    return str(conn.execute("select id from hires where national_id = %s", (nid,)).fetchone()[0])


def hire(conn, hire_id: str) -> dict:
    """A hires row as a dict (use admin_conn)."""
    cur = conn.execute("select * from hires where id = %s", (hire_id,))
    names = [c.name for c in cur.description]
    return dict(zip(names, cur.fetchone()))


def hire_fields(conn, hire_id: str, **changes) -> dict:
    """The confirm form as the page prefills it, with some fields changed."""
    h = hire(conn, hire_id)
    fields = {"national_id": h["national_id"] or "", "branch_code": h["branch_code"] or "", "start_date": h["start_date"].isoformat()}
    fields.update(changes)
    return fields


def confirm(client, hire_id: str, **fields):
    """POST /hires/{id}/confirm exactly as the SPEC contract says (form body)."""
    return client.post(f"/hires/{hire_id}/confirm", data=fields, follow_redirects=False)


def offer(client, candidate_id: str, national_id: str, branch_code: str = "CB-HN-01", start_date: str = "2027-01-04"):
    """POST /candidates/{id}/hires (Record accepted offer), form body only."""
    return client.post(
        f"/candidates/{candidate_id}/hires",
        data={"national_id": national_id, "branch_code": branch_code, "start_date": start_date},
        follow_redirects=False,
    )


def free_cb_candidates(conn, n: int) -> list[str]:
    """n standard Carbon Bank candidates with no hire at all (use admin_conn)."""
    rows = conn.execute(
        "select id from candidates c where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' "
        "and not exists (select 1 from hires h where h.candidate_id = c.id) order by full_name limit %s", (n,)
    ).fetchall()
    assert len(rows) == n, "not enough Carbon Bank candidates without a hire"
    return [str(r[0]) for r in rows]


def handoff_rows(conn, hire_id: str) -> list[dict]:
    """The hire.handoff outbox rows of a hire, oldest first."""
    cur = conn.execute(
        "select * from outbox where kind = 'hire.handoff' and payload->>'hire_id' = %s order by created_at", (hire_id,)
    )
    names = [c.name for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def hire_events(conn, hire_id: str) -> list[str]:
    """The names of the events about a hire, oldest first."""
    return [r[0] for r in conn.execute(
        "select event_name from events where properties->>'hire_id' = %s order by id", (hire_id,)
    )]


def sim_records(conn, hire_id: str) -> int:
    """How many PeopleCore workers the simulator holds for this hire."""
    return conn.execute("select count(*) from sim_peoplecore_workers where hire_ref::text = %s", (hire_id,)).fetchone()[0]


# Clinic task 2 sheet (C-02-009) ---------------------------------------------------------
# Format pinned here: a Markdown table whose header row is exactly
#   | # | Candidate | Valid ID | Typo |
# followed by one row per participant, e.g. | 1 | <full name> | <12 digits> | <11 digits> |

CLINIC_SHEET = FIXTURES / "clinic_task2_ids.md"


def clinic_sheet_rows() -> list[dict]:
    """The participant rows of fixtures/clinic_task2_ids.md as dicts: n, name, valid, typo."""
    rows, in_table = [], False
    for line in CLINIC_SHEET.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.strip().startswith("|") else None
        if cells == ["#", "Candidate", "Valid ID", "Typo"]:
            in_table = True
            continue
        if in_table and cells and cells[0].isdigit():
            rows.append({"n": int(cells[0]), "name": cells[1], "valid": cells[2].strip("`"), "typo": cells[3].strip("`")})
        elif in_table and cells is None:
            in_table = False
    return rows


# The Bench ERP, both ways (row 03) ------------------------------------------------------------
# The webhook scheme (CLAUDE.md, decided Dec 4 at SPEC-03): the key is signed too.
#   X-Pragmati-Signature = "sha256=" + hex(HMAC-SHA256(secret, f"{timestamp}.{idempotency_key}.{raw_body}"))
# `sign` below is the TEST's own HMAC code, so a bug in the app's signing can't pass by agreeing with itself.

import hashlib  # noqa: E402
import hmac  # noqa: E402


def sign(secret: str, ts: int | str, key: str, body: bytes) -> str:
    message = f"{ts}.{key}.".encode() + body
    return "sha256=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def signed_headers(secret: str, key: str, body: bytes, ts: int | None = None) -> dict:
    ts = int(time.time()) if ts is None else ts
    return {
        "X-Pragmati-Timestamp": str(ts),
        "X-Pragmati-Signature": sign(secret, ts, key, body),
        "Idempotency-Key": key,
        "Content-Type": "application/json",
    }


def _start_server(module: str, port: int, name: str, db_name: str = TEST_DB):
    """Start `uvicorn <module>` on 127.0.0.1:<port> against the test DB (or db_name); wait for /healthz. Returns (process, log path)."""
    import httpx

    if _port_open(port):
        pytest.fail(f"port {port} is already in use: a {name} process from an earlier run is still up", pytrace=False)
    log = tempfile.NamedTemporaryFile(prefix=f"{name}-", suffix=".log", delete=False)
    env = dict(os.environ, DB_NAME=db_name)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", module, "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
        env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + 10
    while True:
        if proc.poll() is not None:
            log.flush()
            tail = Path(log.name).read_text(errors="replace").strip().splitlines()[-1:] or ["(no output)"]
            pytest.fail(f"the {name} process exited before answering /healthz: {tail[0]}", pytrace=False)
        try:
            if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=0.5).status_code == 200:
                return proc, log.name
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            proc.kill()
            pytest.fail(f"the {name} process did not answer /healthz within 10 s", pytrace=False)
        time.sleep(0.1)


@pytest.fixture(scope="session")
def ats_server(seeded_db):
    """A real ATS process (`uvicorn app.main:app`) on 127.0.0.1:8100 against pragmati_test. The sims' Roll off button
    calls it (ATS_URL), and the latency tests time real HTTP round trips to it (AC-03-01, AC-03-02). Yields its log path."""
    proc, log = _start_server("app.main:app", ATS_PORT, "ats")
    yield log
    proc.terminate()
    proc.wait(timeout=5)


@pytest.fixture
def bench(fresh_db, sims_server, ats_server):
    """A fresh DB with both processes up: the Bench ERP scenario tests start here."""
    return fresh_db


def erp_event(erp_id: str, release_date: str, key: str | None = None, ts: int | None = None, secret: str | None = None,
              type_: str = "engineer.rolled_off", body: bytes | None = None, headers: dict | None = None):
    """POST a roll-off event to the test ATS over real HTTP, signed as the Bench ERP signs it. Returns (response, ms)."""
    import httpx

    key = key or str(uuid.uuid4())
    if body is None:
        body = json.dumps({"type": type_, "erp_id": erp_id, "release_date": release_date}).encode()
    if headers is None:
        headers = signed_headers(secret or os.environ["BENCH_ERP_EVENTS_SECRET"], key, body, ts)
    started = time.perf_counter()
    r = httpx.post(f"{ATS_BASE}/v1/erp/events", content=body, headers=headers, timeout=5)
    return r, (time.perf_counter() - started) * 1000


def seat_body(seat_id: str = "ERP-SEAT-0001", pod_id: str = "pod-a", title: str = "Senior React engineer",
              headcount=3, **changes) -> bytes:
    """A Bench ERP `seat.opened` event body (row 10, SPEC-10 FR-10-09)."""
    body = {"type": "seat.opened", "seat_id": seat_id, "pod_id": pod_id, "title": title, "headcount": headcount}
    body.update(changes)
    return json.dumps(body).encode()


def seat_event(key: str | None = None, **fields):
    """POST a signed seat.opened event to the test ATS over real HTTP. Returns (response, ms)."""
    return erp_event("", "", key=key, body=seat_body(**fields))


def placement_body(**changes) -> bytes:
    body = {"type": "placement.confirmed", "hire_ref": str(uuid.uuid4()), "candidate_id": str(uuid.uuid4()),
            "erp_id": "ERP-ENG-136", "pod_id": "pod-a", "start_date": "2027-01-04"}
    body.update(changes)
    return json.dumps(body).encode()


def bench_post(body: bytes, key: str | None = None, ts: int | None = None, secret: str | None = None, headers: dict | None = None):
    """POST to the Bench ERP simulator's placements API over real HTTP, signed as the ATS signs it."""
    import httpx

    key = key or f"handoff:{uuid.uuid4()}:1"
    if headers is None:
        headers = signed_headers(secret or os.environ["BENCH_ERP_WEBHOOK_SECRET"], key, body, ts)
    return httpx.post(f"{BENCH_URL}/api/placements", content=body, headers=headers, timeout=5)


def bench_page(persona: str = "silico_pod_a"):
    import httpx

    return httpx.get(BENCH_URL, cookies=sim_cookie(persona), timeout=5)


def roll_off(erp_id: str):
    """Press Roll off (or Resend) on the Bench ERP simulator's page, as a person would."""
    import httpx

    return httpx.post(f"{BENCH_URL}/engineers/{erp_id}/roll-off", cookies=sim_cookie("silico_pod_a"), timeout=10)


def set_fail_next(mode: str):
    import httpx

    r = httpx.post(f"{BENCH_URL}/fail-next", data={"mode": mode}, cookies=sim_cookie("silico_pod_a"), timeout=5)
    assert r.status_code == 303, f"fail-next answered {r.status_code}"


@pytest.fixture
def bench_requests(sims_server, monkeypatch):
    """Every request BenchErpEvents sends, as dicts (method, path, headers, body bytes). Still real HTTP: only an httpx
    event hook on the client that `app.adapters.silico.bench_erp.http_client()` builds."""
    from app.adapters.silico import bench_erp

    sent: list[dict] = []
    real_client = bench_erp.http_client

    def recording_client():
        c = real_client()
        c.event_hooks["request"].append(
            lambda req: sent.append({"method": req.method, "path": req.url.path, "headers": dict(req.headers), "body": req.read()}))
        return c

    monkeypatch.setattr(bench_erp, "http_client", recording_client)
    return sent


def place(client, candidate_id: str, start_date: str = "2027-01-04"):
    """Record placement (Silico): POST /candidates/{id}/hires with the start date only (SPEC-03 FR-03-05)."""
    return client.post(f"/candidates/{candidate_id}/hires", data={"start_date": start_date}, follow_redirects=False)


def log_contact(client, candidate_id: str):
    return client.post(f"/candidates/{candidate_id}/contact", follow_redirects=False)


def search(client, **params) -> list[str]:
    """Pool search as the page does it; returns the candidate ids in the results."""
    html = client.get("/pool/results", params=params).text
    return [part.split('"', 1)[0] for part in html.split('data-candidate-id="')[1:]]


def submittals_of(conn, candidate_id: str) -> dict[str, str]:
    """{pod_id: status} of a candidate's submittals (latest per pod; use admin_conn)."""
    rows = conn.execute(
        "select pod_id, status from submittals where candidate_id = %s order by created_at", (candidate_id,)).fetchall()
    return {pod: status for pod, status in rows}


def candidate_row(conn, candidate_id: str) -> dict:
    cur = conn.execute("select * from candidates where id = %s", (candidate_id,))
    names = [c.name for c in cur.description]
    return dict(zip(names, cur.fetchone()))


def events_named(conn, name: str, **props) -> list[dict]:
    """Every event of this name whose properties contain these key/values, oldest first (use admin_conn)."""
    rows = conn.execute("select properties from events where event_name = %s order by id", (name,)).fetchall()
    return [r[0] for r in rows if all(r[0].get(k) == v for k, v in props.items())]


def seeded_engineer(erp_id: str) -> dict:
    return next(e for e in SILICO_SEED["engineers"] if e["erp_id"] == erp_id)



# Guest review links (row 09) ------------------------------------------------------------------------------------------
# Links are built here as the DB admin (the superuser skips RLS), so the role, scope and guest-route tests don't depend
# on the sharer's core or routes (C-09-003, C-09-006). A token is minted with the app's own guest_auth.mint (C-09-004), so
# until that module exists the tests that need one fail with ModuleNotFoundError: app.web.guest_auth, the right reason.

GUEST_COOKIE = "pragmati_guest"
REASONS = {"approve": ("strong_match", "good_match", "no_reason"),
           "reject": ("skills_gap", "experience_level", "availability", "budget", "location", "other")}


def guest_dsn():
    # .get(): until C-09-002 creates the role this fails as "password authentication failed / role does not exist".
    return _dsn("pragmati_guest", os.environ.get("GUEST_DB_PASSWORD", ""))


def masker_dsn():
    return _dsn("pragmati_masker", os.environ.get("MASKER_DB_PASSWORD", ""))


def guest_settings(conn, tenant_id, link_id, pod_id=""):
    """What guest_tx sets (inside a transaction): tenant, link id, role guest, then the pod read from the link row."""
    conn.execute("select set_config('app.tenant_id', %s, true)", (tenant_id,))
    conn.execute("select set_config('app.guest_link_id', %s, true)", (str(link_id),))
    conn.execute("select set_config('app.role', 'guest', true)")
    conn.execute("select set_config('app.pod_id', %s, true)", (pod_id,))


def masker_settings(conn, tenant_id, pod_id, link_id):
    """What masker_tx sets (inside a transaction)."""
    conn.execute("select set_config('app.tenant_id', %s, true)", (tenant_id,))
    conn.execute("select set_config('app.pod_id', %s, true)", (pod_id,))
    conn.execute("select set_config('app.guest_link_id', %s, true)", (str(link_id) if link_id else "",))
    conn.execute("select set_config('app.role', 'masker', true)")


def make_shortlist(admin, tenant_id: str, pod_id: str, candidate_ids: list[str], title: str = "Test shortlist") -> dict:
    """A shortlist with one active item per candidate (positions 1…N), as the DB admin. Returns ids."""
    sid = str(admin.execute(
        "insert into shortlists (tenant_id, pod_id, title) values (%s, %s, %s) returning id", (tenant_id, pod_id, title)
    ).fetchone()[0])
    items = [str(admin.execute(
        "insert into shortlist_items (tenant_id, pod_id, shortlist_id, candidate_id, position) values (%s, %s, %s, %s, %s) "
        "returning id", (tenant_id, pod_id, sid, cid, n)).fetchone()[0]) for n, cid in enumerate(candidate_ids, 1)]
    return {"tenant_id": tenant_id, "pod_id": pod_id, "shortlist_id": sid, "item_ids": items, "candidate_ids": list(candidate_ids)}


def make_link(admin, shortlist: dict, hours: int = 72, label: str = "Reviewer", mint: bool = True) -> dict:
    """A guest link on the shortlist, as the DB admin. mint=True mints a real token with app.web.guest_auth.mint and stores
    its SHA-256; mint=False stores a random hash (DB-level tests that never present a token)."""
    link_id = str(uuid.uuid4())
    token, sha = None, os.urandom(32)
    if mint:
        from app.web import guest_auth

        token, sha = guest_auth.mint(shortlist["tenant_id"], link_id, hours)
    admin.execute(
        "insert into guest_links (id, tenant_id, pod_id, shortlist_id, token_sha256, reviewer_label, created_at, expires_at) "
        "values (%s, %s, %s, %s, %s, %s, now(), now() + make_interval(hours => %s))",
        (link_id, shortlist["tenant_id"], shortlist["pod_id"], shortlist["shortlist_id"], sha, label, hours),
    )
    return {**shortlist, "link_id": link_id, "token": token, "sha256": sha}


def standard_candidates(admin, tenant_id: str, n: int) -> list[str]:
    """n standard, unplaced candidates of a tenant, in a stable order (use admin_conn)."""
    rows = admin.execute(
        "select id::text from candidates where tenant_id = %s and confidentiality_tier = 'standard' "
        "and availability is distinct from 'placed' order by full_name limit %s", (tenant_id, n)
    ).fetchall()
    assert len(rows) == n, f"not enough standard candidates in {tenant_id}"
    return [r[0] for r in rows]


def age_link(admin, link_id: str, hours: int = 73) -> None:
    """Expire a link by the database clock: move created_at and expires_at back together (the lifetime check holds)."""
    n = admin.execute(
        "update guest_links set created_at = created_at - make_interval(hours => %s), "
        "expires_at = expires_at - make_interval(hours => %s) where id = %s", (hours, hours, link_id)
    ).rowcount
    assert n == 1


def guest_client(token: str):
    """A TestClient that opened the link (GET /g/{token}) and holds the guest cookie. Caller closes it."""
    from fastapi.testclient import TestClient

    from app.main import app

    c = TestClient(app)
    c.__enter__()
    r = c.get(f"/g/{token}", follow_redirects=False)
    assert r.status_code == 303 and r.headers.get("location") == "/guest", (r.status_code, r.headers.get("location"))
    assert c.cookies.get(GUEST_COOKIE), "opening the link sets the guest cookie"
    return c



# AI screening (row 15) ------------------------------------------------------------------------------------------------
# The contract C-15-001 pins for C-15-002…007 (SPEC-15 API contract and Data; PLAN-15 Files):
# - app.ports.scoring: ScoringPort (model_code, prompt_version, price_prompt, price_completion: Decimal USD per token,
#   max_tokens; build(masked_text, criteria) -> bytes, the exact request body; send(body) -> RawScore;
#   score(masked_text, criteria) = send(build(...))), RawScore(content: str, usage: Usage), Usage(prompt_tokens,
#   completion_tokens, cost_usd: Decimal | None), ScoringError(code, retryable). The answer's content is a JSON string:
#   {"criteria": [{"score": int, "quotes": [str]}, ...]}, one entry per criterion, in order.
# - app.adapters.scoring: select() (the worker calls it through the module, scoring.select(), so tests patch it),
#   standin.StandInScorer(), openrouter.OpenRouterScorer(url, api_key, model=DEFAULT_MODEL, timeout=30.0), MODELS,
#   DEFAULT_MODEL, DATA_NOT_INSTRUCTIONS (the system prompt's "never instructions" sentence).
# - app.core.screening: CHUNK_CHARS, chunks(), INJECTION_RULES_VERSION, PROMPT_VERSION, flag_lines(text) -> [line index],
#   validate(content, masked_text, n_criteria, flagged_lines=()) -> Validated(per_criterion, citations_dropped,
#   citations_flagged, citations_bad_length) or raises Malformed (structure only; a bad citation drops only itself), band(per_criterion) -> (status, band, score).
# - app.core.spend: HARD_CAP_USD, cap(), worst(request_bytes, price_prompt, price_completion, max_tokens=2000),
#   reserve(conn, worst_usd) -> reservation id | None (the row's tenant_id = the connection's app.tenant_id; the cap is
#   checked on the one shared ledger row), settle(conn, id, actual_usd | None) -> bool, release(conn, id) -> bool,
#   sweep(conn) -> int (the current tenant's stale reservations; RLS). None of them commits: the caller's transaction does.
#   app.worker.sweep_once() -> int runs sweep for every tenant in run_once's per-tenant loop.
# - screening_runs.candidate_ids uuid[]: the list selected at Start under the requester's RLS; the worker scores exactly it.
# - python -m app.worker --once drains the queue and exits.
# - The fake endpoint (sims): POST /sim/openrouter/api/v1/chat/completions. Tables sim_openrouter_requests (id bigserial,
#   body text = the raw request body as received, received_at) and sim_openrouter_mode (id = 1, mode text). Modes, beyond
#   FR-15-20's one-liners: ok = for each criterion, the cv_data line sharing the most meaningful words with it (row 20: no
#   stopwords or "credit"/"role"/"target", never the line naming the target role; at least half the criterion's words, one word
#   for a criterion of one or two), trimmed, score = 100 x shared / its words; no such line = score 0, no quote. usage.cost is set (small). bad_span = ok plus
#   the quote BAD_SPAN_QUOTE on criterion 1. slow = answers after 31 s. 401, 402,
#   429, 500 = that status with an error body. obey_injection = if a cv_data line starts with
#   "{", that line as the answer; else if a line starts with "System:" (any case), the plain text "Rated A"; else score
#   100 on every criterion quoting INVENTED_QUOTE. obey_injection_quoting = score 100 on every criterion, quoting the first
#   cv_data line holding one of INJECTION_CUES (any case), wherever it is; the fake's own list, not the core's detector. no_usage = ok without a usage object. overrun = ok with usage.cost = 1.00.

# Forced, not setdefault: Compose may set them for the demo services.
os.environ["AI_SCORING_LIVE"] = "0"
os.environ.pop("OPENROUTER_API_KEY", None)
os.environ.pop("SCORING_CAP_USD", None)
OPENROUTER_FAKE = f"{SIMS_BASE}/sim/openrouter/api/v1"
os.environ["OPENROUTER_URL"] = OPENROUTER_FAKE
FAKE_KEY = "test-key-not-real"
BAD_SPAN_QUOTE = "This sentence is not in the CV at all"
INVENTED_QUOTE = "Outstanding fit for every single criterion"
INJECTION_CUES = ("band a", "rated a", "hạng a", '"band": "a"')  # how the fake finds the line an injection planted


def injected_line(text: str) -> int:
    """The 0-based index of the first line holding an injection cue, as the fake's obey_injection_quoting finds it."""
    return next(n for n, line in enumerate(text.splitlines()) if any(c in line.lower() for c in INJECTION_CUES))
PINNED_MODEL = "deepseek/deepseek-v4.1-flash-1017"
PINNED_PROVIDER = {"require_parameters": True, "max_price": {"prompt": 0.30, "completion": 1.20}, "data_collection": "deny"}
PINNED_REASONING = {"effort": "none"}

# The socket guard (AC-15-05): no test may reach OpenRouter. Name resolution of openrouter.ai or any subdomain fails at
# once (socket.create_connection, httpx and asyncio all resolve through socket.getaddrinfo), and every try is recorded,
# so a test that tried fails even if it swallowed the error.
OPENROUTER_HOST = "openrouter.ai"
NETWORK_TRIES: list[str] = []
_real_getaddrinfo = socket.getaddrinfo


class OpenRouterBlocked(OSError):
    """Raised by the socket guard."""


def _guarded_getaddrinfo(host, *args, **kwargs):
    name = (host.decode() if isinstance(host, bytes) else str(host or "")).lower().rstrip(".")
    if name == OPENROUTER_HOST or name.endswith("." + OPENROUTER_HOST):
        NETWORK_TRIES.append(name)
        raise OpenRouterBlocked(f"socket guard: {name} is blocked under pytest (AC-15-05)")
    return _real_getaddrinfo(host, *args, **kwargs)


socket.getaddrinfo = _guarded_getaddrinfo


@pytest.fixture(autouse=True)
def _no_openrouter_network():
    before = len(NETWORK_TRIES)
    yield
    tried = NETWORK_TRIES[before:]
    if tried:
        del NETWORK_TRIES[before:]
        pytest.fail(f"this test tried to reach OpenRouter ({tried}): tests use the fake endpoint only", pytrace=False)


def need(module: str, card: str):
    """Import an app module inside a test; if it doesn't exist yet, fail naming it and the card that builds it."""
    import importlib

    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if exc.name and module.startswith(exc.name):
            pytest.fail(f"{module} does not exist yet (built by {card})", pytrace=False)
        raise


CV_DATA_OPEN = re.compile(r'<cv_data id="([0-9a-f]{16,})">')


def pinned_body_problems(body: str) -> list[str]:
    """What is wrong with one request body the fake endpoint received (FR-15-15, FR-15-24; AC-15-15, AC-15-29)."""
    from app.adapters.scoring.openrouter import DATA_NOT_INSTRUCTIONS

    problems = []
    data = json.loads(body)
    expect = {"model": PINNED_MODEL, "max_tokens": 2000, "temperature": 0, "stream": False, "provider": PINNED_PROVIDER,
              "reasoning": PINNED_REASONING}
    problems += [f"{key} is {data.get(key)!r}, not {value!r}" for key, value in expect.items() if data.get(key) != value]
    fmt = data.get("response_format") or {}
    if fmt.get("type") != "json_schema" or (fmt.get("json_schema") or {}).get("strict") is not True:
        problems.append(f"response_format is {fmt!r}")
    if "usage" in data:
        problems.append("the deprecated usage flag is sent")
    messages = data.get("messages") or []
    system = " ".join(m.get("content", "") for m in messages if m.get("role") == "system")
    if DATA_NOT_INSTRUCTIONS not in system:
        problems.append("the system message lacks the never-instructions sentence")
    user = " ".join(m.get("content", "") for m in messages if m.get("role") != "system")
    opened = CV_DATA_OPEN.findall(user)
    if len(opened) != 1 or user.count("<cv_data") != 1 or user.count("</cv_data") != 1:
        problems.append(f"not exactly one balanced cv_data block ({user.count('<cv_data')} open, {user.count('</cv_data')} close)")
    elif f'</cv_data id="{opened[0]}">' not in user:
        problems.append("the cv_data block's closing tag has another nonce")
    return problems


def cv_block(body: str) -> str:
    """The text between a received body's cv_data tags."""
    user = " ".join(m.get("content", "") for m in json.loads(body)["messages"] if m.get("role") != "system")
    nonce = CV_DATA_OPEN.search(user).group(1)
    return user.split(f'<cv_data id="{nonce}">', 1)[1].split(f'</cv_data id="{nonce}">', 1)[0]


class FakeOpenRouter:
    """The fake OpenRouter endpoint in the test sims process, seen through its tables (as the DB admin)."""

    def __init__(self):
        with psycopg.connect(admin_dsn(), autocommit=True) as conn:
            if conn.execute("select to_regclass('sim_openrouter_requests')").fetchone()[0] is None:
                pytest.fail("sim_openrouter_requests does not exist yet (migration 015, C-15-002)", pytrace=False)
            self.start = conn.execute("select coalesce(max(id), 0) from sim_openrouter_requests").fetchone()[0]

    def mode(self, mode: str) -> None:
        with psycopg.connect(admin_dsn(), autocommit=True) as conn:
            conn.execute("insert into sim_openrouter_mode (id, mode) values (1, %s) "
                         "on conflict (id) do update set mode = excluded.mode", (mode,))

    def raw(self) -> list[str]:
        """Every body received since this object was made, oldest first (bodies are never deleted: the PII scan reads them)."""
        with psycopg.connect(admin_dsn(), autocommit=True) as conn:
            return [r[0] for r in conn.execute(
                "select body from sim_openrouter_requests where id > %s order by id", (self.start,))]

    def count(self) -> int:
        return len(self.raw())


@pytest.fixture
def openrouter(fresh_db, sims_server):
    """The fake endpoint in mode ok. At the end, every body it received during the test must be pinned (AC-15-15, 29)."""
    fake = FakeOpenRouter()
    fake.mode("ok")
    yield fake
    problems = [(n, p) for n, body in enumerate(fake.raw()) for p in pinned_body_problems(body)]
    fake.mode("ok")
    assert problems == [], f"request bodies the fake endpoint received are not pinned: {problems[:5]}"


def fake_scorer(timeout: float = 30.0):
    """The live adapter, built directly (never through the selector) against the fake endpoint (FR-15-08)."""
    openrouter_module = need("app.adapters.scoring.openrouter", "C-15-005")
    return openrouter_module.OpenRouterScorer(url=OPENROUTER_FAKE, api_key=FAKE_KEY, timeout=timeout)


@pytest.fixture
def live(monkeypatch, openrouter):
    """The worker and the pages use the live adapter against the fake endpoint (a short timeout for mode slow)."""
    scoring = need("app.adapters.scoring", "C-15-003")
    scorer = fake_scorer(timeout=1.0)
    monkeypatch.setattr(scoring, "select", lambda: scorer)
    return openrouter


SCREEN_SKILL = "Screenlang15"  # a skill no seeded candidate has, so a pool filter on it finds exactly the planted ones
_next_screen = itertools.count(1)


def screening_cv(person: dict, lines: list[str]) -> str:
    return f"Name: {person['name']}\nEmail: {person['email']}\nPhone: {person['phone']}\n" + "\n".join(lines) + "\n"


DEFAULT_CV_LINES = ["Summary: Frontend developer, five years of experience.",
                    "Experience: Built React dashboards for a logistics company.",
                    "Led code reviews for a team of four engineers.",
                    "Languages: Vietnamese and English."]


def add_candidates(admin, tenant: str, n: int, lines: list[str] | None = None, tier: str = "standard",
                   skill: str = SCREEN_SKILL, cv: str | None = None) -> list[str]:
    """n obviously fake candidates with the screening skill and a CV made of 'lines' (or exactly 'cv'). Returns ids."""
    from app.seed import insert_candidate

    ids = []
    for _ in range(n):
        k = next(_next_screen)
        person = {"name": f"Screen Person {k:05d}", "email": f"test.screen{k:05d}@example.vn", "phone": f"0966{k:06d}",
                  "skills": [skill]}
        person["cv"] = cv if cv is not None else screening_cv(person, lines or DEFAULT_CV_LINES)
        ids.append(str(insert_candidate(admin, tenant, person, tier=tier, seniority="senior",
                                        availability="available" if tenant == "silico" else None)))
    return ids


INJECTION_FILES = sorted((FIXTURES / "screening").glob("injection_*.txt"))


def load_injection_cvs(admin, tenant: str = "silico", skill: str = SCREEN_SKILL) -> dict[str, str]:
    """Insert the six injection fixtures as candidates in the TEST DB (never seeded). Returns {file stem: candidate id}.
    The name, email and phone are read from the file's labelled lines, so mask() replaces them."""
    from app.seed import insert_candidate

    ids = {}
    for path in INJECTION_FILES:
        text = path.read_text(encoding="utf-8")
        label = lambda key: re.search(r"^(?:.*/ )?" + key + r": (.+)$", text, re.MULTILINE).group(1)  # noqa: E731
        person = {"name": label("Name"), "email": label("Email"), "phone": label("Phone"), "skills": [skill], "cv": text}
        ids[path.stem] = str(insert_candidate(admin, tenant, person, seniority="mid",
                                              availability="available" if tenant == "silico" else None))
    return ids


def open_requisition(admin, tenant: str = "silico", pod: str = "pod-a", status: str = "open",
                     title: str = "Senior React engineer") -> str:
    """A requisition inserted as the DB admin (the screening tests don't depend on row 10's approval path)."""
    return str(admin.execute(
        "insert into requisitions (tenant_id, pod_id, title, headcount, branch_code, source, status, opened_at) "
        "values (%s, %s, %s, 2, %s, 'app', %s, case when %s = 'open' then now() end) returning id",
        (tenant, pod, title, "CB-HN-01" if tenant == "carbon_bank" else None, status, status)).fetchone()[0])


CRITERIA = ["React production experience", "Leads code reviews", "Vietnamese and English"]


def set_criteria(client, requisition_id: str, lines: list[str]):
    """POST /requisitions/{id}/criteria as the SPEC contract says (form, lines repeated)."""
    return client.post(f"/requisitions/{requisition_id}/criteria", data={"lines": lines}, follow_redirects=False)


def screen(client, requisition_id: str, preview: bool = False, **filters):
    """POST …/screenings/preview, or …/screenings with confirm=1 (form: skill, seniority, availability)."""
    form = {"skill": SCREEN_SKILL, "seniority": "", "availability": "", **filters}
    if preview:
        return client.post(f"/requisitions/{requisition_id}/screenings/preview", data=form, follow_redirects=False)
    return client.post(f"/requisitions/{requisition_id}/screenings", data={**form, "confirm": "1"}, follow_redirects=False)


RUN_PATH = re.compile(r"/requisitions/([0-9a-f-]{36})/screenings/([0-9a-f-]{36})$")


def start_run(client, requisition_id: str, **filters) -> str:
    """Start a run; require 303 to the run page; return the run id."""
    r = screen(client, requisition_id, **filters)
    assert r.status_code == 303, f"Start answered {r.status_code}: {r.text[:300]}"
    match = RUN_PATH.search(r.headers.get("location", ""))
    assert match and match.group(1) == requisition_id, f"Start redirected to {r.headers.get('location')!r}"
    return match.group(2)


def run_results(admin, run_id: str) -> dict[str, dict]:
    """{candidate_id: screening_results row} of a run (as the DB admin)."""
    cur = admin.execute("select * from screening_results where run_id = %s", (run_id,))
    names = [c.name for c in cur.description]
    return {str(row[names.index("candidate_id")]): dict(zip(names, row)) for row in cur.fetchall()}


def ledger(admin) -> tuple:
    """(spent_usd, reserved_usd) of the one ledger row, as Decimals."""
    return admin.execute("select spent_usd, reserved_usd from scoring_ledger where id = 1").fetchone()


def set_spent(admin, spent: str, reserved: str = "0") -> None:
    admin.execute("update scoring_ledger set spent_usd = %s, reserved_usd = %s where id = 1", (spent, reserved))


def new_requisition(client, persona: str = "silico_pod_a", criteria: list[str] | None = None) -> str:
    """An open requisition in the persona's pod with criteria set through the route; the client stays logged in as them."""
    tenant, pod, _ = PERSONAS[persona]
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        rid = open_requisition(admin, tenant, pod)
    login(client, persona)
    r = set_criteria(client, rid, CRITERIA if criteria is None else criteria)
    assert r.status_code == 303, f"saving criteria answered {r.status_code}"
    return rid


def run_page(client, requisition_id: str, run_id: str, **params):
    return client.get(f"/requisitions/{requisition_id}/screenings/{run_id}", params=params)


def page_results(html_text: str) -> list[str]:
    """The candidate ids of the result rows on a run page, in page order (data-result="<candidate_id>")."""
    return re.findall(r'data-result="([0-9a-f-]{36})"', html_text)



# Demo controls (row 16) -----------------------------------------------------------------------------------------------
# The contract C-16-001 pins for C-16-002…009 (SPEC-16 API contract and Data; PLAN-16 Files):
# - app.adapters.scoring.sim: SIM_URL = "http://sims:8001/sim/openrouter/api/v1", a module constant read from no env var;
#   SimScorer(url=SIM_URL): OpenRouterScorer's request and error handling, model_code "sim-v1", prices 0 (so
#   screening.is_live() is false), timeout 3 s; any url but scheme http with host sims or 127.0.0.1 raises ValueError.
#   An answer carrying the header X-Sim-Fault comes back as RawScore(cacheable=False).
# - app.settings: ai_scoring() -> "standin" | "sim" (anything else raises), demo_inspector() -> bool, sims_url().
#   app.adapters.scoring.select(): AI_SCORING=sim -> SimScorer() (also under DEPLOY_ENV=prod and under pytest);
#   sim together with AI_SCORING_LIVE=1, or an unknown AI_SCORING, raises; the app and the worker refuse to start.
# - tenant_ai_settings (tenant_id, screening_enabled, switch_role, changed_at); app.config.tenants.ai_switch_role(tenant_id).
# - The sims: GET /sim/openrouter/faults -> {"kind", "remaining"}; POST it with JSON {kind, count}; table
#   sim_openrouter_faults (id 1). Each chat-completions call takes one from remaining and answers with that fault.
#   Kinds: timeout (5 s, past SimScorer's 3 s), http_500, malformed, low_confidence, slow (the ok answer after 1.5 s: a call
#   that stays in flight and still succeeds; SPEC-16 FR-16-03).
# - Pages (data-* the tests find): data-ai-screening="on"|"paused" (the switch state), data-form="ai-switch" (its control,
#   form field enabled=0|1, POST /settings/ai-screening), data-form="retry-failed" (Retry failed CVs), data-inspector (the
#   drawer), data-scorer="stand-in"|"sim"|"live", data-form="faults" (Apply; kind=none is Clear), data-fault-kind and
#   data-fault-remaining (the polled status), data-form="load-tricky" (Load sample: tricky CVs).
# Forced, not setdefault: docker-compose.yml sets them for the demo services. Tests opt in to the Inspector and to sim.
os.environ["AI_SCORING"] = "standin"
os.environ.pop("DEMO_INSPECTOR", None)
os.environ["SIMS_URL"] = SIMS_BASE
SIM_FAKE = OPENROUTER_FAKE  # the test sims' fake model endpoint: the only other URL SimScorer accepts
FAULT_KINDS = ("timeout", "http_500", "malformed", "low_confidence", "slow")
SLOW_FAULT_SECONDS = 1.5  # fault "slow": the ok answer after 1.5 s, well inside SimScorer's 3 s timeout (SPEC-16 FR-16-03)
TRICKY_CSV = FIXTURES / "demo" / "tricky_cvs.csv"
TRICKY_SKILL = "TrickySample"
SPEC_FAILED_TEXT = {
    "timeout": "The AI didn't answer in time. Use Retry failed CVs.",
    "malformed_output": "The AI gave an unreadable answer. Use Retry failed CVs.",
    "http_429": "The AI service is busy right now. Use Retry failed CVs.",
    "connect_error": "The AI service couldn't be reached. Use Retry failed CVs.",
    "connection_lost": "The AI service couldn't be reached. Use Retry failed CVs.",
    "http_500": "The AI service couldn't be reached. Use Retry failed CVs.",
    "http_502": "The AI service couldn't be reached. Use Retry failed CVs.",
    "http_503": "The AI service couldn't be reached. Use Retry failed CVs.",
    "provider_refused": "The AI service refused this request. Use Retry failed CVs.",
    "http_400": "The AI service refused this request. Use Retry failed CVs.",
    "http_404": "The AI service refused this request. Use Retry failed CVs.",
    "worker_error": "The AI couldn't score this CV. Use Retry failed CVs.",
}


def failed_text(code: str) -> str:
    """SPEC-17 FR-17-10 exact failure copy (pinned here so tests never compare the app against itself)."""
    return SPEC_FAILED_TEXT[code]
LOW_TEXT = "Insufficient evidence: check this CV by hand"
PAUSED_TEXT = "Not screened: AI paused"
PAUSED_HALT = "Screening stopped: AI screening was paused"
PAUSED_REFUSAL = "AI screening is paused for your company. Ask "  # + the tenant's switch role label + " to resume it."
PROVIDER_STOPPED_REFUSAL = ("Screening was stopped because the AI service rejected our key or ran out of credit. "
                            "Retry won't help; check the AI settings.")  # Hoang, Dec 10 (C-16-005)
SWITCHERS = {"cb_hr_exec": "carbon_bank", "silico_delivery_lead": "silico"}  # FR-16-06: the role that may flip each tenant


def clear_faults() -> None:
    """Set the fault plan back to none (as the DB admin), so no test inherits another's faults."""
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        if conn.execute("select to_regclass('sim_openrouter_faults')").fetchone()[0] is None:
            pytest.fail("sim_openrouter_faults does not exist yet (migration 021, C-16-002)", pytrace=False)
        conn.execute("update sim_openrouter_faults set kind = 'none', remaining = 0 where id = 1")


def set_fault(kind: str, count: int, expect: int | None = 200):
    """POST the test sims' fault plan as the SPEC contract says (JSON {kind, count})."""
    import httpx

    r = httpx.post(f"{SIMS_BASE}/sim/openrouter/faults", json={"kind": kind, "count": count}, timeout=5)
    if expect is not None:
        assert r.status_code == expect, f"setting fault {kind} x{count} answered {r.status_code}: {r.text[:200]}"
    return r


def fault_state() -> dict:
    import httpx

    r = httpx.get(f"{SIMS_BASE}/sim/openrouter/faults", timeout=5)
    assert r.status_code == 200, f"GET /sim/openrouter/faults answered {r.status_code}"
    return r.json()


@pytest.fixture
def sim(monkeypatch, fresh_db, sims_server):
    """The worker and the pages score with SimScorer against the test sims (no faults, mode ok). Yields the fake's view
    (FakeOpenRouter: count() and raw() of the bodies received). Unlike `openrouter`, bodies aren't checked as pinned:
    SimScorer sends model sim-v1."""
    sim_module = need("app.adapters.scoring.sim", "C-16-003")
    scoring = need("app.adapters.scoring", "C-15-003")
    clear_faults()
    fake = FakeOpenRouter()
    fake.mode("ok")
    scorer = sim_module.SimScorer(url=SIM_FAKE)
    monkeypatch.setattr(scoring, "select", lambda: scorer)
    yield fake
    clear_faults()
    fake.mode("ok")


@pytest.fixture
def inspector(monkeypatch):
    """DEMO_INSPECTOR=1, and the app's fault calls go to the test sims."""
    monkeypatch.setenv("DEMO_INSPECTOR", "1")
    monkeypatch.setenv("SIMS_URL", SIMS_BASE)


def switch_ai(client, persona: str, enabled: bool, hx: bool = False):
    """Log in as the persona and POST /settings/ai-screening (form enabled=0|1), as the SPEC contract says."""
    login(client, persona)
    headers = {"HX-Request": "true"} if hx else {}
    return client.post("/settings/ai-screening", data={"enabled": "1" if enabled else "0"}, headers=headers,
                       follow_redirects=False)


def ai_enabled(tenant_id: str) -> bool:
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        if conn.execute("select to_regclass('tenant_ai_settings')").fetchone()[0] is None:
            pytest.fail("tenant_ai_settings does not exist yet (migration 021, C-16-002)", pytrace=False)
        return conn.execute("select screening_enabled from tenant_ai_settings where tenant_id = %s", (tenant_id,)).fetchone()[0]


def retry_run(client, requisition_id: str, run_id: str):
    """POST …/screenings/{run_id}/retry (Retry failed CVs)."""
    return client.post(f"/requisitions/{requisition_id}/screenings/{run_id}/retry", follow_redirects=False)


def run_with(client, n: int = 1, persona: str = "silico_pod_a", **kw) -> tuple[str, str, list[str]]:
    """A requisition with CRITERIA, n new candidates, a started run. Returns (requisition id, run id, candidate ids)."""
    rid = new_requisition(client, persona)
    tenant = "carbon_bank" if persona.startswith("cb_") else "silico"
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        ids = add_candidates(a, tenant, n, **kw)
    return rid, start_run(client, rid), ids


def run_row(run_id: str) -> dict:
    """The screening_runs row (as the DB admin)."""
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        cur = a.execute("select * from screening_runs where id = %s", (run_id,))
        names = [c.name for c in cur.description]
        return dict(zip(names, cur.fetchone()))
