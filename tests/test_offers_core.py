"""Row 12 (SPEC-12 AC-12-01..08): core offers lifecycle, counter-offer versioning & diff,
in-band vs out-of-band ApprovalPort routing, single hire hand-off via hires.record_offer(),
concurrent accept guard, Silico parity, and unhired offer erasure scrub.

Name keywords for `pytest -k`: offers_core.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date

import psycopg
import pytest

from conftest import PERSONAS, app_dsn, approver_dsn, events_named, run_worker, set_persona, standard_candidates


def _app_conn(persona="cb_recruiter"):
    conn = psycopg.connect(app_dsn())
    set_persona(conn, *PERSONAS[persona])
    return conn


def _approver_conn(persona):
    conn = psycopg.connect(approver_dsn(persona))
    set_persona(conn, *PERSONAS[persona])
    return conn


# AC-12-01, AC-12-02, AC-12-03: in-band Branch-only vs out-of-band dual sign-off (both orders) -------------------------


def test_in_band_and_out_of_band_counter_offer_approval_flow(fresh_db, admin_conn, sims_server):
    from app.config.tenants import adapter
    from app.core import offers

    cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    approval = adapter("carbon_bank", "approval")
    directory = adapter("carbon_bank", "hcm_directory")

    # v1: in-band (45M in 35M..55M)
    with _app_conn() as conn:
        oid = offers.create(conn, approval, directory, candidate_id=cid, template_code="cb_g6_engineer",
                            base_salary=45_000_000, allowance=3_000_000, branch_code="CB-HN-01",
                            start_date=date(2027, 2, 1))
        conn.commit()
    # Cannot send before branch approves (separate request/tx)
    with _app_conn() as conn:
        with pytest.raises(offers.OfferRefused) as exc:
            offers.send(conn, approval, oid)
        assert exc.value.code == "not_approved"
        conn.commit()

    # Branch alone approves in-band v1 -> approved! (CL-3)
    with _approver_conn("cb_branch_manager") as conn:
        st = offers.decide(conn, approval, oid, role="branch_manager", decision="approve")
        conn.commit()
    assert st == "approved"

    with _app_conn() as conn:
        offers.send(conn, approval, oid)
        conn.commit()
    assert admin_conn.execute("select status from offers where id = %s", (oid,)).fetchone()[0] == "sent"

    # Counter-offer v2: out-of-band (62M > 55M) -> resets to pending_approval
    with _app_conn() as conn:
        v2 = offers.revise(conn, approval, directory, oid, base_salary=62_000_000, allowance=4_000_000,
                           branch_code="CB-HN-01", start_date=date(2027, 2, 15), change_reason="candidate_counter")
        conn.commit()
    assert v2 == 2
    assert admin_conn.execute("select status from offers where id = %s", (oid,)).fetchone()[0] == "pending_approval"

    # Version comparison diff
    with _app_conn() as conn:
        detail = offers.get_offer(conn, approval, oid, is_approver=False)
        diff = offers.compare_versions(detail["versions"], 1, 2)
    changed_fields = {row["field"] for row in diff if row["changed"]}
    assert {"base_salary", "allowance", "start_date", "in_band"} <= changed_fields

    # Out-of-band: Risk first, then Branch -> still pending after 1, approved after 2
    with _approver_conn("cb_risk_approver") as conn:
        assert offers.decide(conn, approval, oid, role="risk_approver", decision="approve") == "pending_approval"
        conn.commit()
    with _app_conn() as conn:
        with pytest.raises(offers.OfferRefused) as exc:
            offers.send(conn, approval, oid)
        assert exc.value.code == "not_approved"
        conn.commit()
    with _approver_conn("cb_branch_manager") as conn:
        assert offers.decide(conn, approval, oid, role="branch_manager", decision="approve") == "approved"
        conn.commit()
    with _app_conn() as conn:
        offers.send(conn, approval, oid)
        conn.commit()
    assert admin_conn.execute("select status from offers where id = %s", (oid,)).fetchone()[0] == "sent"


# AC-12-04: rejection with reason --------------------------------------------------------------------------------------


def test_offer_rejection_requires_reason_and_sets_rejected(fresh_db, admin_conn, sims_server):
    from app.config.tenants import adapter
    from app.core import offers

    cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    approval = adapter("carbon_bank", "approval")
    directory = adapter("carbon_bank", "hcm_directory")

    with _app_conn() as conn:
        oid = offers.create(conn, approval, directory, candidate_id=cid, template_code="cb_g6_engineer",
                            base_salary=70_000_000, allowance=3_000_000, branch_code="CB-HN-01",
                            start_date=date(2027, 2, 1))
        conn.commit()

    with _approver_conn("cb_risk_approver") as conn:
        with pytest.raises(offers.OfferRefused) as exc:
            offers.decide(conn, approval, oid, role="risk_approver", decision="reject", reason=None)
        assert exc.value.code == "reason_required"
        assert offers.decide(conn, approval, oid, role="risk_approver", decision="reject", reason="above_pay_band") == "rejected"
        conn.commit()

    assert admin_conn.execute("select status from offers where id = %s", (oid,)).fetchone()[0] == "rejected"


# AC-12-05: single hire hand-off + concurrent accept guard -------------------------------------------------------------


def test_accept_creates_single_hire_via_hires_core_and_blocks_concurrent_accept(fresh_db, admin_conn, sims_server, unlocked):
    from app.config.tenants import adapter
    from app.core import offers

    cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    approval = adapter("carbon_bank", "approval")
    directory = adapter("carbon_bank", "hcm_directory")

    with _app_conn() as conn:
        oid = offers.create(conn, approval, directory, candidate_id=cid, template_code="cb_g6_engineer",
                            base_salary=48_000_000, allowance=3_000_000, branch_code="CB-HN-01",
                            start_date=date(2027, 3, 1))
        conn.commit()
    with _approver_conn("cb_branch_manager") as conn:
        offers.decide(conn, approval, oid, role="branch_manager", decision="approve")
        conn.commit()
    with _app_conn() as conn:
        offers.send(conn, approval, oid)
        conn.commit()

    def try_accept():
        with _app_conn() as conn:
            try:
                res = offers.accept(conn, approval, directory, oid, national_id="001299012001", locks_candidate=False)
                conn.commit()
                return ("ok", res.hire_id)
            except offers.OfferRefused as exc:
                conn.commit()
                return ("refused", exc.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        r1 = pool.submit(try_accept)
        r2 = pool.submit(try_accept)
        outcomes = sorted([r1.result()[0], r2.result()[0]])

    assert outcomes == ["ok", "refused"], outcomes
    hire_id = str(admin_conn.execute("select hire_id from offers where id = %s", (oid,)).fetchone()[0])
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (cid,)).fetchone()[0] == 1
    assert admin_conn.execute("select status from hires where id = %s", (hire_id,)).fetchone()[0] == "queued"

    # Worker completes the row 02 PeopleCore hand-off!
    run_worker()
    assert admin_conn.execute("select status from hires where id = %s", (hire_id,)).fetchone()[0] == "sent"
    assert len(events_named(admin_conn, "offer_accepted")) == 1


# AC-12-06 & AC-12-08: Silico auto-approved, decline/withdraw, and unhired offer erasure scrub -------------------------


def test_silico_auto_approved_and_unhired_offer_erasure_scrub(fresh_db, admin_conn):
    import pii_scan
    from app.config.tenants import adapter
    from app.core import erasure, offers

    cid = str(admin_conn.execute(
        "insert into candidates (tenant_id, full_name, email, email_norm, phone, phone_norm, cv_text) "
        "values ('silico', 'Phạm Gia Huy', 'pham.gia.huy@example.vn', 'pham.gia.huy@example.vn', "
        "'+84900001299', '+84900001299', 'CV of Phạm Gia Huy') returning id"
    ).fetchone()[0])
    approval = adapter("silico", "approval")
    directory = adapter("silico", "hcm_directory")

    with _app_conn("silico_pod_a") as conn:
        oid = offers.create(conn, approval, directory, candidate_id=cid, template_code="si_contractor",
                            base_salary=4000, allowance=200, branch_code=None, start_date=date(2027, 4, 1),
                            clauses="Special clause for Phạm Gia Huy")
        # Silico has 0 approval steps -> approved immediately!
        assert conn.execute("select status from offers where id = %s", (oid,)).fetchone()[0] == "approved"
        conn.commit()
    with _app_conn("silico_pod_a") as conn:
        offers.send(conn, approval, oid)
        offers.close(conn, oid, status="declined")
        conn.commit()

    out = erasure.erase("silico", cid, trigger="erase_api", actor_pod="", actor_role="delivery_lead")
    assert out["rows"]["offer_versions"] == 1
    row = admin_conn.execute("select base_salary, allowance, clauses, erased_at from offer_versions where offer_id = %s", (oid,)).fetchone()
    assert row[0] == 0 and row[1] == 0 and row[2] == "" and row[3] is not None
    assert pii_scan.find_everywhere(admin_conn, {"Phạm Gia Huy", "pham.gia.huy@example.vn", "+84900001299"}) == []
