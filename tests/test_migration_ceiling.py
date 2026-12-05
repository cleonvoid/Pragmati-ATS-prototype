"""The migration ceiling (CLAUDE.md Rules, Dec 5): a feature's migrations run only on the test DB until its PROOF.

The demo stack's `init` service sets MIGRATIONS_MAX (docker-compose.yml). The runner never applies a migration numbered
above it, and the database starts normally without it. Raising the ceiling at PROOF is the step that applies it.

These tests run what `init` runs (`seed.run()`) against a scratch database of their own, so neither the demo DB nor
pragmati_test is touched. The scratch database is dropped before and after.
"""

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
    """pytest runs in the app container, which has no MIGRATIONS_MAX: the test DB gets every migration."""
    from app import settings

    assert settings.migrations_max() is None
