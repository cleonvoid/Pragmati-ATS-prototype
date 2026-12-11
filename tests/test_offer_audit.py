"""Row 12 (SPEC-12 AC-12-02, AC-12-03, AC-12-04): DB-level immutability of offer_versions,
append-only offer_decisions, separation of duties, and DB trigger blocking out-of-band sends
without both Branch and HQ/Risk approvals.

Name keywords for `pytest -k`: offer_audit.
"""

import psycopg
import pytest
from psycopg import errors

from conftest import PERSONAS, app_dsn, approver_dsn, set_persona, standard_candidates


def _app_conn(persona="cb_recruiter"):
    conn = psycopg.connect(app_dsn())
    set_persona(conn, *PERSONAS[persona])
    return conn


def _approver_conn(persona):
    conn = psycopg.connect(approver_dsn(persona))
    set_persona(conn, *PERSONAS[persona])
    return conn


def _seed_offer(admin_conn, *, base_salary: int, in_band: bool):
    cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    with _app_conn("cb_recruiter") as conn:
        oid = str(conn.execute(
            "insert into offers (tenant_id, pod_id, candidate_id, template_code) "
            "values ('carbon_bank', 'cb-ta', %s, 'cb_g6_engineer') returning id",
            (cid,),
        ).fetchone()[0])
        vid = str(conn.execute(
            "insert into offer_versions (tenant_id, pod_id, offer_id, version_no, template_code, role_title, grade, "
            "currency, base_salary, allowance, band_min, band_max, in_band, branch_code, start_date, probation_days, "
            "notice_days, clauses) "
            "values ('carbon_bank', 'cb-ta', %s, 1, 'cb_g6_engineer', 'Senior Software Engineer', 'G6', 'VND', "
            "%s, 3000000, 35000000, 55000000, %s, 'CB-HN-01', '2027-02-01', 60, 30, 'Standard terms') returning id",
            (oid, base_salary, in_band),
        ).fetchone()[0])
        conn.commit()
    return oid, vid, cid


def test_offer_versions_are_immutable_for_app_and_owner_and_superuser(fresh_db, admin_conn):
    _, vid, _ = _seed_offer(admin_conn, base_salary=45_000_000, in_band=True)

    # App cannot update or delete
    with _app_conn() as conn:
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("update offer_versions set base_salary = 99000000 where id = %s", (vid,))
        conn.rollback()
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("delete from offer_versions where id = %s", (vid,))
        conn.rollback()

    # Even superuser cannot update or delete a version (only pragmati_eraser may scrub)
    with pytest.raises(errors.InsufficientPrivilege):
        admin_conn.execute("update offer_versions set base_salary = 99000000 where id = %s", (vid,))
    with pytest.raises(errors.InsufficientPrivilege):
        admin_conn.execute("delete from offer_versions where id = %s", (vid,))


def test_offer_decisions_are_append_only_and_stamp_actor(fresh_db, admin_conn):
    oid, vid, _ = _seed_offer(admin_conn, base_salary=45_000_000, in_band=True)

    with _approver_conn("cb_branch_manager") as conn:
        did = str(conn.execute(
            "insert into offer_decisions (tenant_id, pod_id, offer_id, version_id, step, decision, decided_by) "
            "values ('carbon_bank', 'cb-ta', %s, %s, 'branch', 'approve', 'spoofed') returning id",
            (oid, vid),
        ).fetchone()[0])
        conn.commit()

    assert admin_conn.execute("select decided_by from offer_decisions where id = %s", (did,)).fetchone()[0] == "pragmati_branch_approver"

    # Append-only even for superuser
    with pytest.raises(errors.InsufficientPrivilege):
        admin_conn.execute("update offer_decisions set decision = 'reject', reason = 'other' where id = %s", (did,))
    with pytest.raises(errors.InsufficientPrivilege):
        admin_conn.execute("delete from offer_decisions where id = %s", (did,))


def test_db_trigger_refuses_sending_out_of_band_offer_without_both_approvals(fresh_db, admin_conn):
    oid, vid, _ = _seed_offer(admin_conn, base_salary=62_000_000, in_band=False)

    # 0 approvals -> refused by DB trigger
    with _app_conn() as conn:
        with pytest.raises(errors.CheckViolation):
            conn.execute("update offers set status = 'sent', sent_at = now() where id = %s", (oid,))
        conn.rollback()

    # 1 approval (branch only) -> STILL refused by DB trigger for out-of-band!
    with _approver_conn("cb_branch_manager") as conn:
        conn.execute(
            "insert into offer_decisions (tenant_id, pod_id, offer_id, version_id, step, decision) "
            "values ('carbon_bank', 'cb-ta', %s, %s, 'branch', 'approve')",
            (oid, vid),
        )
        conn.commit()

    with _app_conn() as conn:
        with pytest.raises(errors.CheckViolation):
            conn.execute("update offers set status = 'sent', sent_at = now() where id = %s", (oid,))
        conn.rollback()

    # 2nd approval (hq_risk) -> NOW allowed!
    with _approver_conn("cb_risk_approver") as conn:
        conn.execute(
            "insert into offer_decisions (tenant_id, pod_id, offer_id, version_id, step, decision) "
            "values ('carbon_bank', 'cb-ta', %s, %s, 'hq_risk', 'approve')",
            (oid, vid),
        )
        conn.commit()

    with _app_conn() as conn:
        conn.execute("update offers set status = 'sent', sent_at = now() where id = %s", (oid,))
        conn.commit()
    assert admin_conn.execute("select status from offers where id = %s", (oid,)).fetchone()[0] == "sent"


def test_approver_cannot_withdraw_or_decline_offer_via_sql(fresh_db, admin_conn):
    """Migration 025: approvers may only move pending_approval -> approved | rejected."""
    oid, _, _ = _seed_offer(admin_conn, base_salary=45_000_000, in_band=True)
    for bad_status in ("withdrawn", "declined"):
        with _approver_conn("cb_branch_manager") as conn:
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("update offers set status = %s, closed_at = now() where id = %s", (bad_status, oid))
            conn.rollback()
    assert admin_conn.execute("select status from offers where id = %s", (oid,)).fetchone()[0] == "pending_approval"


def test_erasure_withdraws_open_offers_and_blocks_post_erasure_actions(fresh_db, admin_conn):
    """Migration 025 + erasure.py: erasing an unhired candidate withdraws open offers and scrubs offer_versions."""
    from app.core import erasure, offers
    from app.config import tenants as tenant_config

    oid, vid, cid = _seed_offer(admin_conn, base_salary=45_000_000, in_band=True)
    res = erasure.erase("carbon_bank", cid, actor_pod="cb-ta", actor_role="hr_exec", trigger="erase_button")
    assert isinstance(res, dict)
    assert res["rows"]["offers"] == 1
    assert res["rows"]["offer_versions"] == 1

    status, closed_at = admin_conn.execute("select status, closed_at from offers where id = %s", (oid,)).fetchone()
    assert status == "withdrawn" and closed_at is not None
    sal, allow, clauses, erased_at = admin_conn.execute(
        "select base_salary, allowance, clauses, erased_at from offer_versions where id = %s", (vid,)
    ).fetchone()
    assert (sal, allow, clauses) == (0, 0, "") and erased_at is not None

    # Approver can no longer decide on the withdrawn offer
    with _approver_conn("cb_branch_manager") as conn:
        with pytest.raises(offers.OfferRefused) as exc:
            offers.decide(conn, tenant_config.adapter("carbon_bank", "approval"), oid,
                          role="branch_manager", decision="approve")
        assert exc.value.code == "not_pending"
