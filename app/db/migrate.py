"""Roles and schema migrations.

Runs as the postgres superuser, but creates every object under
`SET ROLE pragmati_owner`, so the owner role owns the tables and the app
role (pragmati_app) owns nothing. A table owner would bypass RLS, which is
why the app must never be the owner.
"""

import time
from pathlib import Path

import psycopg
from psycopg import sql

from app import settings

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "db" / "migrations"


def wait_for_db(timeout_seconds: int = 30) -> None:
    """Retry until Postgres accepts connections. `docker compose restart` restarts every
    container at once (ignoring depends_on), so init can start before db is reachable."""
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            psycopg.connect(settings.admin_dsn("postgres"), connect_timeout=3).close()
            return
        except psycopg.OperationalError:
            if time.monotonic() > deadline:
                raise
            print("migrate: waiting for the database...", flush=True)
            time.sleep(1)


def ensure_database() -> None:
    """Create the database named by DB_NAME if it doesn't exist yet."""
    with psycopg.connect(settings.admin_dsn("postgres"), autocommit=True) as conn:
        found = conn.execute(
            "select 1 from pg_database where datname = %s", (settings.db_name(),)
        ).fetchone()
        if not found:
            conn.execute(sql.SQL("create database {}").format(sql.Identifier(settings.db_name())))


def ensure_roles(conn: psycopg.Connection) -> None:
    """Create the four roles if missing, and (re)state their attributes every time."""
    roles = [
        ("pragmati_owner", None),  # NOLOGIN: owns the tables, never connects
        ("pragmati_app", settings.app_db_password()),
        ("sim_role", settings.sim_db_password()),
        ("pragmati_worker", settings.worker_db_password()),  # the background worker (row 01)
    ]
    for name, password in roles:
        exists = conn.execute("select 1 from pg_roles where rolname = %s", (name,)).fetchone()
        if not exists:
            conn.execute(sql.SQL("create role {}").format(sql.Identifier(name)))
        login = (
            sql.SQL("login password {}").format(sql.Literal(password))
            if password
            else sql.SQL("nologin")
        )
        conn.execute(
            sql.SQL(
                "alter role {} nosuperuser nobypassrls nocreatedb nocreaterole {}"
            ).format(sql.Identifier(name), login)
        )


def reset_schema(conn: psycopg.Connection) -> None:
    """Drop everything in public. Only `python -m app.seed --reset` calls this."""
    conn.execute("drop schema if exists public cascade")
    conn.execute("create schema public authorization pragmati_owner")


def prepare_schema(conn: psycopg.Connection) -> None:
    conn.execute("alter schema public owner to pragmati_owner")
    conn.execute("revoke all on schema public from public")
    conn.execute("grant usage on schema public to pragmati_app, sim_role, pragmati_worker")


def apply_migrations(conn: psycopg.Connection) -> list[str]:
    """Apply db/migrations/*.sql in name order, each once. Returns the names applied now."""
    applied_now = []
    conn.execute("set role pragmati_owner")
    try:
        conn.execute(
            "create table if not exists schema_migrations ("
            " name text primary key, applied_at timestamptz not null default now())"
        )
        done = {r[0] for r in conn.execute("select name from schema_migrations")}
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if path.name in done:
                continue
            with conn.transaction():
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("insert into schema_migrations (name) values (%s)", (path.name,))
            applied_now.append(path.name)
    finally:
        conn.execute("reset role")
    return applied_now


def migrate(reset: bool = False) -> list[str]:
    wait_for_db()
    ensure_database()
    with psycopg.connect(settings.admin_dsn(), autocommit=True) as conn:
        ensure_roles(conn)
        if reset:
            reset_schema(conn)
        prepare_schema(conn)
        return apply_migrations(conn)
