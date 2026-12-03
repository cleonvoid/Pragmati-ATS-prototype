"""Shared test setup.

Tests run against the real Postgres in Compose, but in a separate database
(`pragmati_test`) so running pytest never wipes the demo data in `pragmati`.
App modules are imported inside fixtures, not at the top of a file, so a
missing module fails one test instead of stopping collection.
"""

import os

# Must be set before any app module reads its settings.
os.environ["DB_NAME"] = "pragmati_test"

import psycopg
import pytest

TEST_DB = "pragmati_test"
COOKIE = "pragmati_session"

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
def client(seeded_db):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


def login(client, persona):
    """Pick a persona in the header picker; the client keeps the cookie."""
    return client.post("/login", data={"persona": persona}, follow_redirects=False)
