"""Shared test setup.

Tests run against the real Postgres in Compose, but in a separate database
(`pragmati_test`) so running pytest never wipes the demo data in `pragmati`.
App modules are imported inside fixtures, not at the top of a file, so a
missing module fails one test instead of stopping collection.

Row 01 adds: `worker_conn`, `fresh_db`, `run_worker()` and the upload helpers.
"""

import csv
import io
import itertools
import os
import uuid
from pathlib import Path

# Must be set before any app module reads its settings.
os.environ["DB_NAME"] = "pragmati_test"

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


def set_persona(conn, tenant_id, pod_id, role):
    """Same settings the app's tenant_tx sets, for DB-level tests (inside a transaction)."""
    conn.execute("select set_config('app.tenant_id', %s, true)", (tenant_id,))
    conn.execute("select set_config('app.pod_id', %s, true)", (pod_id,))
    conn.execute("select set_config('app.role', %s, true)", (role,))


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


def assert_no_pii(where: str, skip: str | None = None) -> None:
    """Scan the database now. On a hit, fail and name the tests that ran since the last scan."""
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        hits = pii_scan.find_pii(conn)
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
    """Pick a persona in the header picker; the client keeps the cookie."""
    return client.post("/login", data={"persona": persona}, follow_redirects=False)


# The worker --------------------------------------------------------------------------


def make_due() -> bool:
    """Skip the retry wait: make every waiting outbox row due now. True if any was waiting."""
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        waiting = conn.execute(
            "update outbox set next_try_at = now() where status = 'pending' and next_try_at > now()"
        )
        return waiting.rowcount > 0


def run_worker(handlers=None, skip_backoff=False) -> int:
    """Run the worker loop in this process until nothing is due. Returns how many rows it handled.

    The interface this pins for C-01-004 (the real worker, `python -m app.worker`, uses the same):
      app.worker.run_once(handlers=None) -> int   one pass over every tenant: claim and process at
                                                  most one due outbox row per tenant; returns how
                                                  many rows it claimed. None = app.worker.HANDLERS.
      handlers = {kind: obj}, obj.run_job(conn, payload) and obj.on_dead(conn, payload)
    skip_backoff=True makes waiting rows due instead of sleeping (the retry tests).
    """
    from app import worker

    handled = 0
    for _ in range(1000):  # a guard, so a worker bug can't hang the run
        claimed = worker.run_once(handlers)
        handled += claimed
        if claimed or (skip_backoff and make_due()):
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
