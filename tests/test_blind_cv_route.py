"""Row 08 (SPEC-08 FR-08-10, AC-08-08, AC-08-13): GET /candidates/{candidate_id}/blind, the guest view stub.

It uses exactly the CV tab's read check (option (a), Dec 7): for every persona, blind-route visibility equals CV-tab
visibility. Another tenant gets 404; another Silico pod sees it, as it sees the CV tab (shared pool, Q4).
"""

import logging
import uuid

import psycopg
import pytest

from conftest import PERSONAS, admin_dsn, engineer_id, l9_record, login
from test_masking import CASES, ensure_cv_pii

WITHHELD_MESSAGE = "This CV couldn't be masked safely, so it isn't shown. Nothing was shared."


def _cb_standard(admin_conn) -> str:
    return admin_conn.execute(
        "select id::text from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' "
        "order by full_name limit 1"
    ).fetchone()[0]


def test_same_read_check_as_cv_tab(client, admin_conn):
    kinds = {
        "carbon_bank standard": _cb_standard(admin_conn),
        "exec_band_L9": str(l9_record(admin_conn)[0]),
        "silico, active in pod-a and pod-b": engineer_id(admin_conn, "ERP-ENG-136"),
        "unknown id": str(uuid.uuid4()),
        "not an id": "not-a-uuid",
    }
    differ = []
    for persona in PERSONAS:
        login(client, persona)
        for kind, cid in kinds.items():
            tab = client.get(f"/candidates/{cid}", params={"tab": "cv"}).status_code
            blind = client.get(f"/candidates/{cid}/blind").status_code
            if tab != blind:
                differ.append(f"{persona} / {kind}: CV tab {tab}, blind {blind}")
    assert differ == [], differ


def test_other_tenant_gets_404(client, admin_conn):
    cb, si = _cb_standard(admin_conn), engineer_id(admin_conn, "ERP-ENG-136")
    login(client, "cb_recruiter")
    assert client.get(f"/candidates/{cb}/blind").status_code == 200, "own tenant first, so a missing route can't pass"
    assert client.get(f"/candidates/{si}/blind").status_code == 404
    assert client.get(f"/candidates/{si}").status_code == 404
    login(client, "silico_pod_c")
    assert client.get(f"/candidates/{si}/blind").status_code == 200, "another pod sees it, as it sees the CV tab"
    assert client.get(f"/candidates/{cb}/blind").status_code == 404


def test_profile_comes_from_the_tenant_not_the_request(client, seeded_db):
    """The masking profile is derived on the server from the candidate's tenant (Hoang, Dec 7). A request that tries to
    supply one (query, header, cookie) still gets its tenant's: salary masked for Carbon Bank, employers for Silico."""
    ids = ensure_cv_pii(client)
    tries = {"params": {"profile": "silico", "salary": "false", "employers": "false", "tenant": "silico"},
             "headers": {"X-Masking-Profile": '{"salary": false, "employers": false}', "X-Tenant": "silico"}}
    for persona, case_id, must, gone in (("cb_recruiter", "CV-PII-13", "[SALARY]", "45.000.000 VND"),
                                         ("silico_pod_a", "CV-PII-14", "[EMPLOYER]", "Test Co. No. 7")):
        login(client, persona)
        client.cookies.set("masking", "salary=false;employers=false")
        r = client.get(f"/candidates/{ids[case_id]}/blind", **tries)
        client.cookies.delete("masking")
        assert r.status_code == 200 and must in r.text and gone not in r.text, f"{persona}: the request chose the profile"


def test_blind_requires_a_session(client, admin_conn):
    client.cookies.clear()
    assert client.get(f"/candidates/{_cb_standard(admin_conn)}/blind").status_code == 401


def test_exec_band_l9(client, admin_conn):
    l9 = str(l9_record(admin_conn)[0])
    login(client, "cb_recruiter")
    assert client.get(f"/candidates/{l9}/blind").status_code == 404
    login(client, "cb_hr_exec")
    r = client.get(f"/candidates/{l9}/blind")
    assert r.status_code == 200 and 'data-mask="masked"' in r.text


def test_withheld_page(client, seeded_db):
    ids = ensure_cv_pii(client)
    case = next(c for c in CASES if c["case_id"] == "CV-PII-16")
    login(client, "silico_pod_a")
    r = client.get(f"/candidates/{ids[case['case_id']]}/blind")
    assert r.status_code == 200
    assert 'data-mask="withheld"' in r.text and f'data-withheld-reason="{case["reason"]}"' in r.text
    assert WITHHELD_MESSAGE in r.text.replace("&#39;", "'")
    for value in [*case["absent"], case["name"], case["email"], "Kỹ năng / Skills"]:
        assert value not in r.text, "a withheld page shows nothing from the CV"


def test_masked_page_markers(client, seeded_db):
    ids = ensure_cv_pii(client)
    login(client, "cb_recruiter")
    r = client.get(f"/candidates/{ids['CV-PII-01']}/blind")
    assert r.status_code == 200
    assert 'data-mask="masked"' in r.text and 'data-mask-version="m1"' in r.text and "data-placeholders=" in r.text
    login(client, "cb_recruiter")
    tab = client.get(f"/candidates/{ids['CV-PII-01']}", params={"tab": "cv"}).text
    assert 'data-action="blind-cv"' in tab, "the CV tab links to the blind CV"


def test_blind_access_log_is_the_route_template(client, admin_conn, caplog):
    caplog.set_level(logging.INFO, logger="app.access")
    cid = _cb_standard(admin_conn)
    login(client, "cb_recruiter")
    client.get(f"/candidates/{cid}/blind")
    lines = [r.getMessage() for r in caplog.records if r.name == "app.access"]
    assert any("/candidates/{candidate_id}/blind" in line for line in lines), lines
    assert not any(cid in line for line in lines)
