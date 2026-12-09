"""Migration 015 on a database that already has data (database rules: test a migration against rows; Hoang, C-15-002 STOP).

What init does at PROOF-15: a demo DB migrated to 014 and seeded (row 10's requisitions and their decisions included),
then the ceiling removed and 015 applied. It must apply cleanly and leave every seeded requisition's status and timeline
as they were; criteria default to empty, and "at least one criterion" binds only a run (screening_runs), never a
requisition. Runs on a scratch database of its own (as test_migration_ceiling.py), dropped before and after.
"""

import psycopg
import pytest

SCRATCH_DB = "pragmati_015_on_data_test"


def drop_scratch_db():
    from app import settings

    with psycopg.connect(settings.admin_dsn("postgres"), autocommit=True) as conn:
        conn.execute(f'drop database if exists "{SCRATCH_DB}" with (force)')


def snapshot(conn) -> tuple[list, list]:
    """Every requisition (status and timeline columns) and every decision, in a stable order."""
    requisitions = conn.execute(
        "select id, tenant_id, pod_id, title, status, requested_by, created_at, opened_at, closed_at "
        "from requisitions order by id").fetchall()
    decisions = conn.execute(
        "select id, requisition_id, step, decision, reason, decided_by, decided_at from requisition_decisions order by id").fetchall()
    return requisitions, decisions


def test_migration_015_applies_on_a_seeded_014_database(seeded_db, monkeypatch):
    from app import seed, settings
    from app.db import migrate

    drop_scratch_db()
    monkeypatch.setenv("DB_NAME", SCRATCH_DB)
    monkeypatch.setenv("MIGRATIONS_MAX", "014")
    try:
        seed.run()  # what init runs under the ceiling: migrate to 014, then seed the empty DB
        with psycopg.connect(settings.admin_dsn(SCRATCH_DB), autocommit=True) as conn:
            before = snapshot(conn)
            assert conn.execute("select to_regclass('public.screening_runs')").fetchone()[0] is None
        requisitions, decisions = before
        assert len(requisitions) >= 2 and decisions, "the seed made row 10's requisitions and decisions"

        monkeypatch.delenv("MIGRATIONS_MAX")  # the PROOF step: delete the ceiling
        assert migrate.migrate()[:2] == ["015_screening.sql", "016_screening_halt_and_citations.sql"]  # later rows' follow

        with psycopg.connect(settings.admin_dsn(SCRATCH_DB), autocommit=True) as conn:
            assert snapshot(conn) == before, "015 changed a seeded requisition or its timeline"
            criteria = [c for (c,) in conn.execute("select criteria from requisitions")]
            assert criteria == [[]] * len(requisitions), "criteria default to empty"
            assert conn.execute("select spent_usd, reserved_usd from scoring_ledger").fetchall() == [(0, 0)]
            rid, tenant, pod = conn.execute(
                "select id, tenant_id, pod_id from requisitions order by id limit 1").fetchone()[:3]
            with conn.transaction():  # a requisition may have no criteria, and may get them
                conn.execute("update requisitions set criteria = %s where id = %s", (["Teller experience"], rid))
                conn.execute("update requisitions set criteria = '{}' where id = %s", (rid,))
            run = ("insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, "
                   "model_code, prompt_version, candidates, started_by_role) "
                   "values (%s, %s, %s, array[gen_random_uuid()], %s, 's', 'standin-v1', 'p', 1, 'recruiter')")
            with pytest.raises(psycopg.errors.CheckViolation):  # a run needs at least one criterion
                conn.execute(run, (tenant, pod, rid, []))
            conn.execute(run, (tenant, pod, rid, ["Teller experience"]))  # one criterion: accepted (scratch DB, dropped below)
    finally:
        monkeypatch.undo()
        drop_scratch_db()
