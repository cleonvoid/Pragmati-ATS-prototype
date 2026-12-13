"""C-15-001 (built by C-15-006, with C-15-004 and 005): the worker scores a run (SPEC-15 FR-15-05, 09, 12, 13, 16, 17, 21;
AC-15-04 (worker side), 08, 10, 11, 12, 13, 16, 17, 19, 20, 21, 23, 24).

The contract these tests pin: outbox kind screening.score (payload ids only), handled by the worker as system; per result
row: claim (pending → running, or running claimed over 10 minutes ago), L9 → not_screened confidential, mask(purpose=
"model") Withheld → not_screened <code>, cache hit, else reserve → call (no transaction) → validate → settle → store.
screening_results has status, reason_code, band, score, per_criterion jsonb, model_code, cache_hit, cost_usd, chunks,
citations_dropped, citations_flagged, flagged_lines, claimed_at. The run page marks each row data-result="<candidate_id>"
with data-status and data-chunks. The live tests patch app.adapters.scoring.select to the fake endpoint (conftest `live`).

Name keywords for `pytest -k`: worker, cache, cap, claim.
"""

import html
import json
import threading
from decimal import Decimal

import psycopg
import pytest

from conftest import (PINNED_MODEL, BAD_SPAN_QUOTE, CRITERIA, DEFAULT_CV_LINES, admin_dsn, add_candidates, events_named, fake_scorer,
                      ledger, load_injection_cvs, login, need, new_requisition, run_page, run_results, run_worker, screen,
                      screening_cv, set_criteria, set_spent, start_run)

import pii_scan

D = Decimal
NEW_EVENTS = ("screening_started", "screening_refused", "screening_evaluated", "screening_not_screened", "screening_failed",
              "scoring_cap_reached", "llm_cost_overrun", "scoring_reservation_swept", "screening_run_finished",
              "scoring_run_halted")


def admin():
    return psycopg.connect(admin_dsn(), autocommit=True)


def run_with(client, n: int = 1, persona: str = "silico_pod_a", **kw) -> tuple[str, str, list[str]]:
    """A requisition with CRITERIA, n new candidates, a started run. Returns (requisition id, run id, candidate ids)."""
    rid = new_requisition(client, persona)
    tenant = "carbon_bank" if persona.startswith("cb_") else "silico"
    with admin() as a:
        ids = add_candidates(a, tenant, n, **kw)
    return rid, start_run(client, rid), ids


def withheld_candidate(a, tenant: str = "silico") -> tuple[str, str]:
    """A candidate whose phone is glued to a label (SPEC-08 CV-PII-16's shape): the masker misses it and mask() withholds
    the CV with leftover_digits. Returns (id, a line of the CV no request may ever carry)."""
    from app.seed import insert_candidate

    marker = "Withheld marker line: chess club treasurer"
    person = {"name": "Lâm Hữu Thử", "email": "test.screen.withheld@example.vn", "phone": "0977015099",
              "skills": ["Screenlang15"], "cv": f"Họ tên / Name: Lâm Hữu Thử\n{marker}\nKỹ năng / Skills: Go, SQL\nSĐT0977015099\n"}
    cid = insert_candidate(a, tenant, person, seniority="senior", availability="available" if tenant == "silico" else None)
    return str(cid), marker


# AC-15-04 (worker side), AC-15-05 -------------------------------------------------------------------------------------


def test_worker_standin_run_finishes(fresh_db, client):
    rid, run_id, ids = run_with(client, 3)
    run_worker()
    with admin() as a:
        results = run_results(a, run_id)
        finished = a.execute("select finished_at from screening_runs where id = %s", (run_id,)).fetchone()[0]
        evaluated = events_named(a, "screening_evaluated", run_id=run_id)
        summary = events_named(a, "screening_run_finished", run_id=run_id)
        outbox = {r[0] for r in a.execute("select status from outbox where kind = 'screening.score' and payload->>'run_id' = %s", (run_id,))}
    assert {r["status"] for r in results.values()} <= {"scored", "insufficient_evidence"}
    assert finished is not None and len(summary) == 1 and summary[0]["scored"] + summary[0]["insufficient"] == 3
    assert sorted(e["candidate_id"] for e in evaluated) == sorted(ids)
    assert all(e["model"] == "standin-v1" and e["cache_hit"] is False and e["token_cost_usd"] == 0 for e in evaluated)
    assert outbox == {"done"}


def test_worker_live_scores_with_quotes_and_counts_the_cost(client, live):
    rid, run_id, ids = run_with(client, 2)
    run_worker()
    assert live.count() == 2
    with admin() as a:
        results = run_results(a, run_id)
        spent, reserved = ledger(a)
    for r in results.values():
        # row 20: scores follow the word overlap (50, 66, 100), and "Leads code reviews" finds "Led code reviews…" (2 of 3 words)
        assert (r["status"], r["band"], r["score"], r["model_code"]) == ("scored", "B", 72, PINNED_MODEL)
        assert [c["quotes"] for c in r["per_criterion"]] == [
            ["Experience: Built React dashboards for a logistics company."], ["Led code reviews for a team of four engineers."],
            ["Languages: Vietnamese and English."]]
        assert r["cost_usd"] > 0 and r["cache_hit"] is False and r["chunks"] == 1
    assert spent == sum(r["cost_usd"] for r in results.values()) and reserved == 0


# AC-15-11 -------------------------------------------------------------------------------------------------------------


def test_worker_cache_serves_a_second_run_and_misses_on_new_criteria(client, live):
    rid, first, ids = run_with(client, 3)
    run_worker()
    assert live.count() == 3
    second = start_run(client, rid)
    assert second != first, "the first run is finished, so Screen makes a new run"
    run_worker()
    assert live.count() == 3, "a cache hit sends nothing"
    with admin() as a:
        hits = run_results(a, second)
        evaluated = events_named(a, "screening_evaluated", run_id=second)
    assert all(r["cache_hit"] and r["cost_usd"] == 0 and r["status"] == "scored" for r in hits.values())
    assert len(evaluated) == 3 and all(e["cache_hit"] is True and e["token_cost_usd"] == 0 for e in evaluated)
    assert set_criteria(client, rid, CRITERIA + ["Kubernetes in production"]).status_code == 303
    third = start_run(client, rid)
    run_worker()
    assert live.count() == 6, "changed criteria: 0% hits"
    with admin() as a:
        assert not any(r["cache_hit"] for r in run_results(a, third).values())


# AC-15-08 -------------------------------------------------------------------------------------------------------------


def test_worker_long_cv_is_scored_in_3_chunks(client, live):
    paragraph = ("Built React services and led code reviews for the payments team in Vietnamese and English. " * 12).strip()
    cv = "\n\n".join([paragraph] * (300_000 // (len(paragraph) + 2) + 1))[:300_000]
    rid, run_id, ids = run_with(client, 1, cv=cv)
    run_worker()
    assert live.count() == 3, "one call per chunk"
    with admin() as a:
        result = run_results(a, run_id)[ids[0]]
        reservations = a.execute("select count(*) from scoring_reservations where status = 'settled'").fetchone()[0]
    assert result["chunks"] == 3 and result["status"] == "scored" and reservations == 3, "each chunk reserved separately"
    page = run_page(client, rid, run_id)
    assert page.status_code == 200 and 'data-chunks="3"' in page.text


# AC-15-10 -------------------------------------------------------------------------------------------------------------


def test_worker_malformed_is_retried_3_times_then_failed(client, live):
    live.mode("malformed")
    rid, run_id, ids = run_with(client, 1)
    run_worker(skip_backoff=True)
    assert live.count() == 3
    with admin() as a:
        result = run_results(a, run_id)[ids[0]]
        failed = events_named(a, "screening_failed", run_id=run_id)
        spent, reserved = ledger(a)
    assert (result["status"], result["reason_code"]) == ("failed", "malformed_output")
    assert len(failed) == 1 and failed[0]["code"] == "malformed_output" and failed[0]["attempts"] == 3
    assert spent > 0 and reserved == 0, "a billed malformed answer is settled (counted), not released"
    page = run_page(client, rid, run_id).text  # plain failure copy, Retry offered (SPEC-17 FR-17-10)
    assert "The AI gave an unreadable answer. Use Retry failed CVs." in page
    assert 'data-reason-code="malformed_output"' in page


def test_worker_bad_span_is_dropped_and_counted(client, live):
    live.mode("bad_span")
    rid, run_id, ids = run_with(client, 1)
    run_worker()
    with admin() as a:
        result = run_results(a, run_id)[ids[0]]
        stored = a.execute("select per_criterion::text from screening_results where run_id = %s", (run_id,)).fetchone()[0]
    assert result["citations_dropped"] == 1 and result["status"] == "scored"
    assert BAD_SPAN_QUOTE not in stored
    assert BAD_SPAN_QUOTE not in run_page(client, rid, run_id).text


# AC-15-13 -------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode, code, requests", [("429", "http_429", 3), ("500", "http_500", 3)])
def test_worker_failures_release_the_reservation(client, live, mode, code, requests):
    """Nothing billed: the provider answered an error status (SPEC-15 change log at C-15-005: a timeout counts, below)."""
    live.mode(mode)
    with admin() as a:
        start = ledger(a)
    rid, run_id, ids = run_with(client, 1)
    run_worker(skip_backoff=True)
    assert live.count() == requests
    with admin() as a:
        result = run_results(a, run_id)[ids[0]]
        assert ledger(a) == start, "nothing spent and nothing left reserved"
        assert a.execute("select count(*) from scoring_reservations where status = 'open'").fetchone()[0] == 0
    assert (result["status"], result["reason_code"]) == ("failed", code)
    from conftest import failed_text
    page = html.unescape(run_page(client, rid, run_id).text)
    assert failed_text(code) in page and f'data-reason-code="{code}"' in page  # SPEC-17 FR-17-10


# AC-15-38: an unknown outcome counts its full reservation ------------------------------------------------------------


def test_worker_timeouts_count_a_full_reservation_each(client, live):
    live.mode("slow")
    with admin() as a:
        spent_before, _ = ledger(a)
        seen = a.execute("select count(*) from scoring_reservations").fetchone()[0]
    rid, run_id, ids = run_with(client, 1)
    run_worker(skip_backoff=True)
    assert live.count() == 3
    with admin() as a:
        rows = a.execute("select worst_usd, actual_usd, status from scoring_reservations order by created_at offset %s",
                         (seen,)).fetchall()
        spent, reserved = ledger(a)
        result = run_results(a, run_id)[ids[0]]
    assert len(rows) == 3, "each retry takes a new reservation"
    assert all(status == "settled" and actual == worst for worst, actual, status in rows), "fail closed: actual = worst"
    assert spent - spent_before == sum(r[0] for r in rows) and reserved == 0
    assert (result["status"], result["reason_code"]) == ("failed", "timeout")


def test_worker_timeouts_the_cap_still_blocks(client, live):
    spend = need("app.core.spend", "C-15-004")
    scorer = fake_scorer()
    sample = screening_cv({"name": "Screen Person 00000", "email": "x@example.vn", "phone": "0966000000"}, DEFAULT_CV_LINES)
    worst = spend.worst(len(scorer.build(sample, CRITERIA)), scorer.price_prompt, scorer.price_completion)
    live.mode("slow")
    with admin() as a:
        set_spent(a, str(D("5.00") - worst * D("2.5")))  # room for two attempts, not three
    rid, run_id, ids = run_with(client, 1)
    run_worker(skip_backoff=True)
    assert live.count() == 2, "the third attempt finds no room and sends nothing"
    with admin() as a:
        result = run_results(a, run_id)[ids[0]]
        spent, reserved = ledger(a)
    assert result["status"] == "cap_reached" and reserved == 0 and spent <= D("5.00")


# AC-15-39: 401 and 402 halt the run -------------------------------------------------------------------------------------

HALT_MESSAGE = {"provider_auth": "Screening stopped: the AI service rejected the API key.",
                "provider_credit": "Screening stopped: the AI service account is out of credit."}


@pytest.mark.parametrize("mode, code", [("401", "provider_auth"), ("402", "provider_credit")])
def test_worker_auth_or_credit_halts_the_whole_run(client, live, mode, code):
    live.mode(mode)
    with admin() as a:
        start = ledger(a)
    rid, run_id, ids = run_with(client, 3)
    run_worker(skip_backoff=True)
    assert live.count() == 1, "nothing more is sent for the run"
    with admin() as a:
        results = run_results(a, run_id)
        halted = a.execute("select halted_reason from screening_runs where id = %s", (run_id,)).fetchone()[0]
        events = events_named(a, "scoring_run_halted", run_id=run_id)
        assert ledger(a) == start, "a refused call is released"
    assert {(r["status"], r["reason_code"]) for r in results.values()} == {("not_screened", code)}
    assert halted == code and len(events) == 1 and events[0]["reason"] == code
    page = run_page(client, rid, run_id).text
    assert page.count("data-halted=") == 1 and f'data-halted="{code}"' in page
    assert HALT_MESSAGE[code] in page and "Nothing more is sent for this run." in page


# AC-15-12 (end to end), AC-15-16, AC-15-17 ----------------------------------------------------------------------------


def test_worker_room_for_one_call_sends_exactly_one(client, live):
    """The ledger holds room for one call (mode no_usage counts the full reservation): one request, one cap_reached."""
    spend = need("app.core.spend", "C-15-004")
    scorer = fake_scorer()
    sample = screening_cv({"name": "Screen Person 00000", "email": "x@example.vn", "phone": "0966000000"}, DEFAULT_CV_LINES)
    worst = spend.worst(len(scorer.build(sample, CRITERIA)), scorer.price_prompt, scorer.price_completion)
    live.mode("no_usage")
    with admin() as a:
        set_spent(a, str(D("5.00") - worst * D("1.5")))
    rid, run_id, ids = run_with(client, 2)
    run_worker()
    assert live.count() == 1
    with admin() as a:
        statuses = sorted(r["status"] for r in run_results(a, run_id).values())
        capped = events_named(a, "scoring_cap_reached", run_id=run_id)
        spent, reserved = ledger(a)
        outbox = {r[0] for r in a.execute("select status from outbox where kind = 'screening.score' and payload->>'run_id' = %s", (run_id,))}
    assert statuses == ["cap_reached", "scored"]
    assert len(capped) == 1 and D(str(capped[0]["cap_usd"])) == D("5.00")
    assert spent + reserved <= D("5.00") and reserved == 0
    assert outbox == {"done"}, "cap_reached is final, not a retry"
    assert "Spend cap reached: not screened" in run_page(client, rid, run_id).text


def test_worker_overrun_is_counted_and_then_the_cap_holds(client, live):
    live.mode("overrun")
    rid, run_id, ids = run_with(client, 1)
    run_worker()
    with admin() as a:
        overrun = events_named(a, "llm_cost_overrun", run_id=run_id)
        spent, _ = ledger(a)
    assert len(overrun) == 1 and D(str(overrun[0]["actual_usd"])) == D("1.00")
    assert D(str(overrun[0]["reserved_usd"])) < D("1.00") and spent == D("1.00")
    live.mode("ok")
    with admin() as a:
        set_spent(a, "5.00")
        add_candidates(a, "silico", 1, lines=["Kubernetes operator for a fintech"])
    second = start_run(client, rid)
    run_worker()
    assert live.count() == 1, "at the cap, no request is sent"
    with admin() as a:
        assert {r["status"] for r in run_results(a, second).values() if not r["cache_hit"]} == {"cap_reached"}


def test_worker_no_usage_counts_exactly_the_reservation(client, live):
    live.mode("no_usage")
    run_with(client, 1)
    run_worker()
    with admin() as a:
        worst = a.execute("select worst_usd from scoring_reservations where status = 'settled'").fetchone()[0]
        assert ledger(a) == (worst, D("0"))


# AC-15-19, AC-15-20, AC-15-21 -----------------------------------------------------------------------------------------


def test_worker_no_personal_data_in_any_request_body(client, live):
    rid = new_requisition(client)
    with admin() as a:
        add_candidates(a, "silico", 3)
        load_injection_cvs(a)
        _, marker = withheld_candidate(a)
    start_run(client, rid)
    run_worker(skip_backoff=True)
    bodies = live.raw()
    assert len(bodies) >= 9, "3 ordinary + 6 injection CVs were sent"
    with admin() as a:
        pii = pii_scan.current_pii(a)
    hits = sorted({value for body in bodies for value in pii if value in body})
    assert hits == [], f"{len(hits)} personal values reached the model endpoint"
    assert not any(marker in body for body in bodies), "a Withheld CV was sent"


def test_worker_l9_is_never_sent(client, live):
    rid = new_requisition(client, "cb_recruiter")  # the recruiter sets the criteria; the HR exec screens
    marker = "Confidential marker line: board advisory work"
    with admin() as a:
        add_candidates(a, "carbon_bank", 2)
        l9 = add_candidates(a, "carbon_bank", 1, tier="exec_band_L9", lines=[marker, "React production systems"])[0]
    login(client, "cb_recruiter")
    recruiter = screen(client, rid, preview=True)
    login(client, "cb_hr_exec")
    hr = screen(client, rid, preview=True)
    assert 'data-candidates="2"' in recruiter.text and 'data-candidates="3"' in hr.text, "the recruiter never sees L9"
    run_id = start_run(client, rid)
    run_worker()
    assert live.count() == 2 and not any(marker in b for b in live.raw())
    with admin() as a:
        result = run_results(a, run_id)[l9]
        not_screened = events_named(a, "screening_not_screened", run_id=run_id, candidate_id=l9)
    assert (result["status"], result["reason_code"], result["band"]) == ("not_screened", "confidential", None)
    assert len(not_screened) == 1 and not_screened[0]["reason"] == "confidential"
    with admin() as a:
        masked = a.execute("select count(*) from events where event_name in ('cv_masked', 'cv_mask_withheld') "
                           "and properties->>'candidate_id' = %s", (l9,)).fetchone()[0]
    assert masked == 0, "an L9 CV is not even masked"
    assert "Not screened: confidential candidate" in run_page(client, rid, run_id).text


def test_worker_withheld_cv_is_not_sent(client, live):
    rid = new_requisition(client)
    with admin() as a:
        cid, marker = withheld_candidate(a)
    run_id = start_run(client, rid)
    run_worker()
    assert live.count() == 0
    with admin() as a:
        result = run_results(a, run_id)[cid]
    assert (result["status"], result["reason_code"]) == ("not_screened", "leftover_digits")
    assert "Not screened: personal data left in the CV after masking (leftover_digits)" in run_page(client, rid, run_id).text


# AC-15-23 -------------------------------------------------------------------------------------------------------------


def test_worker_claim_a_row_another_worker_holds_is_not_called(client, live):
    rid, run_id, ids = run_with(client, 1)
    with admin() as a:
        a.execute("update screening_results set status = 'running', claimed_at = now() where run_id = %s", (run_id,))
    run_worker()
    assert live.count() == 0, "a row another worker is calling for is left alone"
    with admin() as a:
        assert run_results(a, run_id)[ids[0]]["status"] == "running"
        # that worker died 11 minutes ago: its outbox row comes round again and the row can be claimed
        a.execute("update screening_results set claimed_at = now() - interval '11 minutes' where run_id = %s", (run_id,))
        a.execute("update outbox set status = 'pending', attempts = 0, next_try_at = now() "
                  "where kind = 'screening.score' and payload->>'run_id' = %s", (run_id,))
    run_worker()
    assert live.count() == 1
    with admin() as a:
        assert run_results(a, run_id)[ids[0]]["status"] == "scored"


def test_worker_two_workers_one_row_one_request(client, live):
    rid, run_id, ids = run_with(client, 1)
    threads = [threading.Thread(target=run_worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert live.count() == 1


# Lock order (Hoang, C-15-005 STOP): result row → reservation → ledger in every transaction --------------------------


def test_worker_lock_order_final_transaction_and_error_paths(client, live):
    """The final transaction (store → cache → settle), the error path with a release (429) and the one with a full
    settle (timeout) all run under the runtime check: a LockOrderViolation would end as the outbox row's last_error."""
    paths = {}
    for mode in ("ok", "429", "slow"):
        live.mode(mode)
        rid, run_id, ids = run_with(client, 1)
        run_worker(skip_backoff=True)
        with admin() as a:
            result = run_results(a, run_id)[ids[0]]
            errors = {r[0] for r in a.execute(
                "select last_error from outbox where kind = 'screening.score' and payload->>'run_id' = %s", (run_id,))}
        paths[mode] = (result["status"], result["reason_code"], "LockOrderViolation" in errors)
    assert paths == {"ok": ("scored", None, False), "429": ("failed", "http_429", False), "slow": ("failed", "timeout", False)}


def test_worker_lock_order_settle_then_store_is_refused(client, live):
    """Planted: the ledger (rank 10) and then the result row (rank 8) in one transaction raises before the row lock."""
    from app.core import screening, spend
    from app.core.locks import LockOrderViolation
    from app.worker import set_system_context

    rid, run_id, ids = run_with(client, 1)
    with psycopg.connect(conftest_worker_dsn()) as conn:
        with pytest.raises(LockOrderViolation, match="screening result row asked for after a scoring ledger row"):
            with conn.transaction():
                set_system_context(conn, "silico")
                spend.reserve(conn, D("0.001"))
                screening.store_result(conn, run_id, ids[0], "scored", band_="A", score=90)
    with admin() as a:
        assert run_results(a, run_id)[ids[0]]["status"] == "pending" and ledger(a)[1] == 0, "rolled back"


def conftest_worker_dsn():
    from conftest import worker_dsn
    return worker_dsn()


# AC-15-24 -------------------------------------------------------------------------------------------------------------


def test_worker_events_carry_no_band_score_criterion_or_quote(client, live):
    rid, run_id, ids = run_with(client, 3)
    run_worker()
    with admin() as a:
        events = [(n, p) for n, p in a.execute(
            "select event_name, properties from events where event_name = any(%s)", (list(NEW_EVENTS),))]
        quotes = [q for r in run_results(a, run_id).values() for c in r["per_criterion"] for q in c["quotes"]]
    assert events, "the run wrote events"
    for name, props in events:
        assert not {"band", "score", "criterion", "criteria", "quote", "quotes"} & set(props), (name, sorted(props))
        text = json.dumps(props, ensure_ascii=False)
        assert not any(c in text for c in CRITERIA) and not any(q in text for q in quotes), name
    evaluated = [p for n, p in events if n == "screening_evaluated"]
    assert len(evaluated) == 3 and all("token_cost_usd" in p and "cache_hit" in p for p in evaluated)
