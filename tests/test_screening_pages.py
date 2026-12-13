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

from conftest import (add_candidates, admin_dsn, login, new_requisition, page_results, run_page, run_worker, start_run)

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


def test_pages_score_or_sort_without_a_criterion_says_so(ranked, client):
    rid, run_id, ids = ranked
    everyone = page_results(run_page(client, rid, run_id).text)
    for params in ({"min": 50}, {"sort": "criterion"}, {"min": 50, "sort": "criterion"}):
        r = run_page(client, rid, run_id, **params)
        assert "data-needs-criterion" in r.text and page_results(r.text) == everyone, params
    assert "data-needs-criterion" not in run_page(client, rid, run_id).text
    assert "data-needs-criterion" not in run_page(client, rid, run_id, criterion=2, min=50).text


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


def test_pages_requisition_page_has_criteria_and_screen_forms(fresh_db, client):
    rid = new_requisition(client)
    page = client.get(f"/requisitions/{rid}").text
    assert 'data-form="criteria"' in page and 'data-form="screen-filters"' in page


def test_pages_unfinished_run_polls_and_finished_stops(fresh_db, client):
    rid = new_requisition(client)
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        add_candidates(admin, "silico", 2)
    run_id = start_run(client, rid)
    waiting = client.get(f"/requisitions/{rid}/screenings/{run_id}?criterion=2&min=50", headers={"HX-Request": "true"})
    assert "<html" not in waiting.text  # a poll gets only the part that changes
    assert "hx-trigger" in waiting.text and "criterion=2&amp;min=50" in waiting.text  # the poll keeps the filter
    run_worker()
    assert "hx-trigger" not in client.get(f"/requisitions/{rid}/screenings/{run_id}", headers={"HX-Request": "true"}).text


def test_pages_every_failure_reads_plain_english():
    """SPEC-17 FR-17-10 replaces raw snake_case error codes with plain-English guidance while keeping Retry."""
    from app.web.screening import status_text
    base = {"status": "failed", "band": None, "score": None}
    assert status_text({**base, "reason_code": "timeout"}) == "The AI didn't answer in time. Use Retry failed CVs."
    assert status_text({**base, "reason_code": "malformed_output"}) == "The AI gave an unreadable answer. Use Retry failed CVs."


def test_pages_past_runs_list_is_pod_scoped_newest_first(fresh_db, client):
    rid = new_requisition(client)  # Pod A
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        add_candidates(admin, "silico", 1)
    first = start_run(client, rid)
    run_worker()
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        add_candidates(admin, "silico", 1)  # a different candidate set, so Start makes a second run
    second = start_run(client, rid)
    page = client.get(f"/requisitions/{rid}").text
    listed = re.findall(r'<li data-run="([0-9a-f-]{36})"', page)
    assert listed == [second, first]
    assert f'/requisitions/{rid}/screenings/{first}"' in page
    login(client, "silico_pod_b")
    assert client.get(f"/requisitions/{rid}").status_code == 404  # Pod A's requisition: no list, no ids
    own = new_requisition(client, "silico_pod_b")
    assert "data-runs" not in client.get(f"/requisitions/{own}").text


def test_pages_criterion_filter_takes_only_an_index_of_the_runs_criteria(ranked, client):
    rid, run_id, _ = ranked
    for bad in ("<script>alert(1)</script>", "99", "0", "-1", "2'--"):
        text = run_page(client, rid, run_id, criterion=bad, min=0).text
        assert "<script>alert" not in text and "alert(1)" not in text and "'--" not in text, bad  # never echoed
        assert "(criterion " not in text, bad  # not applied
    assert "(criterion 2)" in run_page(client, rid, run_id, criterion=2, min=0).text
