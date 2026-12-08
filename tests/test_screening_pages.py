"""C-15-001 (built by C-15-007): the run page (SPEC-15 FR-15-19; AC-15-25, and the final-state texts of AC-15-10, 12, 20,
21 shown in test_screening_worker.py).

The contract these tests pin: GET /requisitions/{id}/screenings/{run_id}[?criterion=<1..8>&min=<0..100>&sort=criterion]:
one element per result marked data-result="<candidate_id>" with data-status, data-band and data-score; order band A→D,
then score, then the rest; ?criterion=N&min=M keeps rows whose criterion N scored at least M; sort=criterion orders by
criterion N's score, highest first. Both read stored rows only. No reject or advance control.

Name keywords for `pytest -k`: pages.
"""

import re

import psycopg
import pytest

from conftest import (add_candidates, admin_dsn, new_requisition, page_results, run_page, run_worker, start_run)

# Stand-in scores against CRITERIA (React production experience / Leads code reviews / Vietnamese and English):
CVS = {
    "A": ["React production experience", "Leads code reviews", "Vietnamese and English"],  # 100, 100, 100 → A
    "B": ["React production experience", "Vietnamese and English"],  # 100, 0, 100 → 67 B
    "D": ["Leads code"],  # 0, 67, 0 → 22 D
    "none": ["Hobbies: football"],  # no quote anywhere → insufficient evidence
}


@pytest.fixture
def ranked(fresh_db, client):
    rid = new_requisition(client)
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        ids = {key: add_candidates(admin, "silico", 1, lines=lines)[0] for key, lines in CVS.items()}
    run_id = start_run(client, rid)
    run_worker()
    return rid, run_id, ids


def test_pages_order_band_then_score_then_the_rest(ranked, client):
    rid, run_id, ids = ranked
    r = run_page(client, rid, run_id)
    assert r.status_code == 200
    assert page_results(r.text) == [ids["A"], ids["B"], ids["D"], ids["none"]]
    row = r.text.split(f'data-result="{ids["A"]}"', 1)[1].split("data-result=", 1)[0]
    assert 'data-band="A"' in row and 'data-score="100"' in row
    assert "Insufficient evidence" in r.text.split(f'data-result="{ids["none"]}"', 1)[1]


def test_pages_filter_by_one_criterion(ranked, client):
    rid, run_id, ids = ranked
    r = run_page(client, rid, run_id, criterion=2, min=50)
    assert r.status_code == 200 and page_results(r.text) == [ids["A"], ids["D"]]


def test_pages_sort_by_one_criterion(ranked, client):
    rid, run_id, ids = ranked
    r = run_page(client, rid, run_id, criterion=2, sort="criterion")
    assert page_results(r.text)[:2] == [ids["A"], ids["D"]]


def test_pages_filter_and_sort_call_no_model(client, live):
    rid = new_requisition(client)
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        add_candidates(admin, "silico", 2)
    run_id = start_run(client, rid)
    run_worker()
    sent = live.count()
    for params in ({"criterion": 2, "min": 50}, {"criterion": 1, "sort": "criterion"}, {"criterion": 3, "min": 0, "sort": "criterion"}):
        assert run_page(client, rid, run_id, **params).status_code == 200
    assert live.count() == sent


def test_pages_no_reject_or_advance_control(ranked, client):
    rid, run_id, ids = ranked
    page = run_page(client, rid, run_id).text
    assert not re.search(r'data-action="(reject|advance|approve|shortlist)"', page)
    assert not re.search(r'action="[^"]*/(hires|submittals|shortlists|decisions)', page)


def test_pages_unknown_run_is_404(fresh_db, client):
    rid = new_requisition(client)
    assert run_page(client, rid, "00000000-0000-0000-0000-000000000000").status_code == 404


def test_pages_bad_filter_values_are_refused_or_ignored_not_500(ranked, client):
    rid, run_id, _ = ranked
    for params in ({"criterion": 9}, {"criterion": "x"}, {"min": 101, "criterion": 1}, {"sort": "band;drop"}):
        assert run_page(client, rid, run_id, **params).status_code in (200, 422), params
