"""FIX-07: robustness findings of the Dec 12 audit (docs/fix/FIX-07.md), each test written to fail first.

Name keyword for `pytest -k`: fix07.
"""

import json
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from decimal import Decimal

import psycopg
import pytest

from conftest import (add_candidates, admin_dsn, fake_scorer, job_row, ledger, login, review_rows, run_worker, upload_ok,
                      worker_dsn)
from test_review_row_fix import post_fix, row_id_of
from test_screening_worker import run_with
from test_spend_ledger import as_worker, books, plant  # noqa: F401  (books is a fixture)
from test_standin_scorer import worker_output

KIND = "availability.released"


@contextmanager
def worker_tx(tenant: str = "silico"):
    """A worker transaction with the tenant set, as the worker's own loop runs one."""
    with psycopg.connect(worker_dsn()) as conn, conn.transaction():
        conn.execute("select set_config('app.tenant_id', %s, true), set_config('app.role', 'system', true)", (tenant,))
        yield conn


def outbox_row(oid: str) -> dict:
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        cur = a.execute("select status, attempts, extract(epoch from next_try_at - now()) as due_in from outbox "
                        "where id = %s", (oid,))
        return dict(zip([c.name for c in cur.description], cur.fetchone()))


def new_row(tenant: str = "silico", key: str | None = None) -> str:
    from app.core import outbox

    with worker_tx(tenant) as c:
        return outbox.enqueue(c, KIND, key or f"fix07:{uuid.uuid4()}", {"source": "x", "external_ref": "y"})


# 4. The backoff counts from the failure, not from the claim -------------------------------------------------------


def test_fix07_backoff_starts_when_a_slow_try_fails(fresh_db):
    from app.core import outbox

    oid = new_row()
    with worker_tx() as c:
        assert outbox.claim(c, [KIND]).id == oid
    with worker_tx() as c:
        assert outbox.begin_attempt(c, oid) == 1
    time.sleep(1.2)  # the handler takes longer than the 1 s lease set at claim time
    with worker_tx() as c:
        assert outbox.record_failure(c, oid, "Retry") == "pending"
    row = outbox_row(oid)
    assert row["due_in"] > 0.8, f"the next try is due in {row['due_in']:.2f} s: the 1 s wait was used up by the slow try"


# 8. hold() and finish() never move a row that is no longer pending or held ----------------------------------------


@pytest.mark.parametrize("final", ["done", "dead"])
def test_fix07_hold_and_finish_leave_a_final_row_alone(fresh_db, admin_conn, final):
    from app.core import outbox

    oid = new_row()
    admin_conn.execute("update outbox set status = %s where id = %s", (final, oid))
    with worker_tx() as c:
        outbox.hold(c, oid, 120)
    assert outbox_row(oid)["status"] == final, "hold() brought a final row back"
    with worker_tx() as c:
        outbox.finish(c, oid)
    assert outbox_row(oid)["status"] == final, "finish() changed a final row"


# 12. The same idempotency key in two tenants: two rows --------------------------------------------------------------


def test_fix07_same_event_key_in_two_tenants_is_two_rows(fresh_db):
    from app.core import outbox

    key = f"erp-event:{uuid.uuid4()}"
    with worker_tx("silico") as c:
        assert outbox.receive_once(c, KIND, key, {"n": 1})[0] == "accepted"
    with worker_tx("carbon_bank") as c:
        assert outbox.receive_once(c, KIND, key, {"n": 1})[0] == "accepted", "another tenant's key swallowed the event"


# 5. Fixing an ITviec row that has no name or contact keys at all ---------------------------------------------------


def test_fix07_fixing_an_itviec_row_with_missing_keys(fresh_db, client, admin_conn):
    login(client, "cb_recruiter")
    body = json.dumps({"candidates": [{"itviec_id": "ITV-0701", "cv_text": "Backend developer, Go and PostgreSQL."}]}).encode()
    job_id = upload_ok(client, "itviec", body, "fix07.json", content_type="application/json")
    run_worker()
    assert review_rows(admin_conn, job_id) == [("needs_review", "missing_name_and_contact")]
    row_id = row_id_of(admin_conn, job_id)
    r = post_fix(client, job_id, row_id, {"ho_ten": "Fix Bảy Người", "email": "test.fix07.one@example.vn",
                                          "so_dien_thoai": "0912000701", "ky_nang": "Go"})
    assert r.status_code < 500, f"the fix answered {r.status_code}"
    run_worker()
    assert review_rows(admin_conn, job_id)[0][0] == "imported_after_edit", "the fixed row is imported"


# 6. A short LinkedIn row gives no "None" in the name ----------------------------------------------------------------

LINKEDIN_HEADER = b"Profile URL,First Name,Last Name,Email Address,Phone Number,Headline,Skills,Summary\n"


def test_fix07_short_linkedin_rows_have_no_none_in_the_name():
    from app.adapters.inbound import boards

    rows = boards.parse_board("linkedin", LINKEDIN_HEADER + b"https://x.example/a,Anna\nhttps://x.example/b\n")
    assert rows[0]["name"] == "Anna"
    assert not rows[1]["name"], f"a row with no name reads {rows[1]['name']!r}"


# 10. A bad value fails its row, not the batch; a NUL character is an unreadable file --------------------------------


def test_fix07_an_itviec_id_that_is_an_object_does_not_fail_the_batch(fresh_db, client, admin_conn):
    login(client, "cb_recruiter")
    body = json.dumps({"candidates": [
        {"itviec_id": "ITV-0702", "ho_ten": "Fix Bảy Hai", "email": "test.fix07.two@example.vn", "so_dien_thoai": "0912000702"},
        {"itviec_id": {"a": 1}, "ho_ten": "Fix Bảy Ba", "email": "test.fix07.three@example.vn", "so_dien_thoai": "0912000703"},
    ]}).encode()
    job_id = upload_ok(client, "itviec", body, "fix07.json", content_type="application/json")
    run_worker(skip_backoff=True)
    job = job_row(admin_conn, job_id)
    assert job["status"] == "done", f"the job ended {job['status']}"
    assert job["created"] == 2


@pytest.mark.parametrize("board, body", [
    ("topdev", b"topdev_id,full_name,email,phone,skills,years_experience,cv_text\nTD-1,Fix Bay,a@example.vn,0912000704,Go,3,Go\x00dev\n"),
    ("itviec", b'{"candidates": [{"itviec_id": "ITV-0705", "ho_ten": "Fix\\u0000Bay", "email": "b@example.vn"}]}'),
])
def test_fix07_a_nul_character_is_an_unreadable_file(board, body):
    from app.adapters.inbound import boards

    with pytest.raises(Exception) as refused:
        boards.parse_board(board, body)
    assert getattr(refused.value, "code", None) == "file_unreadable", repr(refused.value)


# 7. --reset-hires refuses, with a clear message, when an accepted offer points at a hire ---------------------------


def test_fix07_reset_hires_refuses_when_an_offer_has_a_hire(fresh_db, admin_conn):
    cid = add_candidates(admin_conn, "carbon_bank", 1, skill="Fixseven")[0]
    hid = admin_conn.execute(
        "insert into hires (tenant_id, candidate_id, pod_id, start_date, status) "
        "values ('carbon_bank', %s, 'cb-ta', '2027-01-04', 'sent') returning id", (cid,)).fetchone()[0]
    admin_conn.execute(
        "insert into offers (tenant_id, pod_id, candidate_id, template_code, status, hire_id, sent_at, accepted_at) "
        "values ('carbon_bank', 'cb-ta', %s, 'cb_g6_engineer', 'accepted', %s, now(), now())", (cid, hid))
    done = subprocess.run([sys.executable, "-m", "app.seed", "--reset-hires"], capture_output=True, text=True, timeout=60)
    out = done.stdout + done.stderr
    assert done.returncode != 0
    assert "Traceback" not in out and "--reset" in out, f"exit {done.returncode}: {out[-600:]!r}"
    assert admin_conn.execute("select count(*) from hires where id = %s", (hid,)).fetchone()[0] == 1, "nothing deleted"


# 15. The sweep counts a stale reservation as spent (fail closed) ---------------------------------------------------


def test_fix07_sweep_counts_a_stale_reservation_as_spent(books):
    from app.core import spend

    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        spent0, reserved0 = ledger(a)
    plant(books, "silico", "11 minutes", "0.003")
    assert as_worker(lambda c: spend.sweep(c)) == 1
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        spent, reserved = ledger(a)
    assert reserved == reserved0, "the hold is gone"
    assert spent == spent0 + Decimal("0.003"), "a worker that died after sending may have been billed: counted in full"


# 18. No approval check that can never refuse -----------------------------------------------------------------------


def test_fix07_hires_have_no_is_approved_check():
    from app.adapters.carbon_bank.approval import MatrixApproval
    from app.adapters.silico.approval import ClientErpApproval
    from app.core import hires
    from app.ports.approval import ApprovalPort

    assert not any(hasattr(c, "is_approved") for c in (ApprovalPort, MatrixApproval, ClientErpApproval))
    assert "not_approved" not in hires.MESSAGES


# 19. Lookups by candidate_id have an index -------------------------------------------------------------------------

CANDIDATE_TABLES = ["candidate_sources", "pod_notes", "shortlist_items", "submittals", "screening_results"]


@pytest.mark.parametrize("table", CANDIDATE_TABLES)
def test_fix07_candidate_id_lookups_have_an_index(seeded_db, table):
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        found = a.execute(
            "select count(*) from pg_index i join pg_attribute att on att.attrelid = i.indrelid "
            "and att.attnum = i.indkey[0] where i.indrelid = %s::regclass and att.attname = 'candidate_id' "
            "and i.indpred is null", (table,)).fetchone()[0]
    assert found >= 1, f"{table} has no full index led by candidate_id"


# 20. The reservation covers the scorer's own max_tokens ------------------------------------------------------------


def test_fix07_reservation_covers_the_scorers_max_tokens(client, openrouter, monkeypatch):
    from app.adapters import scoring
    from app.core import spend

    scorer = fake_scorer(timeout=1.0)
    scorer.max_tokens = 4000
    monkeypatch.setattr(scoring, "select", lambda: scorer)
    run_with(client, 1)
    run_worker()
    (body,) = openrouter.raw()
    sent = len(body.encode("utf-8") if isinstance(body, str) else body)
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        (reserved,) = a.execute("select worst_usd from scoring_reservations").fetchone()
    expected = spend.usd_up(spend.worst(sent, scorer.price_prompt, scorer.price_completion, max_tokens=4000))
    assert reserved == expected, f"reserved {reserved}, the worst case with max_tokens 4000 is {expected}"


# Prod refuses placeholder secrets ---------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["change-me", "app_dev_only", "dev-only-jwt-secret-not-for-production"])
def test_fix07_prod_app_refuses_a_placeholder_secret(seeded_db, monkeypatch, value):
    from fastapi.testclient import TestClient

    from app.main import app
    monkeypatch.setenv("DEPLOY_ENV", "prod")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("DEV_JWT_SECRET", value)
    with pytest.raises(RuntimeError, match="placeholder") as refused:
        with TestClient(app):
            pass
    assert "DEV_JWT_SECRET" in str(refused.value) and value not in str(refused.value), "names the variable, never the value"


def test_fix07_prod_worker_refuses_a_placeholder_secret(fresh_db):
    code, out = worker_output({"DEPLOY_ENV": "prod", "AI_SCORING_LIVE": "0", "OPENROUTER_API_KEY": "",
                               "GUEST_JWT_SECRET": "change-me"})
    assert code == 2, f"exit {code}: {out[-300:]}"
    assert "refusing to start" in out and "GUEST_JWT_SECRET" in out and "change-me" not in out
