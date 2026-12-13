"""SPEC-17 (C-17-001): Screening disagreement (DB, RLS, API, erasure + race) and plain-English failure copy.

Covers AC-17-08, AC-17-09, AC-17-10, AC-17-11.
"""

import html
import threading
import time
import uuid

import psycopg
import pytest
from psycopg import errors

from conftest import (
    add_candidates,
    admin_dsn,
    app_dsn,
    events_named,
    l9_record,
    login,
    new_requisition,
    open_requisition,
    run_page,
    run_results,
    run_worker,
    set_persona,
    start_run,
)

DISAGREE_REASONS = ("missed_experience", "wrong_quote", "overrated", "underrated", "other")


def _disagree(client, rid: str, run_id: str, cid: str, reason: str = "missed_experience"):
    return client.post(
        f"/requisitions/{rid}/screenings/{run_id}/results/{cid}/disagree",
        data={"reason": reason},
        follow_redirects=False,
    )


# AC-17-08: DB table, FORCE RLS, grants --------------------------------------------------------------------------------


def test_screening_disagreements_table_rls_and_grants(seeded_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        row = admin.execute(
            "select relrowsecurity, relforcerowsecurity from pg_class "
            "where relnamespace = 'public'::regnamespace and relname = 'screening_disagreements'"
        ).fetchone()
        assert row == (True, True), "screening_disagreements missing or lacks FORCE RLS (migration 024)"

        app_privs = {
            p for (p,) in admin.execute(
                "select x.privilege_type from pg_class c cross join aclexplode(c.relacl) x "
                "where c.relname = 'screening_disagreements' and x.grantee = to_regrole('pragmati_app')"
            )
        }
        assert app_privs == {"SELECT", "INSERT"}

        # pragmati_app must still have NO UPDATE on screening_results.
        res_privs = {
            p for (p,) in admin.execute(
                "select x.privilege_type from pg_class c cross join aclexplode(c.relacl) x "
                "where c.relname = 'screening_results' and x.grantee = to_regrole('pragmati_app')"
            )
        }
        assert "UPDATE" not in res_privs

        eraser_privs = {
            p for (p,) in admin.execute(
                "select x.privilege_type from pg_class c cross join aclexplode(c.relacl) x "
                "where c.relname = 'screening_disagreements' and x.grantee = to_regrole('pragmati_eraser')"
            )
        }
        assert eraser_privs == {"SELECT", "DELETE"}


def test_screening_disagreed_event_allowlist(fresh_db, admin_conn):
    from app.core.events import emit

    run_id, cid = str(uuid.uuid4()), str(uuid.uuid4())
    with psycopg.connect(app_dsn()) as conn:
        set_persona(conn, "silico", "pod-a", "recruiter")
        emit(conn, "screening_disagreed", "disagree_score", {"run_id": run_id, "candidate_id": cid, "reason": "other"})
        with pytest.raises(ValueError):
            emit(conn, "screening_disagreed", "disagree_score", {"run_id": run_id, "candidate_id": cid, "reason": "free text"})
        with pytest.raises(ValueError):
            emit(conn, "screening_disagreed", "disagree_score", {"run_id": run_id, "candidate_id": cid, "reason": "other", "note": "secret"})


# AC-17-09: Disagree route, persistence, idempotency, refusals, permissions --------------------------------------------


def test_disagree_happy_path_idempotent_and_refusals(fresh_db, client, admin_conn):
    rid = new_requisition(client, "silico_pod_a")
    c_scored = add_candidates(admin_conn, "silico", 1, lines=["React production experience", "Leads code reviews"])[0]
    c_insuff = add_candidates(admin_conn, "silico", 1, lines=["Hobbies: chess"])[0]
    run_id = start_run(client, rid)
    run_worker()

    # Before disagree: form is shown on scored and insufficient_evidence rows.
    page = run_page(client, rid, run_id).text
    assert 'data-form="disagree-score"' in page

    # Scored row: POST -> 303, persists on reload, emits allowlisted event.
    r1 = _disagree(client, rid, run_id, c_scored, "missed_experience")
    assert r1.status_code == 303
    after = run_page(client, rid, run_id).text
    assert 'data-disagreed="missed_experience"' in after
    evs = events_named(admin_conn, "screening_disagreed", run_id=run_id, candidate_id=c_scored)
    assert len(evs) == 1 and evs[0] == {"run_id": run_id, "candidate_id": c_scored, "reason": "missed_experience"}

    # Repeat POST is idempotent (1 row, 1 event).
    r2 = _disagree(client, rid, run_id, c_scored, "overrated")
    assert r2.status_code == 303
    assert len(events_named(admin_conn, "screening_disagreed", run_id=run_id, candidate_id=c_scored)) == 1
    assert admin_conn.execute(
        "select count(*) from screening_disagreements where run_id = %s and candidate_id = %s", (run_id, c_scored)
    ).fetchone()[0] == 1

    # Insufficient evidence is also disagreeable.
    assert _disagree(client, rid, run_id, c_insuff, "wrong_quote").status_code == 303
    assert 'data-disagreed="wrong_quote"' in run_page(client, rid, run_id).text

    # Bad reason / free text -> 422.
    bad = _disagree(client, rid, run_id, c_scored, "free text with phone 0900000123")
    assert bad.status_code == 422 and 'data-error="bad_reason"' in bad.text

    # Non-disagreeable status (failed / pending) -> 409.
    c_fail = add_candidates(admin_conn, "silico", 1, lines=["React production experience"])[0]
    run2 = start_run(client, rid)
    admin_conn.execute(
        "update screening_results set status = 'failed', reason_code = 'timeout' where run_id = %s and candidate_id = %s",
        (run2, c_fail),
    )
    ref = _disagree(client, rid, run2, c_fail, "other")
    assert ref.status_code == 409 and 'data-refused="not_disagreeable"' in ref.text

    # Permissions: Pod B -> 404; Carbon Bank -> 404; Approver -> 404; Delivery lead -> 403.
    for persona, expected in (
        ("silico_pod_b", 404),
        ("cb_recruiter", 404),
        ("cb_branch_manager", 404),
        ("silico_delivery_lead", 403),
    ):
        login(client, persona)
        assert _disagree(client, rid, run_id, c_scored, "other").status_code == expected, persona


def test_disagree_blocks_recruiter_on_hr_l9_candidate(fresh_db, client, admin_conn):
    l9_id = str(l9_record(admin_conn)[0])
    rid = open_requisition(admin_conn, "carbon_bank", "cb-ta")
    login(client, "cb_hr_exec")
    client.post(f"/requisitions/{rid}/criteria", data={"lines": ["Treasury management experience"]})
    # Start a run that includes the L9 candidate as HR exec.
    run_id = start_run(client, rid, skill="Treasury")
    run_worker()
    assert l9_id in run_results(admin_conn, run_id)

    # Plant a scored status on the L9 row to prove RLS (not status) blocks the recruiter.
    admin_conn.execute(
        "update screening_results set status = 'scored', reason_code = null, band = 'A', score = 90 "
        "where run_id = %s and candidate_id = %s",
        (run_id, l9_id),
    )

    # Recruiter in the same pod cannot disagree on the L9 candidate -> 404.
    login(client, "cb_recruiter")
    assert _disagree(client, rid, run_id, l9_id, "underrated").status_code == 404

    # HR exec in the same pod CAN disagree on the L9 candidate -> 303.
    login(client, "cb_hr_exec")
    assert _disagree(client, rid, run_id, l9_id, "underrated").status_code == 303


# AC-17-10: Erasure deletes and counts screening_disagreements; concurrent disagree + erase serializes -----------------


def test_erasure_deletes_and_counts_disagreements(fresh_db, client, admin_conn):
    rid = open_requisition(admin_conn, "carbon_bank", "cb-ta")
    cid = add_candidates(admin_conn, "carbon_bank", 1, lines=["React production experience"])[0]
    login(client, "cb_hr_exec")
    client.post(f"/requisitions/{rid}/criteria", data={"lines": ["React production experience"]})
    run_id = start_run(client, rid)
    run_worker()
    assert _disagree(client, rid, run_id, cid, "overrated").status_code == 303

    r = client.delete(f"/v1/candidates/{cid}")
    assert r.status_code == 200
    body = r.json()
    assert body["rows"]["screening_disagreements"] == 1
    assert admin_conn.execute("select count(*) from screening_disagreements where candidate_id = %s", (cid,)).fetchone()[0] == 0


def test_disagree_and_erase_serialize_on_screening_result(fresh_db, client, admin_conn):
    """Hold candidates (rank 5) then screening_results (rank 8) FOR UPDATE as real erasure does, start a disagree
    INSERT from a second connection, confirm pg_blocking_pids shows the wait, then commit erasure -> disagree fails
    cleanly with NotFound (no deadlock, no 500)."""
    from app.core import screening

    rid = open_requisition(admin_conn, "carbon_bank", "cb-ta")
    cid = add_candidates(admin_conn, "carbon_bank", 1, lines=["React production experience"])[0]
    login(client, "cb_hr_exec")
    client.post(f"/requisitions/{rid}/criteria", data={"lines": ["React production experience"]})
    run_id = start_run(client, rid)
    run_worker()

    started = threading.Event()
    outcome: dict = {}

    with psycopg.connect(admin_dsn()) as holder:
        holder_pid = holder.execute("select pg_backend_pid()").fetchone()[0]
        holder.execute("select 1 from candidates where id = %s for update", (cid,))
        holder.execute("select 1 from screening_results where run_id = %s and candidate_id = %s for update", (run_id, cid))

        def run_disagree():
            try:
                with psycopg.connect(app_dsn()) as conn:
                    set_persona(conn, "carbon_bank", "cb-ta", "hr_exec")
                    started.set()
                    outcome["result"] = screening.disagree(conn, rid, run_id, cid, reason="other", actor_role="hr_exec")
            except Exception as exc:  # noqa: BLE001
                outcome["exc"] = exc

        t = threading.Thread(target=run_disagree)
        t.start()
        started.wait(5)

        blocked = False
        for _ in range(40):
            if admin_conn.execute(
                "select 1 from pg_stat_activity where %s = any(pg_blocking_pids(pid))", (holder_pid,)
            ).fetchone():
                blocked = True
                break
            time.sleep(0.05)
        assert blocked, "expected disagree INSERT to wait behind screening_results FOR UPDATE lock"

        holder.execute("delete from screening_results where run_id = %s and candidate_id = %s", (run_id, cid))
        holder.execute("update candidates set erased_at = now() where id = %s", (cid,))
        holder.commit()
        t.join(5)

    assert not t.is_alive()
    assert isinstance(outcome.get("exc"), screening.NotFound), outcome


def test_disagree_does_not_deadlock_while_erasure_holds_candidate_lock(fresh_db, client, admin_conn):
    """Exact AB-BA check (migration 025): erasure holds candidates (rank 5) FOR UPDATE before taking screening_results
    (rank 8). Because screening_disagreements has no FK on candidates, disagree() locks only screening_results (rank 8)
    and commits without waiting on candidates, so erasure can proceed with zero deadlock."""
    from app.core import screening

    rid = open_requisition(admin_conn, "carbon_bank", "cb-ta")
    cid = add_candidates(admin_conn, "carbon_bank", 1, lines=["React production experience"])[0]
    login(client, "cb_hr_exec")
    client.post(f"/requisitions/{rid}/criteria", data={"lines": ["React production experience"]})
    run_id = start_run(client, rid)
    run_worker()

    outcome: dict = {}

    with psycopg.connect(admin_dsn()) as holder:
        holder.execute("select 1 from candidates where id = %s for update", (cid,))

        def run_disagree():
            try:
                with psycopg.connect(app_dsn()) as conn:
                    set_persona(conn, "carbon_bank", "cb-ta", "hr_exec")
                    outcome["result"] = screening.disagree(conn, rid, run_id, cid, reason="other", actor_role="hr_exec")
            except Exception as exc:  # noqa: BLE001
                outcome["exc"] = exc

        t = threading.Thread(target=run_disagree)
        t.start()
        t.join(5)
        assert not t.is_alive(), "disagree() blocked on candidates lock — AB-BA deadlock risk still present"
        assert outcome == {"result": True}, outcome

        # Erasure now takes rank 8 and deletes both rows cleanly.
        holder.execute("select 1 from screening_results where run_id = %s and candidate_id = %s for update", (run_id, cid))
        holder.execute("delete from screening_disagreements where candidate_id = %s", (cid,))
        holder.execute("delete from screening_results where run_id = %s and candidate_id = %s", (run_id, cid))
        holder.commit()


# AC-17-11: Plain-English failure wording + data-reason-code -----------------------------------------------------------


def test_plain_english_failure_and_halt_wording():
    from app.web.screening import HALT_TEXT, status_text

    base = {"status": "failed", "band": None, "score": None}
    assert status_text({**base, "reason_code": "timeout"}) == "The AI didn't answer in time. Use Retry failed CVs."
    for code in ("timeout", "malformed_output", "http_429", "http_500", "http_503", "connect_error",
                 "connection_lost", "provider_refused", "worker_error"):
        text = status_text({**base, "reason_code": code})
        assert code not in text, f"raw code {code} leaked into {text!r}"
        assert "Retry failed CVs" in text

    for code in ("provider_auth", "provider_credit"):
        assert code not in HALT_TEXT[code], f"raw code {code} leaked into HALT_TEXT"


def test_run_page_exposes_data_reason_code_and_plain_failure_text(fresh_db, client, admin_conn):
    rid = new_requisition(client, "silico_pod_a")
    cid = add_candidates(admin_conn, "silico", 1, lines=["React production experience"])[0]
    run_id = start_run(client, rid)
    admin_conn.execute(
        "update screening_results set status = 'failed', reason_code = 'timeout' where run_id = %s and candidate_id = %s",
        (run_id, cid),
    )
    admin_conn.execute("update screening_runs set finished_at = now() where id = %s", (run_id,))
    page = html.unescape(run_page(client, rid, run_id).text)
    assert 'data-reason-code="timeout"' in page
    assert "The AI didn't answer in time. Use Retry failed CVs." in page
    assert "Screening failed: timeout" not in page
