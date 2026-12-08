"""C-15-001 (built by C-15-006 and C-15-007): starting a screening run (SPEC-15 FR-15-02…04; AC-15-02, 03, 04).

The contract these tests pin (SPEC-15 API contract):
- POST /requisitions/{id}/screenings/preview (form: skill, seniority, availability): 200 confirm fragment marked
  data-screening-confirm, data-candidates="N", data-scorer="standin" | "live"; live adds data-est-max-usd and
  data-remaining-usd. Or 422 with data-refused="<code>". The preview creates nothing.
- POST /requisitions/{id}/screenings (the same form + confirm=1): 303 to /requisitions/{id}/screenings/{run_id}, or 422
  with data-refused="<code>" and no run, no result row, no outbox row; event screening_refused {requisition_id, code}.
- A run: screening_runs (criteria snapshot, criteria_sha256 over the lines joined by "\n", model_code, candidates), one
  pending screening_results row and one outbox row (kind screening.score, key screen:<run_id>:<candidate_id>) per
  candidate, written in the starting transaction. A second Start while the run is unfinished returns that run.

Name keywords for `pytest -k`: runs.
"""

import hashlib
import re

import psycopg
import pytest

from conftest import (CRITERIA, admin_dsn, add_candidates, events_named, login, open_requisition, run_results, screen,
                      set_criteria, start_run)

STANDIN_TEXT = "Stand-in scorer: no cost, not AI"


@pytest.fixture
def silico(fresh_db, client):
    """Pod A, an open requisition with criteria, 3 candidates with the screening skill."""
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        rid = open_requisition(admin, "silico", "pod-a")
        ids = add_candidates(admin, "silico", 3)
    login(client, "silico_pod_a")
    assert set_criteria(client, rid, CRITERIA).status_code == 303
    return rid, ids


def counts(rid: str) -> tuple[int, int, int]:
    """(runs, result rows, screening.score outbox rows) of a requisition."""
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        runs = admin.execute("select count(*) from screening_runs where requisition_id = %s", (rid,)).fetchone()[0]
        results = admin.execute("select count(*) from screening_results r join screening_runs s on s.id = r.run_id "
                                "where s.requisition_id = %s", (rid,)).fetchone()[0]
        outbox = admin.execute("select count(*) from outbox where kind = 'screening.score' and payload->>'run_id' in "
                               "(select id::text from screening_runs where requisition_id = %s)", (rid,)).fetchone()[0]
    return runs, results, outbox


def refused(r, code: str) -> None:
    assert r.status_code == 422, f"expected 422 {code}, got {r.status_code}"
    found = re.search(r'data-refused="([a-z_]+)"', r.text)
    assert found and found.group(1) == code, f"expected data-refused={code}, got {found and found.group(1)}"


# AC-15-02 -------------------------------------------------------------------------------------------------------------


def test_runs_refused_without_criteria(fresh_db, client):
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        rid = open_requisition(admin, "silico", "pod-a")
        add_candidates(admin, "silico", 2)
    login(client, "silico_pod_a")
    refused(screen(client, rid, preview=True), "no_criteria")
    refused(screen(client, rid), "no_criteria")
    assert counts(rid) == (0, 0, 0)
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        assert events_named(admin, "screening_refused", requisition_id=rid, code="no_criteria")


def test_runs_refused_for_a_carbon_bank_requisition_not_open(fresh_db, client):
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        rid = open_requisition(admin, "carbon_bank", "cb-ta", status="pending_approval", title="Teller")
        add_candidates(admin, "carbon_bank", 2)
    login(client, "cb_recruiter")
    assert set_criteria(client, rid, CRITERIA).status_code == 303
    refused(screen(client, rid), "requisition_not_open")
    assert counts(rid) == (0, 0, 0)


def test_runs_refused_with_no_candidates(silico, client):
    rid, _ = silico
    refused(screen(client, rid, skill="NoSuchSkill15"), "no_candidates")
    assert counts(rid) == (0, 0, 0)


def test_runs_refused_with_151_candidates(silico, client):
    rid, _ = silico
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        add_candidates(admin, "silico", 148)  # 3 + 148 = 151
    r = screen(client, rid)
    refused(r, "too_many_candidates")
    assert "Narrow the filters to 150 or fewer" in r.text
    assert counts(rid) == (0, 0, 0)


def test_runs_150_candidates_are_allowed(silico, client):
    rid, _ = silico
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        add_candidates(admin, "silico", 147)
    r = screen(client, rid, preview=True)
    assert r.status_code == 200 and 'data-candidates="150"' in r.text, r.text[:300]


# AC-15-03 -------------------------------------------------------------------------------------------------------------


def test_runs_preview_shows_the_exact_count_and_the_standin(silico, client):
    rid, _ = silico
    r = screen(client, rid, preview=True)
    assert r.status_code == 200, r.status_code
    assert "data-screening-confirm" in r.text and 'data-candidates="3"' in r.text
    assert 'data-scorer="standin"' in r.text and STANDIN_TEXT in r.text
    assert "data-est-max-usd" not in r.text
    assert counts(rid) == (0, 0, 0), "the preview creates nothing"


def test_runs_preview_live_shows_estimate_and_remaining_budget(silico, client, live):
    rid, _ = silico
    r = screen(client, rid, preview=True)
    assert r.status_code == 200, r.status_code
    assert 'data-scorer="live"' in r.text and 'data-candidates="3"' in r.text
    est = re.search(r'data-est-max-usd="([0-9.]+)"', r.text)
    remaining = re.search(r'data-remaining-usd="([0-9.]+)"', r.text)
    assert est and float(est.group(1)) > 0, "no estimated maximum cost"
    assert remaining and remaining.group(1) == "5.00", "a fresh ledger leaves the whole $5.00 cap"
    assert "estimated maximum cost $" in r.text and "remaining budget $" in r.text
    assert live.count() == 0, "the preview calls no model"
    assert counts(rid) == (0, 0, 0)


# AC-15-04 -------------------------------------------------------------------------------------------------------------


def test_runs_start_writes_run_results_and_outbox_together(silico, client):
    rid, ids = silico
    run_id = start_run(client, rid)
    assert counts(rid) == (1, 3, 3)
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        run = admin.execute("select criteria, criteria_sha256, model_code, candidates, created_at, pod_id "
                            "from screening_runs where id = %s", (run_id,)).fetchone()
        keys = {r[0]: r[1] for r in admin.execute(
            "select idempotency_key, created_at from outbox where kind = 'screening.score' and payload->>'run_id' = %s",
            (run_id,))}
        results = run_results(admin, run_id)
        started = events_named(admin, "screening_started", run_id=run_id)
    criteria, sha, model, n, created_at, pod = run
    assert criteria == CRITERIA and sha == hashlib.sha256("\n".join(CRITERIA).encode()).hexdigest()
    assert model == "standin-v1" and n == 3 and pod == "pod-a"
    assert set(keys) == {f"screen:{run_id}:{cid}" for cid in ids}
    assert set(keys.values()) == {created_at}, "the run and its outbox rows are written in one transaction"
    assert {r["status"] for r in results.values()} == {"pending"} and set(results) == set(ids), "nothing scored in the request"
    assert len(started) == 1 and started[0]["candidates"] == 3 and started[0]["live"] is False


def test_runs_second_start_returns_the_unfinished_run(silico, client):
    rid, _ = silico
    first = start_run(client, rid)
    assert start_run(client, rid) == first
    assert counts(rid) == (1, 3, 3)


def test_runs_keep_their_criteria_snapshot(silico, client):
    rid, _ = silico
    run_id = start_run(client, rid)
    assert set_criteria(client, rid, ["Kubernetes in production"]).status_code == 303
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        assert admin.execute("select criteria from screening_runs where id = %s", (run_id,)).fetchone()[0] == CRITERIA
