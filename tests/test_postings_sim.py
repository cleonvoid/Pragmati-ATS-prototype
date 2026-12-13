"""Row 13 acceptance tests (C-13-001): job board simulators and SimJobBoards adapter (AC-13-02..05)."""

import uuid

import httpx
import pytest

from conftest import SIMS_BASE


def test_sim_boards_publish_idempotent_and_remove(fresh_db, sims_server):
    req_ref = str(uuid.uuid4())
    tag = f"req-{req_ref[:8]}-itviec"
    body = {
        "tenant_id": "carbon_bank",
        "requisition_ref": req_ref,
        "source_tag": tag,
        "title": "Senior Risk Engineer",
        "headcount": 2,
        "branch_code": "CB-HN-01",
    }
    r1 = httpx.post(f"{SIMS_BASE}/sim/boards/itviec/jobs", json=body, headers={"Idempotency-Key": f"pub-{req_ref}-1"}, timeout=5)
    assert r1.status_code == 201
    ext1 = r1.json()["external_id"]
    assert r1.json()["status"] == "live"
    assert r1.json()["source_tag"] == tag

    # Same requisition_ref posted again with a new key: idempotent, returns same external_id
    r2 = httpx.post(f"{SIMS_BASE}/sim/boards/itviec/jobs", json=body, headers={"Idempotency-Key": f"pub-{req_ref}-2"}, timeout=5)
    assert r2.status_code == 200
    assert r2.json()["external_id"] == ext1

    # Remove is idempotent too
    d1 = httpx.delete(f"{SIMS_BASE}/sim/boards/itviec/jobs/{ext1}", headers={"Idempotency-Key": f"rem-{req_ref}-1"}, timeout=5)
    assert d1.status_code == 200
    assert d1.json()["status"] == "removed"
    d2 = httpx.delete(f"{SIMS_BASE}/sim/boards/itviec/jobs/{ext1}", headers={"Idempotency-Key": f"rem-{req_ref}-2"}, timeout=5)
    assert d2.status_code == 200
    assert d2.json()["status"] == "removed"


def test_sim_boards_careers_list_and_html_inspector(fresh_db, sims_server):
    req_ref = str(uuid.uuid4())
    tag = f"req-{req_ref[:8]}-careers"
    r = httpx.post(
        f"{SIMS_BASE}/sim/boards/careers/jobs",
        json={"tenant_id": "carbon_bank", "requisition_ref": req_ref, "source_tag": tag,
              "title": "Cloud Architect", "headcount": 1, "branch_code": "CB-HN-01"},
        headers={"Idempotency-Key": f"pub-{req_ref}"},
        timeout=5,
    )
    assert r.status_code == 201
    ext_id = r.json()["external_id"]

    listing = httpx.get(f"{SIMS_BASE}/sim/boards/careers/carbon_bank", timeout=5)
    assert listing.status_code == 200
    jobs = listing.json()["jobs"]
    assert any(j["source_tag"] == tag and j["title"] == "Cloud Architect" for j in jobs)

    page = httpx.get(f"{SIMS_BASE}/sim/boards", timeout=5)
    assert page.status_code == 200
    assert tag in page.text

    # Remove takes it off careers listing
    httpx.delete(f"{SIMS_BASE}/sim/boards/careers/jobs/{ext_id}", headers={"Idempotency-Key": f"rem-{req_ref}"}, timeout=5)
    after = httpx.get(f"{SIMS_BASE}/sim/boards/careers/carbon_bank", timeout=5).json()["jobs"]
    assert not any(j["source_tag"] == tag for j in after)


def test_sim_boards_faults_and_adapter_retryable(fresh_db, sims_server):
    from app.adapters.job_boards import SimJobBoards

    adapter = SimJobBoards()
    # Inject transient 503 x 1
    f = httpx.post(f"{SIMS_BASE}/sim/boards/topdev/fail-next", json={"count": 1, "status_code": 503}, timeout=5)
    assert f.status_code == 200

    req_ref = str(uuid.uuid4())
    payload = {"tenant_id": "carbon_bank", "requisition_ref": req_ref, "source_tag": f"req-{req_ref[:8]}-topdev",
               "title": "Backend Engineer", "headcount": 1, "branch_code": "CB-HN-01"}
    d1 = adapter.publish("topdev", payload, f"k-{req_ref}-1")
    assert d1.status == "failed" and d1.retryable is True and d1.detail == "http_503"

    # Next call succeeds
    d2 = adapter.publish("topdev", payload, f"k-{req_ref}-2")
    assert d2.status == "delivered" and d2.retryable is False and d2.external_id

    # Permanent 400 sets retryable=False
    httpx.post(f"{SIMS_BASE}/sim/boards/topdev/fail-next", json={"count": 1, "status_code": 400}, timeout=5)
    d3 = adapter.remove("topdev", d2.external_id, f"r-{req_ref}-1")
    assert d3.status == "failed" and d3.retryable is False and d3.detail == "http_400"


def test_sim_boards_sample_export_carries_source_tag(fresh_db, sims_server):
    req_ref = str(uuid.uuid4())
    tag = f"req-{req_ref[:8]}-topdev"
    r = httpx.post(
        f"{SIMS_BASE}/sim/boards/topdev/jobs",
        json={"tenant_id": "carbon_bank", "requisition_ref": req_ref, "source_tag": tag,
              "title": "Platform Engineer", "headcount": 1, "branch_code": "CB-HN-01"},
        headers={"Idempotency-Key": f"pub-{req_ref}"},
        timeout=5,
    )
    ext_id = r.json()["external_id"]
    exp = httpx.get(f"{SIMS_BASE}/sim/boards/topdev/jobs/{ext_id}/sample-export", timeout=5)
    assert exp.status_code == 200
    assert tag in exp.text
    assert "source_tag" in exp.text
