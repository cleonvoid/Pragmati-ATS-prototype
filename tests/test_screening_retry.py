"""C-16-001 (built by C-16-005): Retry failed CVs (SPEC-16 FR-16-10; AC-16-09).

POST …/screenings/{run_id}/retry enqueues one outbox `screening.retry` {run_id}; the worker moves `failed` and
`not_screened ai_paused` rows back to pending and enqueues one `screening.score` each. Scored rows are not touched.
Name keywords for `pytest -k`: retry.
"""

import re

import html
import psycopg
import pytest

from conftest import (PAUSED_REFUSAL, PROVIDER_STOPPED_REFUSAL, admin_dsn, events_named, failed_text, fault_state, login, make_due, retry_run,
                      run_page, run_results, run_row, run_with, run_worker, set_fault, switch_ai)

FINAL_SCORED = {"scored", "insufficient_evidence"}


def admin():
    return psycopg.connect(admin_dsn(), autocommit=True)


def failed_and_scored(client, n_failed: int = 2, n_scored: int = 3):
    """A finished Silico Pod A run with n_failed rows failed (http_500, 3 tries each) and n_scored scored.
    The scored rows' outbox jobs are held back an hour while the faults are used up, then made due."""
    rid, run_id, ids = run_with(client, n_failed + n_scored)
    failed, scored = ids[:n_failed], ids[n_failed:]
    with admin() as a:
        n = a.execute("update outbox set next_try_at = now() + interval '1 hour' where kind = 'screening.score' "
                      "and payload->>'run_id' = %s and payload->>'candidate_id' = any(%s)", (run_id, scored)).rowcount
    assert n == n_scored
    set_fault("http_500", 3 * n_failed)
    run_worker(wait_backoff=True)  # the failing rows' three tries (1 s, 2 s apart); stops when only the held rows wait
    assert make_due()
    run_worker()
    assert fault_state()["remaining"] == 0
    with admin() as a:
        results = run_results(a, run_id)
    assert {(results[c]["status"], results[c]["reason_code"]) for c in failed} == {("failed", "http_500")}
    assert all(results[c]["status"] in FINAL_SCORED for c in scored)
    assert run_row(run_id)["finished_at"] is not None
    return rid, run_id, failed, scored


def retries(run_id: str) -> tuple[list, list, int]:
    """(screening_retry_requested events, screening_retried events, screening.retry outbox rows) of a run."""
    with admin() as a:
        return (events_named(a, "screening_retry_requested", run_id=run_id), events_named(a, "screening_retried", run_id=run_id),
                a.execute("select count(*) from outbox where kind = 'screening.retry' and payload->>'run_id' = %s",
                          (run_id,)).fetchone()[0])


def test_retry_moves_only_failed_rows_and_sends_only_them(client, sim):
    rid, run_id, failed, scored = failed_and_scored(client)
    page = run_page(client, rid, run_id).text
    assert 'data-form="retry-failed"' in page and failed_text("http_500") in html.unescape(page)
    with admin() as a:
        before = {c: r for c, r in run_results(a, run_id).items() if c in scored}
    sent = sim.count()
    r = retry_run(client, rid, run_id)
    assert r.status_code == 303 and r.headers["location"].endswith(f"/requisitions/{rid}/screenings/{run_id}")
    with admin() as a:
        keys = [k for (k,) in a.execute("select idempotency_key from outbox where kind = 'screening.retry' "
                                        "and payload->>'run_id' = %s", (run_id,))]
    assert len(keys) == 1 and re.fullmatch(rf"screening-retry:{run_id}:[0-9a-f-]{{36}}", keys[0])
    run_worker()
    assert sim.count() == sent + 2, "only the 2 failed CVs are sent again, 0 requests for the 3 scored"
    with admin() as a:
        after = run_results(a, run_id)
    assert all(after[c]["status"] in FINAL_SCORED for c in failed)
    assert {c: after[c] for c in scored} == before, "scored rows are not touched"
    requested, retried, _ = retries(run_id)
    assert requested == [{"run_id": run_id}] and retried == [{"run_id": run_id, "candidates": 2}]
    assert run_row(run_id)["finished_at"] is not None
    assert 'data-form="retry-failed"' not in run_page(client, rid, run_id).text


def test_retry_refused_while_ai_is_off(client, sim):
    rid, run_id, failed, _ = failed_and_scored(client)
    assert switch_ai(client, "silico_delivery_lead", False).status_code == 303
    login(client, "silico_pod_a")
    r = retry_run(client, rid, run_id)
    assert r.status_code == 409 and "ai_paused" in r.text and PAUSED_REFUSAL in r.text
    assert retries(run_id) == ([], [], 0)


def test_retry_nothing_to_retry(client, sim):
    rid, run_id, _ = run_with(client, 2)
    run_worker()
    assert 'data-form="retry-failed"' not in run_page(client, rid, run_id).text
    r = retry_run(client, rid, run_id)
    assert r.status_code == 409 and "nothing_to_retry" in r.text
    assert retries(run_id) == ([], [], 0)


def test_retry_does_not_clear_a_provider_auth_halt(client, sim):
    sim.mode("401")
    rid, run_id, _ = run_with(client, 3)
    run_worker(skip_backoff=True)
    sim.mode("ok")
    with admin() as a:
        before = run_results(a, run_id)
    assert run_row(run_id)["halted_reason"] == "provider_auth"
    r = retry_run(client, rid, run_id)
    assert r.status_code == 409 and 'data-refused="provider_stopped"' in r.text and PROVIDER_STOPPED_REFUSAL in r.text
    run_worker()
    with admin() as a:
        assert run_results(a, run_id) == before
    assert run_row(run_id)["halted_reason"] == "provider_auth"


@pytest.mark.parametrize("reason", ["provider_auth", "provider_credit"])
def test_retry_refused_on_a_provider_halt_even_with_failed_rows(client, sim, reason):
    """Hoang, Dec 10 (C-16-005): a run the provider stopped (provider_auth or provider_credit) is never re-queued, even
    if it also holds failed rows: Retry would hit the same key or account. 409, a plain message, screening_refused."""
    rid, run_id, failed, _ = failed_and_scored(client)
    with admin() as a:
        a.execute("update screening_runs set halted_reason = %s where id = %s", (reason, run_id))
    login(client, "silico_pod_a")
    assert 'data-form="retry-failed"' not in run_page(client, rid, run_id).text, "no button on a provider halt"
    r = retry_run(client, rid, run_id)
    assert r.status_code == 409 and 'data-refused="provider_stopped"' in r.text and PROVIDER_STOPPED_REFUSAL in r.text
    assert retries(run_id) == ([], [], 0), "nothing re-queued"
    run_worker()
    with admin() as a:
        refused = events_named(a, "screening_refused", requisition_id=rid, code="provider_stopped")
        assert {run_results(a, run_id)[c]["status"] for c in failed} == {"failed"}
    assert len(refused) == 1


def test_retry_double_click_retries_once(client, sim):
    rid, run_id, failed, _ = failed_and_scored(client)
    sent = sim.count()
    assert retry_run(client, rid, run_id).status_code == 303
    assert retry_run(client, rid, run_id).status_code == 303
    run_worker()
    requested, retried, jobs = retries(run_id)
    assert len(requested) == 2 and jobs == 2
    assert retried == [{"run_id": run_id, "candidates": 2}], "the second job moves 0 rows: no event"
    assert sim.count() == sent + 2


def test_retry_paused_rows_after_resume(client, sim):
    rid, run_id, ids = run_with(client, 3)
    assert switch_ai(client, "silico_delivery_lead", False).status_code == 303
    run_worker()
    assert run_row(run_id)["halted_reason"] == "ai_paused" and sim.count() == 0
    assert switch_ai(client, "silico_delivery_lead", True).status_code == 303
    login(client, "silico_pod_a")
    assert 'data-form="retry-failed"' in run_page(client, rid, run_id).text
    assert retry_run(client, rid, run_id).status_code == 303
    run_worker()
    with admin() as a:
        assert all(r["status"] in FINAL_SCORED for r in run_results(a, run_id).values())
    run = run_row(run_id)
    assert run["halted_reason"] is None and run["finished_at"] is not None and sim.count() == 3


def test_retry_another_pod_or_tenant_is_404(client, sim):
    rid, run_id, _, _ = failed_and_scored(client)
    for persona in ("silico_pod_b", "cb_recruiter"):
        login(client, persona)
        assert retry_run(client, rid, run_id).status_code == 404, persona
    assert retries(run_id) == ([], [], 0)
