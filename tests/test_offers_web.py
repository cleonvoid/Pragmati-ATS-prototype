"""Row 12 (SPEC-12 AC-12-01..07): HTTP routes for offers, counter-offers, side-by-side compare,
approver PII-free view, send gate, accept -> single hire, and permissions.

Name keywords for `pytest -k`: offers_web.
"""

import re

from conftest import login, standard_candidates


def _offer_id(resp) -> str:
    assert resp.status_code == 303, (resp.status_code, resp.text[:300])
    m = re.match(r"^/offers/([0-9a-f-]+)", resp.headers["location"])
    assert m, resp.headers["location"]
    return m.group(1)


def test_carbon_bank_offer_counter_offer_compare_and_accept_http(fresh_db, admin_conn, client, sims_server, unlocked):
    cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    cand_name = admin_conn.execute("select full_name from candidates where id = %s", (cid,)).fetchone()[0]

    login(client, "cb_recruiter")
    r = client.post("/offers", data={
        "candidate_id": cid, "template_code": "cb_g6_engineer",
        "base_salary": "45000000", "allowance": "3000000",
        "branch_code": "CB-HN-01", "start_date": "2027-02-01",
    }, follow_redirects=False)
    oid = _offer_id(r)

    # Approver sees offer comp terms with ZERO candidate name/PII
    login(client, "cb_branch_manager")
    bm_page = client.get(f"/offers/{oid}")
    assert bm_page.status_code == 200
    assert "45,000,000" in bm_page.text and "In-band" in bm_page.text
    assert cand_name not in bm_page.text

    # Branch approves in-band v1 -> recruiter sends
    assert client.post(f"/offers/{oid}/decisions", data={"decision": "approve"}, follow_redirects=False).status_code == 303
    login(client, "cb_recruiter")
    assert client.post(f"/offers/{oid}/send", follow_redirects=False).status_code == 303

    # Counter-offer v2: out-of-band (62M)
    assert client.post(f"/offers/{oid}/versions", data={
        "base_salary": "62000000", "allowance": "4000000",
        "branch_code": "CB-HN-01", "start_date": "2027-02-15",
        "change_reason": "candidate_counter",
    }, follow_redirects=False).status_code == 303

    # Compare view shows v1 vs v2
    cmp_page = client.get(f"/offers/{oid}?left=1&right=2")
    assert cmp_page.status_code == 200
    assert "45,000,000" in cmp_page.text and "62,000,000" in cmp_page.text and "Out-of-band" in cmp_page.text

    # Out-of-band send refused before both approve
    assert client.post(f"/offers/{oid}/send", follow_redirects=False).status_code == 409
    login(client, "cb_branch_manager")
    assert client.post(f"/offers/{oid}/decisions", data={"decision": "approve"}, follow_redirects=False).status_code == 303
    login(client, "cb_recruiter")
    assert client.post(f"/offers/{oid}/send", follow_redirects=False).status_code == 409

    # Risk approves -> now send succeeds -> accept creates 1 hire!
    login(client, "cb_risk_approver")
    assert client.post(f"/offers/{oid}/decisions", data={"decision": "approve"}, follow_redirects=False).status_code == 303
    login(client, "cb_recruiter")
    assert client.post(f"/offers/{oid}/send", follow_redirects=False).status_code == 303
    acc = client.post(f"/offers/{oid}/accept", data={"national_id": "001299012002"}, follow_redirects=False)
    assert acc.status_code == 303
    assert admin_conn.execute("select status from offers where id = %s", (oid,)).fetchone()[0] == "accepted"
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (cid,)).fetchone()[0] == 1

    # Repeat accept refused (409)
    assert client.post(f"/offers/{oid}/accept", data={"national_id": "001299012002"}, follow_redirects=False).status_code == 409

    # Pod isolation & Delivery lead 403
    login(client, "silico_pod_b")
    assert client.get(f"/offers/{oid}").status_code == 404
    login(client, "silico_delivery_lead")
    assert client.post("/offers", data={"candidate_id": cid, "template_code": "si_contractor"}).status_code == 403
