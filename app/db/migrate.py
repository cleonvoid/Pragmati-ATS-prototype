"""Roles and schema migrations.

Runs as the postgres superuser, but creates every object under
`SET ROLE pragmati_owner`, so the owner role owns the tables and the app
role (pragmati_app) owns nothing. A table owner would bypass RLS, which is
why the app must never be the owner.
"""

import hashlib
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
    """Create the eleven roles if missing, and (re)state their attributes every time. The two approver logins are
    members of pragmati_approver (they inherit its grants, row 10)."""
    roles = [
        ("pragmati_owner", None),  # NOLOGIN: owns the tables, never connects
        ("pragmati_app", settings.app_db_password()),
        ("sim_role", settings.sim_db_password()),
        ("pragmati_worker", settings.worker_db_password()),  # the background worker (row 01)
        ("pragmati_integration", settings.integration_db_password()),  # POST /v1/erp/events only (C-03-004b; grants in 009)
        ("pragmati_guest", settings.guest_db_password()),  # guest review links (row 09; grants in 012)
        ("pragmati_masker", settings.masker_db_password()),  # mask(purpose="guest") only (row 09; grants in 012)
        ("pragmati_approver", None),  # row 10: a group role holding the approvers' grants (013); never connects
        ("pragmati_branch_approver", settings.branch_approver_db_password()),  # the Branch manager persona's login
        ("pragmati_risk_approver", settings.risk_approver_db_password()),  # the HQ/Risk approver persona's login
        ("pragmati_panelist", None),  # row 11: group role holding panelists' grants (024); never connects
        ("pragmati_panelist_1", settings.panelist_1_db_password()),  # Carbon Bank Branch interviewer login
        ("pragmati_panelist_2", settings.panelist_2_db_password()),  # Carbon Bank Technical interviewer login
        ("pragmati_eraser", settings.eraser_db_password()),  # erasure.erase() only (row 14; grants in 018), member of nothing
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
                "alter role {} nosuperuser nobypassrls nocreatedb nocreaterole inherit {}"
            ).format(sql.Identifier(name), login)
        )
    for member in ("pragmati_branch_approver", "pragmati_risk_approver"):  # idempotent: a repeat grant is a notice
        conn.execute(sql.SQL("grant pragmati_approver to {}").format(sql.Identifier(member)))
    for member in ("pragmati_panelist_1", "pragmati_panelist_2"):  # row 11: panelists inherit pragmati_panelist
        conn.execute(sql.SQL("grant pragmati_panelist to {}").format(sql.Identifier(member)))


def reset_schema(conn: psycopg.Connection) -> None:
    """Drop everything in public. Only `python -m app.seed --reset` calls this.

    The one place requisition_decisions is ever emptied (row 10): it is append-only, and its trigger refuses UPDATE,
    DELETE and TRUNCATE for every role. Dropping the schema, as the superuser that runs this, removes the table and its
    trigger together and fires none of them. That is the owner/superuser bypass of KL-10-02 (SPEC-10), used deliberately
    here and nowhere else; --reset-hires never touches requisitions."""
    conn.execute("drop schema if exists public cascade")
    conn.execute("create schema public authorization pragmati_owner")


def prepare_schema(conn: psycopg.Connection) -> None:
    conn.execute("alter schema public owner to pragmati_owner")
    conn.execute("revoke all on schema public from public")
    conn.execute("create extension if not exists btree_gist schema public")
    conn.execute(
        "grant usage on schema public to pragmati_app, sim_role, pragmati_worker, pragmati_integration, "
        "pragmati_guest, pragmati_masker, pragmati_approver, pragmati_panelist, pragmati_eraser"
    )


class MigrationChanged(Exception):
    """An applied migration's file no longer matches the SHA-256 stored when it was applied (or is gone). The runner
    refuses to start: never edit a migration after it has run; add a new one (CLAUDE.md, enforced from Dec 4)."""


def file_checksum(path: Path) -> str:
    """SHA-256 of the file's bytes, as hex."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_applied(conn: psycopg.Connection) -> None:
    """Every applied migration's file must still exist and still hash to its stored checksum. Raises MigrationChanged.

    Rows applied before checksums existed (001-008, applied before Dec 4's change) have none: they get the hash of their
    file as it is now, once. From then on every apply stores its hash with the row, in the same transaction."""
    for name, checksum in conn.execute("select name, checksum from schema_migrations order by name").fetchall():
        path = MIGRATIONS_DIR / name
        if not path.exists():
            raise MigrationChanged(f"migration {name} was applied but its file is gone: restore it, add a new migration instead")
        current = file_checksum(path)
        if checksum is None:
            conn.execute("update schema_migrations set checksum = %s where name = %s", (current, name))
            print(f"migrate: recorded the checksum of {name} (applied before checksums existed)", flush=True)
        elif checksum != current:
            raise MigrationChanged(
                f"migration {name} was changed after it was applied (checksum mismatch): "
                "put the file back as it was and add a new migration instead"
            )


def migration_number(path: Path) -> int:
    """The number a migration file starts with: 011 for 011_review_row_fix.sql."""
    return int(path.name.split("_", 1)[0])


def apply_migrations(conn: psycopg.Connection) -> list[str]:
    """Apply db/migrations/*.sql in name order, each once, storing each file's SHA-256. Returns the names applied now.
    First checks every migration already applied: if one's file has changed since, it refuses to start (MigrationChanged).

    A ceiling (MIGRATIONS_MAX, set on the demo stack, never in tests) stops it before any higher-numbered file: those
    are skipped, not applied, and the database starts normally without them. Removing the ceiling applies them."""
    ceiling = settings.migrations_max()
    applied_now = []
    conn.execute("set role pragmati_owner")
    try:
        conn.execute(
            "create table if not exists schema_migrations ("
            " name text primary key, applied_at timestamptz not null default now(), checksum text)"
        )
        conn.execute("alter table schema_migrations add column if not exists checksum text")  # DBs from before Dec 4
        # The app and the worker read it once at startup, for their "migrations: ceiling …" log line. Names, times and
        # hashes only.
        conn.execute("grant select on schema_migrations to pragmati_app, pragmati_worker")
        check_applied(conn)
        done = {r[0] for r in conn.execute("select name from schema_migrations")}
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if path.name in done:
                continue
            if ceiling is not None and migration_number(path) > ceiling:
                print(f"migrate: {path.name} not applied (MIGRATIONS_MAX={ceiling:03d})", flush=True)
                continue
            with conn.transaction():
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute(
                    "insert into schema_migrations (name, checksum) values (%s, %s)", (path.name, file_checksum(path))
                )
            applied_now.append(path.name)
    finally:
        conn.execute("reset role")
    return applied_now


def status_line(dsn: str) -> str:
    """One line for `docker compose logs` at startup, e.g. "migrations: ceiling 010, applied up to 010", so the demo
    DB's state is visible. Never raises: the app and the worker must start even if the database isn't up yet."""
    ceiling = settings.migrations_max()
    shown = "none" if ceiling is None else f"{ceiling:03d}"
    try:
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            (highest,) = conn.execute("select max(name) from schema_migrations").fetchone()
        applied = highest.split("_", 1)[0] if highest else "none"
    except psycopg.Error as exc:
        applied = f"unknown ({type(exc).__name__})"
    return f"migrations: ceiling {shown}, applied up to {applied}"


def migrate(reset: bool = False) -> list[str]:
    wait_for_db()
    ensure_database()
    with psycopg.connect(settings.admin_dsn(), autocommit=True) as conn:
        ensure_roles(conn)
        if reset:
            reset_schema(conn)
        prepare_schema(conn)
        return apply_migrations(conn)
