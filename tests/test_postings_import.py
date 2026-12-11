"""Row 13 acceptance tests (C-13-001): posting source_tag flowing back into imports (AC-13-06)."""

import json
import uuid

import psycopg

from conftest import FIXTURES, admin_dsn, app_dsn, login, open_requisition, run_worker, set_persona, upload_ok


def test_import_job_level_and_row_level_source_tag(fresh_db, admin_conn, sims_server, client):
    from app.config import tenants as tenant_config
    from app.core import postings

    rid = open_requisition(admin_conn, tenant="carbon_bank", pod="cb-ta", status="open", title="Source Tag Role")
    channels = tenant_config.posting_channels("carbon_bank")
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            created = postings.publish(conn, rid, ["topdev", "itviec"], allowed_channels=channels)
    run_worker()
    by_ch = {p["channel"]: p for p in created}
    topdev_tag = by_ch["topdev"]["source_tag"]
    itviec_tag = by_ch["itviec"]["source_tag"]

    login(client, "cb_recruiter")

    # 1. Job-level source_tag via POST /v1/candidates/import
    csv_body = (
        "topdev_id,full_name,email,phone,skills,years_experience,cv_text\n"
        "TD-9901,Nguyen Source Job,source.job@example.vn,0912345601,Python;SQL,5,Backend dev\n"
    ).encode()
    r = client.post(
        "/v1/candidates/import",
        data={"board": "topdev", "source_tag": topdev_tag},
        files={"file": ("tagged.csv", csv_body, "text/csv")},
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    assert r.status_code == 202

    # 2. Row-level source_tag inside ITviec JSON (no job-level tag)
    itviec_json = json.dumps({
        "candidates": [{
            "itviec_id": "ITV-9902",
            "ho_ten": "Tran Source Row",
            "email": "source.row@example.vn",
            "so_dien_thoai": "0912345602",
            "ky_nang": ["Java", "Kafka"],
            "kinh_nghiem_nam": 6,
            "cv_text": "Java systems engineer",
            "source_tag": itviec_tag,
        }]
    }).encode()
    r2 = client.post(
        "/v1/candidates/import",
        data={"board": "itviec"},
        files={"file": ("tagged.json", itviec_json, "application/json")},
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    assert r2.status_code == 202

    # 3. Bad source_tag (contains 8+ digits like a phone) refused with 422
    r_bad = client.post(
        "/v1/candidates/import",
        data={"board": "topdev", "source_tag": "0912345678"},
        files={"file": ("tagged.csv", csv_body, "text/csv")},
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    assert r_bad.status_code == 422

    run_worker()

    with psycopg.connect(admin_dsn()) as aconn:
        rows = dict(aconn.execute(
            "select c.full_name, (s.source_tag, s.posting_id::text) "
            "from candidates c join candidate_sources s on s.candidate_id = c.id "
            "where c.full_name in ('Nguyen Source Job', 'Tran Source Row')"
        ).fetchall())
        cid_job = str(aconn.execute("select id from candidates where full_name = 'Nguyen Source Job'").fetchone()[0])

    assert rows["Nguyen Source Job"] == (topdev_tag, by_ch["topdev"]["id"])
    assert rows["Tran Source Row"] == (itviec_tag, by_ch["itviec"]["id"])

    # Candidate Sources tab shows data-source-tag
    page = client.get(f"/candidates/{cid_job}?tab=sources")
    assert page.status_code == 200
    assert f'data-source-tag="{topdev_tag}"' in page.text


def test_existing_three_board_fixtures_keep_exact_counts(fresh_db, client):
    login(client, "cb_recruiter")
    totals = {"created": 0, "merged": 0, "needs_review": 0}
    for board, name in (("itviec", "itviec_export.json"), ("topdev", "topdev_export.csv"), ("linkedin", "linkedin_export.csv")):
        jid = upload_ok(client, board, (FIXTURES / name).read_bytes(), name)
        run_worker()
        st = client.get(f"/v1/imports/{jid}").json()
        assert st["status"] == "done"
        for k in totals:
            totals[k] += st[k]
    assert totals == {"created": 42, "merged": 21, "needs_review": 2}


def test_cross_pod_import_cannot_link_another_pods_posting(fresh_db, admin_conn, sims_server, client):
    """Row 13 review fix: Pod B importing with Pod A's source_tag must not link candidate_sources.posting_id to Pod A."""
    from app.config import tenants as tenant_config
    from app.core import postings

    rid = open_requisition(admin_conn, tenant="silico", pod="pod-a", status="open", title="Pod A Only Seat")
    channels = tenant_config.posting_channels("silico")
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "silico", "pod-a", "recruiter")
            created = postings.publish(conn, rid, ["linkedin"], allowed_channels=channels)
    run_worker()
    pod_a_tag = created[0]["source_tag"]

    login(client, "silico_pod_b")
    csv_body = (
        "topdev_id,full_name,email,phone,skills,years_experience,cv_text,source_tag\n"
        f"TD-PODB-1,Vo Pod B Import,podb.import@example.vn,0912345699,Go;SQL,4,Backend dev,{pod_a_tag}\n"
    ).encode()
    r = client.post(
        "/v1/candidates/import",
        data={"board": "topdev", "source_tag": pod_a_tag},
        files={"file": ("podb.csv", csv_body, "text/csv")},
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    assert r.status_code == 202
    run_worker()

    with psycopg.connect(admin_dsn()) as aconn:
        tag, pid = aconn.execute(
            "select s.source_tag, s.posting_id from candidates c join candidate_sources s on s.candidate_id = c.id "
            "where c.full_name = 'Vo Pod B Import'"
        ).fetchone()
    assert tag is None, "Pod B import must drop another pod's source_tag too"
    assert pid is None, "Pod B import must never link to Pod A's job_postings row"
