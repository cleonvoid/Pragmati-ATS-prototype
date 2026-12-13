"""FIX-13: three database gates the review (H-2) found open to the app role.

1. The app and worker roles can delete an import job; its rows cascade, so import rows (HR-held ones too) go with it.
   Only the eraser deletes personal rows (018 revoked import_rows, not import_jobs).
2. An offer can be set to 'accepted' without ever being 'sent'.
3. A sent offer's current version can be swapped for an unapproved one while it stays 'sent'.
"""

import psycopg
import pytest
from psycopg import errors

from conftest import PERSONAS, app_dsn, set_persona, worker_dsn
from test_offer_audit import _app_conn, _approver_conn, _seed_offer


@pytest.mark.parametrize("who", ["app", "worker"])
def test_fix13_import_jobs_cannot_be_deleted_by_app_or_worker(seeded_db, who):
    dsn, role = (app_dsn(), "recruiter") if who == "app" else (worker_dsn(), "system")
    with psycopg.connect(dsn) as conn:
        set_persona(conn, "silico", "pod-a" if who == "app" else "", role)
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("delete from import_jobs")


def test_fix13_an_offer_cannot_be_accepted_without_being_sent(fresh_db, admin_conn):
    oid, _, _ = _seed_offer(admin_conn, base_salary=40_000_000, in_band=True)  # pending_approval, never sent
    hire_id = admin_conn.execute("select id from hires where tenant_id = 'carbon_bank' limit 1").fetchone()[0]
    with _app_conn() as conn:
        with pytest.raises((errors.CheckViolation, errors.InsufficientPrivilege)):
            conn.execute("update offers set status = 'accepted', hire_id = %s, accepted_at = now() where id = %s",
                         (hire_id, oid))
        conn.rollback()
    assert admin_conn.execute("select status from offers where id = %s", (oid,)).fetchone()[0] == "pending_approval"


def test_fix13_a_sent_offer_keeps_its_approved_version(fresh_db, admin_conn):
    oid, vid, _ = _seed_offer(admin_conn, base_salary=40_000_000, in_band=True)
    with _approver_conn("cb_branch_manager") as conn:  # in band: the branch approval is all it needs
        conn.execute("insert into offer_decisions (tenant_id, pod_id, offer_id, version_id, step, decision) "
                     "values ('carbon_bank', 'cb-ta', %s, %s, 'branch', 'approve')", (oid, vid))
        conn.commit()
    with _app_conn() as conn:
        conn.execute("update offers set status = 'sent', sent_at = now() where id = %s", (oid,))
        conn.execute(
            "insert into offer_versions (tenant_id, pod_id, offer_id, version_no, template_code, role_title, grade, "
            "currency, base_salary, allowance, band_min, band_max, in_band, branch_code, start_date, probation_days, "
            "notice_days, clauses) values ('carbon_bank', 'cb-ta', %s, 2, 'cb_g6_engineer', 'Senior Software Engineer', "
            "'G6', 'VND', 41000000, 3000000, 35000000, 55000000, true, 'CB-HN-01', '2027-02-01', 60, 30, 'Other terms')",
            (oid,))
        conn.commit()
        set_persona(conn, *PERSONAS["cb_recruiter"])  # the settings are per transaction: a new one needs them again
        with pytest.raises(errors.CheckViolation):  # version 2 has no approval, and the offer stays sent
            conn.execute("update offers set current_version_no = 2 where id = %s", (oid,))
        conn.rollback()
    assert admin_conn.execute("select current_version_no from offers where id = %s", (oid,)).fetchone()[0] == 1
