"""FIX-10: the direct "Record accepted offer" form bypasses offer approval (docs/fix/FIX-10.md), written to fail first.

Hoang, Dec 12: hide the form for a tenant whose offers need approval (its ApprovalPort has offer steps: config-driven,
never a tenant name); the hire then comes from an approved offer. Known limit KL-F10-01: a direct POST is still accepted
(planned fix: B-61, a server-side refusal); the last test pins that so B-61 has to change it on purpose.

Name keyword for `pytest -k`: fix10.
"""

from conftest import free_cb_candidates, login, new_cccd, offer


def silico_engineer(admin) -> str:
    return str(admin.execute(
        "select c.id from candidates c where c.tenant_id = 'silico' and coalesce(c.availability, '') <> 'placed' "
        "and not exists (select 1 from hires h where h.candidate_id = c.id) order by c.id limit 1").fetchone()[0])


def test_fix10_carbon_bank_candidate_page_has_no_direct_hire_form(fresh_db, client, admin_conn):
    cid = free_cb_candidates(admin_conn, 1)[0]
    login(client, "cb_recruiter")
    page = client.get(f"/candidates/{cid}").text
    assert 'id="offer-form"' not in page, "the direct form is shown to a tenant whose offers need approval"
    assert "data-hire-via-offer" in page


def test_fix10_silico_keeps_record_placement(fresh_db, client, admin_conn):
    login(client, "silico_pod_a")
    page = client.get(f"/candidates/{silico_engineer(admin_conn)}").text
    assert 'id="offer-form"' in page and "data-hire-via-offer" not in page


def test_fix10_known_limit_a_direct_post_is_still_accepted(fresh_db, client, admin_conn, unlocked):
    """KL-F10-01, until B-61: the route itself still records the hire."""
    cid = free_cb_candidates(admin_conn, 1)[0]
    login(client, "cb_recruiter")
    assert offer(client, cid, new_cccd()).status_code == 303
