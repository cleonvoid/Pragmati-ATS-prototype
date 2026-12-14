"""FIX-20: offer and hire state gaps (review C-6).

1. Revising a rejected offer while the candidate has another active offer hit the one-active-offer index: a 500.
2. A 51st version crashed in emit() (version_no is 1-50).
3. Accepting with an ID the directory rejects keeps a rejected hire (fixed in place by the next accept). When the offer is
   then declined or withdrawn, that hire stayed rejected for good: it blocks any later hire and the candidate's erasure.

Name keyword for `pytest -k`: fix20.
"""

from datetime import date

import pytest

from conftest import standard_candidates
from test_offers_core import _app_conn, _approver_conn


def _ports():
    from app.config.tenants import adapter

    return adapter("carbon_bank", "approval"), adapter("carbon_bank", "hcm_directory")


def _create(cid, salary):
    from app.core import offers

    approval, directory = _ports()
    with _app_conn() as conn:
        oid = offers.create(conn, approval, directory, candidate_id=cid, template_code="cb_g6_engineer",
                            base_salary=salary, allowance=3_000_000, branch_code="CB-HN-01", start_date=date(2027, 2, 1))
        conn.commit()
    return oid


def _revise(oid):
    from app.core import offers

    approval, directory = _ports()
    with _app_conn() as conn:
        return offers.revise(conn, approval, directory, oid, base_salary=46_000_000, branch_code="CB-HN-01",
                             start_date=date(2027, 2, 15), change_reason="candidate_counter")


def test_fix20_revising_a_rejected_offer_while_another_is_active_is_refused(fresh_db, admin_conn, sims_server):
    from app.core import offers

    approval, _ = _ports()
    cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    old = _create(cid, 70_000_000)
    with _approver_conn("cb_risk_approver") as conn:
        offers.decide(conn, approval, old, role="risk_approver", decision="reject", reason="above_pay_band")
        conn.commit()
    _create(cid, 45_000_000)  # a new active offer for the same candidate
    with pytest.raises(offers.OfferRefused) as exc:
        _revise(old)
    assert exc.value.code == "active_offer_exists"


def test_fix20_a_51st_version_is_refused(fresh_db, admin_conn, sims_server):
    from app.core import offers

    cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    oid = _create(cid, 45_000_000)
    admin_conn.execute("set session_replication_role = replica")  # versions are immutable: a set-up only the owner can do
    try:
        admin_conn.execute("update offer_versions set version_no = 50 where offer_id = %s", (oid,))
        admin_conn.execute("update offers set current_version_no = 50 where id = %s", (oid,))
    finally:
        admin_conn.execute("set session_replication_role = origin")
    with pytest.raises(offers.OfferRefused) as exc:
        _revise(oid)
    assert exc.value.code == "too_many_versions"


@pytest.mark.parametrize("close_as", ["declined", "withdrawn"])
def test_fix20_closing_an_offer_cancels_the_rejected_hire_it_left(fresh_db, admin_conn, sims_server, unlocked, close_as):
    from app.core import offers

    approval, directory = _ports()
    cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    oid = _create(cid, 45_000_000)
    with _approver_conn("cb_branch_manager") as conn:
        offers.decide(conn, approval, oid, role="branch_manager", decision="approve")
        conn.commit()
    with _app_conn() as conn:
        offers.send(conn, approval, oid)
        conn.commit()
    with _app_conn() as conn:
        assert offers.accept(conn, directory, oid, national_id="12345", locks_candidate=False).status == "rejected"
        conn.commit()
    with _app_conn() as conn:
        offers.close(conn, oid, status=close_as)
        conn.commit()
    statuses = [s for (s,) in admin_conn.execute("select status from hires where candidate_id = %s", (cid,))]
    assert statuses == ["cancelled"], statuses
