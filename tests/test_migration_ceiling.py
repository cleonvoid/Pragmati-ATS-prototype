"""The migration ceiling (CLAUDE.md Rules, Dec 5): a feature's migrations run only on the test DB until its PROOF.

docker-compose.yml gives every demo service MIGRATIONS_MAX. The runner never applies a migration numbered above it, and
the database starts normally without it. Deleting the ceiling at PROOF is the step that applies it. tests/conftest.py
removes it, so the test DB always has every migration; the app and the worker log the ceiling at startup.

These tests run what `init` runs (`seed.run()`) against a scratch database of their own, so neither the demo DB nor
pragmati_test is touched. The scratch database is dropped before and after.
"""

import os

import psycopg
import pytest

SCRATCH_DB = "pragmati_ceiling_test"


def drop_scratch_db():
    from app import settings

    with psycopg.connect(settings.admin_dsn("postgres"), autocommit=True) as conn:
        conn.execute(f'drop database if exists "{SCRATCH_DB}" with (force)')


def applied_names() -> list[str]:
    from app import settings

    with psycopg.connect(settings.admin_dsn(SCRATCH_DB)) as conn:
        return [n for (n,) in conn.execute("select name from schema_migrations order by name")]


def test_with_the_ceiling_at_010_the_runner_skips_011_and_starts_normally(seeded_db, monkeypatch, capsys):
    from app import seed, settings
    from app.db import migrate

    up_to_010 = sorted(p.name for p in migrate.MIGRATIONS_DIR.glob("*.sql") if migrate.migration_number(p) <= 10)
    drop_scratch_db()
    monkeypatch.setenv("DB_NAME", SCRATCH_DB)
    monkeypatch.setenv("MIGRATIONS_MAX", "010")
    try:
        seed.run()  # what init runs: migrate, then seed the empty DB
        out = capsys.readouterr().out
        assert "011_review_row_fix.sql not applied (MIGRATIONS_MAX=010)" in out
        assert "seed loaded" in out, "the database started normally and was seeded"
        assert applied_names() == up_to_010
        with psycopg.connect(settings.admin_dsn(SCRATCH_DB)) as conn:
            assert conn.execute("select to_regclass('public.import_row_status')").fetchone()[0] is None
            assert conn.execute(
                "select count(*) from information_schema.columns where table_name = 'import_rows' and column_name = 'edited'"
            ).fetchone()[0] == 0

        seed.run()  # a restart with the same ceiling: still nothing applied, no error
        assert applied_names() == up_to_010

        monkeypatch.setenv("MIGRATIONS_MAX", "011")  # the PROOF step: raise the ceiling
        assert migrate.migrate() == ["011_review_row_fix.sql"]
        assert applied_names() == up_to_010 + ["011_review_row_fix.sql"]
    finally:
        monkeypatch.undo()
        drop_scratch_db()


@pytest.mark.parametrize("value, expected", [("", None), ("010", 10), (" 011 ", 11)])
def test_the_ceiling_setting_is_a_number_or_unset(monkeypatch, value, expected):
    from app import settings

    monkeypatch.setenv("MIGRATIONS_MAX", value)
    assert settings.migrations_max() == expected


def test_a_ceiling_that_is_not_a_number_refuses_to_start(monkeypatch):
    from app import settings

    monkeypatch.setenv("MIGRATIONS_MAX", "latest")
    with pytest.raises(ValueError, match="MIGRATIONS_MAX"):
        settings.migrations_max()


def test_the_test_run_has_no_ceiling():
    """The app container has MIGRATIONS_MAX (docker-compose.yml), but tests/conftest.py removes it before anything
    migrates: the test DB gets every migration."""
    from app import settings

    assert settings.migrations_max() is None


def highest_file():
    from app.db import migrate

    return max(migrate.MIGRATIONS_DIR.glob("*.sql"), key=migrate.migration_number)


def test_the_test_db_has_every_migration_applied_up_to_the_highest_file(seeded_db, admin_conn):
    """If a ceiling leaks into the test run, the test DB silently lacks the newest migration and its tests fail for a
    confusing reason. This one fails first and names the cause."""
    highest = highest_file().name
    applied = {n for (n,) in admin_conn.execute("select name from schema_migrations")}
    assert highest in applied, (
        f"the test DB is missing {highest}: a migration ceiling leaked into the test run "
        f"(MIGRATIONS_MAX={os.environ.get('MIGRATIONS_MAX')!r} now). tests/conftest.py must remove MIGRATIONS_MAX "
        "before anything migrates."
    )


@pytest.mark.parametrize("dsn_of", ["app_dsn", "worker_dsn"])
def test_the_startup_line_names_the_ceiling_and_the_highest_applied_migration(seeded_db, monkeypatch, dsn_of):
    """The app and the worker log it with their own DB roles, so both can read schema_migrations."""
    from app import settings
    from app.db.migrate import migration_number, status_line

    highest = f"{migration_number(highest_file()):03d}"
    dsn = getattr(settings, dsn_of)()
    assert status_line(dsn) == f"migrations: ceiling none, applied up to {highest}"
    monkeypatch.setenv("MIGRATIONS_MAX", "010")
    assert status_line(dsn) == f"migrations: ceiling 010, applied up to {highest}"


def test_the_startup_line_never_stops_the_app_starting():
    from app.db.migrate import status_line

    line = status_line("host=127.0.0.1 port=1 dbname=nothing user=nobody password=x")
    assert line.startswith("migrations: ceiling none, applied up to unknown (")


def test_the_app_logs_the_startup_line(seeded_db, capsys):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app):
        pass
    assert "migrations: ceiling none, applied up to " in capsys.readouterr().out
