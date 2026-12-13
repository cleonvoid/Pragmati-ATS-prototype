"""Row 13 acceptance tests (C-13-001): web routes, careers page, permissions & tenant isolation (AC-13-01..07)."""

import psycopg

from conftest import admin_dsn, login, open_requisition, run_worker


def test_web_publish_careers_and_close_flow(fresh_db, admin_conn, sims_server, client):
    rid = open_requisition(admin_conn, tenant="carbon_bank", pod="cb-ta", status="open", title="Principal Data Engineer")
    login(client, "cb_recruiter")

    # Publish all 4 channels
    r = client.post(
        f"/requisitions/{rid}/postings",
        data={"channels": ["itviec", "topdev", "linkedin", "careers"]},
        follow_redirects=False,
    )
    assert r.status_code == 303
    run_worker()

    # Requisition detail shows 4 live postings
    detail = client.get(f"/requisitions/{rid}")
    assert detail.status_code == 200
    assert 'data-postings' in detail.text
    for ch in ("itviec", "topdev", "linkedin", "careers"):
        assert f'data-posting-channel="{ch}"' in detail.text

    # Public careers page works WITHOUT login, shows the live role, zero PII and zero pod id
    client.cookies.clear()
    careers = client.get("/careers/carbon_bank")
    assert careers.status_code == 200
    assert 'data-careers-list' in careers.text
    assert "Principal Data Engineer" in careers.text
    assert "cb-ta" not in careers.text
    assert "@example.vn" not in careers.text

    # Unknown tenant -> 404
    assert client.get("/careers/nonexistent_tenant").status_code == 404

    # Close requisition -> ads removed -> disappears from careers page
    login(client, "cb_recruiter")
    rc = client.post(f"/requisitions/{rid}/close", follow_redirects=False)
    assert rc.status_code == 303
    run_worker()

    detail_after = client.get(f"/requisitions/{rid}")
    assert 'data-requisition-status="closed"' in detail_after.text

    client.cookies.clear()
    careers_after = client.get("/careers/carbon_bank")
    assert careers_after.status_code == 200
    assert "Principal Data Engineer" not in careers_after.text


def test_web_permissions_and_silico_channels(fresh_db, admin_conn, sims_server, client):
    cb_pending = open_requisition(admin_conn, tenant="carbon_bank", pod="cb-ta", status="pending_approval", title="Not Approved Yet")
    cb_open = open_requisition(admin_conn, tenant="carbon_bank", pod="cb-ta", status="open", title="Approved CB Role")
    si_open = open_requisition(admin_conn, tenant="silico", pod="pod-a", status="open", title="Silico Go Lead")

    # Pending requisition -> 409
    login(client, "cb_recruiter")
    r_pend = client.post(f"/requisitions/{cb_pending}/postings", data={"channels": ["itviec"]}, follow_redirects=False)
    assert r_pend.status_code == 409

    # Approver -> 403 on publish & close
    login(client, "cb_branch_manager")
    assert client.post(f"/requisitions/{cb_open}/postings", data={"channels": ["itviec"]}, follow_redirects=False).status_code == 403
    assert client.post(f"/requisitions/{cb_open}/close", follow_redirects=False).status_code == 403

    # Silico Pod A: itviec not configured -> 422; linkedin + careers -> 303
    login(client, "silico_pod_a")
    assert client.post(f"/requisitions/{si_open}/postings", data={"channels": ["itviec"]}, follow_redirects=False).status_code == 422
    assert client.post(f"/requisitions/{si_open}/postings", data={"channels": ["linkedin", "careers"]}, follow_redirects=False).status_code == 303

    # Silico Pod B -> 404 on Pod A's requisition
    login(client, "silico_pod_b")
    assert client.post(f"/requisitions/{si_open}/postings", data={"channels": ["careers"]}, follow_redirects=False).status_code == 404
    assert client.post(f"/requisitions/{si_open}/close", follow_redirects=False).status_code == 404

    # Silico Delivery lead -> 403 on publish & close
    login(client, "silico_delivery_lead")
    assert client.post(f"/requisitions/{si_open}/postings", data={"channels": ["careers"]}, follow_redirects=False).status_code == 403
    assert client.post(f"/requisitions/{si_open}/close", follow_redirects=False).status_code == 403
