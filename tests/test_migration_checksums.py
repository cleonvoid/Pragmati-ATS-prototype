"""The migration runner enforces "never edit a migration after it has run" (Hoang, Dec 4, after C-03-002).

`schema_migrations.checksum` holds each file's SHA-256, stored when it is applied (001-008 were backfilled once from their
files). Before applying anything, the runner checks every applied file still matches; if one changed or is gone, it refuses
to start (MigrationChanged), so `init` fails and the stack doesn't come up on a schema that no longer matches its history.

These tests run the real runner against the test DB. Nothing in db/migrations/ is edited: a changed file is simulated with a
copy of the folder, and a changed stored checksum is put back in a finally block.
"""

import shutil

import psycopg
import pytest

from conftest import admin_dsn


def runner():
    from app.db import migrate

    return migrate


def test_every_applied_migration_has_its_files_checksum(seeded_db, admin_conn):
    migrate = runner()
    rows = admin_conn.execute("select name, checksum from schema_migrations order by name").fetchall()
    files = sorted(p.name for p in migrate.MIGRATIONS_DIR.glob("*.sql"))
    assert [name for name, _ in rows] == files
    for name, checksum in rows:
        assert checksum == migrate.file_checksum(migrate.MIGRATIONS_DIR / name), name


def test_runner_refuses_when_a_stored_checksum_no_longer_matches(seeded_db, admin_conn):
    migrate = runner()
    (kept,) = admin_conn.execute("select checksum from schema_migrations where name = '007_sim_idempotency.sql'").fetchone()
    admin_conn.execute("update schema_migrations set checksum = repeat('0', 64) where name = '007_sim_idempotency.sql'")
    try:
        with psycopg.connect(admin_dsn(), autocommit=True) as conn:
            with pytest.raises(migrate.MigrationChanged, match="007_sim_idempotency.sql"):
                migrate.apply_migrations(conn)
    finally:
        admin_conn.execute("update schema_migrations set checksum = %s where name = '007_sim_idempotency.sql'", (kept,))


def test_runner_refuses_when_an_applied_file_was_edited(seeded_db, tmp_path, monkeypatch):
    migrate = runner()
    copy = tmp_path / "migrations"
    shutil.copytree(migrate.MIGRATIONS_DIR, copy)
    edited = copy / "008_bench_erp.sql"
    edited.write_text(edited.read_text(encoding="utf-8") + "\n-- an edit after it ran\n", encoding="utf-8")
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", copy)
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        with pytest.raises(migrate.MigrationChanged, match="008_bench_erp.sql was changed"):
            migrate.apply_migrations(conn)


def test_runner_refuses_when_an_applied_file_is_gone(seeded_db, tmp_path, monkeypatch):
    migrate = runner()
    copy = tmp_path / "migrations"
    shutil.copytree(migrate.MIGRATIONS_DIR, copy)
    (copy / "005_pod_guard.sql").unlink()
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", copy)
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        with pytest.raises(migrate.MigrationChanged, match="005_pod_guard.sql was applied but its file is gone"):
            migrate.apply_migrations(conn)


def test_runner_backfills_a_missing_checksum_once_and_then_starts(seeded_db, admin_conn):
    """A row applied before checksums existed gets its file's hash; the runner then starts normally."""
    migrate = runner()
    admin_conn.execute("update schema_migrations set checksum = null where name = '001_foundation.sql'")
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        assert migrate.apply_migrations(conn) == []
    (stored,) = admin_conn.execute("select checksum from schema_migrations where name = '001_foundation.sql'").fetchone()
    assert stored == migrate.file_checksum(migrate.MIGRATIONS_DIR / "001_foundation.sql")
