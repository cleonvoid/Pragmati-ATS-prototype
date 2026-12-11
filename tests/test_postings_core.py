"""Row 13 acceptance tests (C-13-001): core job postings, DB triggers, worker idempotency, close, retry (AC-13-01..05)."""

import psycopg
import pytest
from psycopg import errors

from conftest import PERSONAS, SIMS_BASE, admin_dsn, app_dsn, approver_dsn, open_requisition, run_worker, set_persona, sim_dsn


def test_db_refuses_posting_for_non_open_requisition_and_app_approval_bypass(fresh_db, admin_conn):
    pending_id = open_requisition(admin_conn, tenant="carbon_bank", pod="cb-ta", status="pending_approval", title="Pending Role")
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            with pytest.raises(errors.CheckViolation):
                conn.execute(
                    "insert into job_postings (tenant_id, pod_id, requisition_id, channel, source_tag) "
                    "values ('carbon_bank', 'cb-ta', %s, 'itviec', 'req-test0001-itviec')",
                    (pending_id,),
                )
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            # pragmati_app must never bypass Row 10 approval by flipping pending_approval -> open
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("update requisitions set status = 'open' where id = %s", (pending_id,))

    # Migration 025: approvers may not close a requisition directly in SQL (only pragmati_app may move open -> closed).
    open_id = open_requisition(admin_conn, tenant="carbon_bank", pod="cb-ta", status="open", title="Open Role")
    with psycopg.connect(approver_dsn("cb_branch_manager")) as aconn:
        with aconn.transaction():
            set_persona(aconn, *PERSONAS["cb_branch_manager"])
            with pytest.raises(errors.InsufficientPrivilege):
                aconn.execute("update requisitions set status = 'closed', closed_at = now() where id = %s", (open_id,))


def test_core_publish_idempotent_and_worker_single_ad_per_board(fresh_db, admin_conn, sims_server):
    from app.config import tenants as tenant_config
    from app.core import postings

    rid = open_requisition(admin_conn, tenant="carbon_bank", pod="cb-ta", status="open", title="Core Java Lead")
    channels = tenant_config.posting_channels("carbon_bank")
    assert channels == ["itviec", "topdev", "linkedin", "careers"]

    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            p1 = postings.publish(conn, rid, channels, allowed_channels=channels)
        # Second publish on same channels creates zero duplicates
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            p2 = postings.publish(conn, rid, channels, allowed_channels=channels)
    assert len(p1) == 4
    assert len(p2) == 0

    run_worker()
    # Running the worker again changes nothing
    run_worker()

    with psycopg.connect(sim_dsn()) as sconn:
        rows = sconn.execute(
            "select channel, status from sim_board_postings where requisition_ref = %s order by channel", (rid,)
        ).fetchall()
    assert rows == [("careers", "live"), ("itviec", "live"), ("linkedin", "live"), ("topdev", "live")]

    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            loaded = postings.list_for_requisition(conn, rid)
    assert len(loaded) == 4
    assert all(p["status"] == "live" and p["external_id"] for p in loaded)


def test_core_close_requisition_removes_all_ads(fresh_db, admin_conn, sims_server):
    from app.config import tenants as tenant_config
    from app.core import postings

    rid = open_requisition(admin_conn, tenant="carbon_bank", pod="cb-ta", status="open", title="Close Me Role")
    channels = tenant_config.posting_channels("carbon_bank")
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            postings.publish(conn, rid, channels, allowed_channels=channels)
    run_worker()

    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            removed_queued = postings.close_requisition(conn, rid)
    assert removed_queued == 4

    run_worker()

    with psycopg.connect(sim_dsn()) as sconn:
        statuses = [r[0] for r in sconn.execute(
            "select status from sim_board_postings where requisition_ref = %s", (rid,)
        ).fetchall()]
    assert statuses == ["removed", "removed", "removed", "removed"]

    # Publishing a closed requisition is refused
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            with pytest.raises(postings.Refused) as exc:
                postings.publish(conn, rid, ["itviec"], allowed_channels=channels)
    assert exc.value.code == "requisition_not_open"


def test_core_fault_3_retries_permanent_400_and_manual_retry(fresh_db, admin_conn, sims_server):
    import httpx
    from app.config import tenants as tenant_config
    from app.core import postings

    rid = open_requisition(admin_conn, tenant="carbon_bank", pod="cb-ta", status="open", title="Retry Role")
    channels = tenant_config.posting_channels("carbon_bank")

    # 3x 503 on topdev -> fails after 3 attempts -> manual Retry succeeds
    httpx.post(f"{SIMS_BASE}/sim/boards/topdev/fail-next", json={"count": 3, "status_code": 503}, timeout=5)
    # 1x 400 on linkedin -> permanent failure after 1 attempt
    httpx.post(f"{SIMS_BASE}/sim/boards/linkedin/fail-next", json={"count": 1, "status_code": 400}, timeout=5)

    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            postings.publish(conn, rid, ["topdev", "linkedin"], allowed_channels=channels)

    run_worker(skip_backoff=True)

    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            by_ch = {p["channel"]: p for p in postings.list_for_requisition(conn, rid)}
    assert by_ch["topdev"]["status"] == "failed" and by_ch["topdev"]["last_error"] == "http_503"
    assert by_ch["linkedin"]["status"] == "failed" and by_ch["linkedin"]["last_error"] == "http_400"

    # Check outbox attempts: topdev tried 3 times, linkedin tried 1 time (permanent)
    with psycopg.connect(admin_dsn()) as aconn:
        att = dict(aconn.execute(
            "select idempotency_key, attempts from outbox where kind = 'posting.publish'"
        ).fetchall())
    assert att[f"posting-publish:{by_ch['topdev']['id']}:1"] == 3
    assert att[f"posting-publish:{by_ch['linkedin']['id']}:1"] == 1

    # Manual Retry on topdev succeeds now that faults are exhausted
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            postings.retry_posting(conn, rid, by_ch["topdev"]["id"])
    run_worker()

    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            refreshed = {p["channel"]: p for p in postings.list_for_requisition(conn, rid)}
    assert refreshed["topdev"]["status"] == "live" and refreshed["topdev"]["round"] == 2
