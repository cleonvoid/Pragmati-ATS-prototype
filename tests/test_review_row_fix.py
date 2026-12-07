"""C-05-001: acceptance tests for row 05, edit and import a needs-review row (SPEC-05, AC-05-01 … AC-05-15).

The contract these tests pin (SPEC-05 API contract and PLAN-05 "Decided while planning"):
- POST /imports/{job_id}/rows/{row_id}/fix, url-encoded, the board's EDITABLE_FIELDS (TopDev: full_name, email, phone,
  skills). 200 = a fragment polling GET /imports/{job_id}/rows/{row_id}/status every 1 s; 404 = not available (another
  pod, another tenant, hidden, unknown); 409 = the row as it now is; 422 = the form again, filled in.
- The request never imports. It moves the row to fix_queued (one conditional update), writes import_row_status and
  enqueues `import.fix_row` {job_id, row_id}. The worker runs pool.import_row(..., fix_of=row_id) as `system`.
- app.core.imports.queue_fix(conn, job_id, row_id, typed) -> an object with `.outcome` in queued / not_found / conflict.
- import_row_status: pod-private; fix_queued / imported_after_edit / still_needs_review / held_for_hr.
- import_row_fixed {job_id, row_id, outcome}; outcome in created, merged, still_needs_review, matches_two_candidates,
  held_for_hr, fix_failed.

Pod A / Pod B tests use Silico (Carbon Bank has one pod). Typed values are fresh fakes, so a leak can't hide behind a
seeded value, and the PII scan (conftest.fresh_db) runs after every test here.
"""

import html as html_lib
import itertools
import json
import logging
import re

import psycopg
import pytest
from psycopg.types.json import Jsonb

from conftest import (
    PERSONAS,
    app_dsn,
    job_row,
    l9_record,
    l9_probe_csv,
    login,
    make_people,
    review_rows,
    run_worker,
    set_persona,
    topdev_csv,
    upload_ok,
)
from test_placement_lock import Holding, assert_waits_on, finish, web_in_thread

_next = itertools.count(1)
FIX_KIND = "import.fix_row"
ACCESS_LOGGER = "app.access"


# Helpers -------------------------------------------------------------------------------------------------------------


def scalar(conn, query, *args):
    return conn.execute(query, args).fetchone()[0]


def text_of(response) -> str:
    return html_lib.unescape(response.text)


def typed_person() -> dict:
    """Fresh, obviously fake values a recruiter types after a phone call (TopDev's field names)."""
    k = next(_next)
    return {"full_name": f"Fix Typed Person {k:04d}", "email": f"test.fixtyped{k:04d}@example.vn",
            "phone": f"0922{k:06d}", "skills": "Go;SQL"}


def blank_row() -> dict:
    """A TopDev row with no name and no contact: missing_name_and_contact."""
    return {"name": "", "email": "", "phone": ""}


def upload_review_job(client, persona: str, rows: list[dict], filename: str = "review.csv") -> str:
    """`persona` uploads a TopDev file with these rows; the worker imports it. Returns the job id."""
    login(client, persona)
    job_id = upload_ok(client, "topdev", topdev_csv(rows), filename)
    run_worker()
    return job_id


def row_id_of(conn, job_id: str, row_no: int = 1) -> str:
    return str(scalar(conn, "select id from import_rows where job_id = %s and row_no = %s", job_id, row_no))


def row_state(conn, row_id: str) -> dict:
    cur = conn.execute(
        "select status, reason, candidate_id::text, fix_outcome, raw, edited, fix_round from import_rows where id = %s",
        (row_id,),
    )
    names = [c.name for c in cur.description]
    return dict(zip(names, cur.fetchone()))


def status_of(conn, row_id: str) -> str | None:
    row = conn.execute("select status from import_row_status where row_id = %s", (row_id,)).fetchone()
    return row[0] if row else None


def fix_url(job_id: str, row_id: str) -> str:
    return f"/imports/{job_id}/rows/{row_id}/fix"


def status_url(job_id: str, row_id: str) -> str:
    return f"/imports/{job_id}/rows/{row_id}/status"


def post_fix(client, job_id: str, row_id: str, fields: dict):
    return client.post(fix_url(job_id, row_id), data=fields)


def fix_outbox(conn, row_id: str) -> list[tuple]:
    return conn.execute(
        "select idempotency_key, payload, status from outbox where kind = %s and payload->>'row_id' = %s order by created_at",
        (FIX_KIND, row_id),
    ).fetchall()


def fixed_events(conn, row_id: str) -> list[dict]:
    return [p for (p,) in conn.execute(
        "select properties from events where event_name = 'import_row_fixed' and properties->>'row_id' = %s order by id",
        (row_id,),
    )]


def queue_fix(persona: str, job_id: str, row_id: str, typed: dict) -> str:
    """The core entry point, as the web layer calls it, in its own committed transaction. Returns the outcome."""
    from app.core import imports

    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, *PERSONAS[persona])
            return imports.queue_fix(conn, job_id, row_id, typed).outcome


def counts(conn, job_id: str) -> tuple:
    job = job_row(conn, job_id)
    return tuple(job[k] for k in ("rows", "created", "merged", "needs_review", "held_for_hr"))


def snapshot(conn, candidate_id) -> tuple:
    return conn.execute(
        "select full_name, email, phone, email_norm, phone_norm, skills, cv_text, updated_at from candidates where id = %s",
        (candidate_id,),
    ).fetchone()


def standard_cb_people(conn, n: int) -> list[tuple]:
    """(id, email, phone_norm) of n standard Carbon Bank candidates that have both an email and a phone."""
    return conn.execute(
        "select id::text, email, phone_norm from candidates where tenant_id = 'carbon_bank' "
        "and confidentiality_tier = 'standard' and email is not null and phone_norm is not null order by email_norm limit %s",
        (n,),
    ).fetchall()


def local_phone(phone_norm: str) -> str:
    """+84xxxxxxxxx → 0xxxxxxxxx: how a recruiter types it."""
    return "0" + phone_norm[3:]


# AC-05-01: the Edit action -------------------------------------------------------------------------------------------


def test_fix_edit_action_is_shown_on_editable_rows_with_the_raw_fields_filled_in(fresh_db, client, admin_conn):
    seen_email = f"test.fixseen{next(_next):04d}@example.vn"
    job_id = upload_review_job(client, "cb_recruiter", [{"name": "", "email": seen_email, "phone": ""}, blank_row()])
    missing_name, missing_all = row_id_of(admin_conn, job_id, 1), row_id_of(admin_conn, job_id, 2)
    assert row_state(admin_conn, missing_name)["reason"] == "missing_name"
    assert row_state(admin_conn, missing_all)["reason"] == "missing_name_and_contact"

    page = text_of(client.get(f"/imports/{job_id}"))
    for row_id in (missing_name, missing_all):
        assert fix_url(job_id, row_id) in page, "Edit and import posts to the row's own fix route"
    assert "Edit and import" in page
    assert f'value="{seen_email}"' in page, "the form starts from the row's raw fields"
    assert 'name="full_name"' in page and 'name="phone"' in page and 'name="skills"' in page
    assert "TD-T0001" in page, "the board id is shown (read-only)"


def test_fix_edit_action_is_not_shown_on_discarded_queued_or_restricted_rows(fresh_db, client, admin_conn):
    job_id = upload_review_job(client, "cb_recruiter", [blank_row(), blank_row()])
    discarded, queued = row_id_of(admin_conn, job_id, 1), row_id_of(admin_conn, job_id, 2)
    assert client.post(f"/imports/{job_id}/rows/{discarded}/discard").status_code == 200
    assert queue_fix("cb_recruiter", job_id, queued, typed_person()) == "queued"
    page = text_of(client.get(f"/imports/{job_id}"))
    assert fix_url(job_id, discarded) not in page
    assert fix_url(job_id, queued) not in page

    l9_id, l9_email, _ = l9_record(admin_conn)
    held_job = upload_ok(client, "topdev", l9_probe_csv(l9_email), "probe.csv")
    run_worker()
    held = str(scalar(admin_conn, "select id from import_rows where job_id = %s and reason = 'restricted_match'", held_job))
    login(client, "cb_hr_exec")
    hr_page = text_of(client.get(f"/imports/{held_job}"))
    assert "restricted_match" in hr_page, "the HR exec sees the held row"
    assert fix_url(held_job, held) not in hr_page, "but never an Edit action on it"


# AC-05-02: submit queues, never imports --------------------------------------------------------------------------------


def test_fix_post_queues_the_row_polls_and_writes_no_candidate(fresh_db, client, admin_conn):
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    raw_before = row_state(admin_conn, row_id)["raw"]
    candidates_before = scalar(admin_conn, "select count(*) from candidates")
    typed = typed_person()

    r = post_fix(client, job_id, row_id, typed)
    assert r.status_code == 200, r.text
    assert 'hx-trigger="every 1s"' in r.text and status_url(job_id, row_id) in r.text

    state = row_state(admin_conn, row_id)
    assert state["status"] == "fix_queued" and state["raw"] == raw_before
    assert state["edited"]["full_name"] == typed["full_name"] and state["edited"]["phone"] == typed["phone"]
    assert status_of(admin_conn, row_id) == "fix_queued"
    outbox = fix_outbox(admin_conn, row_id)
    assert len(outbox) == 1
    assert outbox[0][1] == {"job_id": job_id, "row_id": row_id}, "ids only"
    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before, "the request imports nothing"

    poll = client.get(status_url(job_id, row_id))
    assert poll.status_code == 200 and 'hx-trigger="every 1s"' in poll.text, "still queued: keeps polling"


# AC-05-03 … 06: the outcomes, through the worker -------------------------------------------------------------------------


def test_fix_missing_name_row_creates_exactly_one_candidate(fresh_db, client, admin_conn):
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    before_counts = counts(admin_conn, job_id)
    candidates_before = scalar(admin_conn, "select count(*) from candidates")
    typed = typed_person()

    assert post_fix(client, job_id, row_id, typed).status_code == 200
    run_worker()

    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before + 1
    new_id, consent_at, consent_source = admin_conn.execute(
        "select id::text, consent_at, consent_source from candidates where email_norm = %s", (typed["email"],)
    ).fetchone()
    assert consent_at is None and consent_source == "board_export_unverified", "consent is never invented"
    state = row_state(admin_conn, row_id)
    assert (state["status"], state["candidate_id"], state["fix_outcome"]) == ("imported_after_edit", new_id, "created")
    assert status_of(admin_conn, row_id) == "imported_after_edit"
    assert counts(admin_conn, job_id) == before_counts, "the job's original counts never change"
    assert fixed_events(admin_conn, row_id) == [{"job_id": job_id, "row_id": row_id, "outcome": "created"}]

    poll = text_of(client.get(status_url(job_id, row_id)))
    assert "Imported after edit" in poll and f"/candidates/{new_id}" in poll
    assert "hx-trigger" not in poll, "finished: polling stops"
    assert "Fixed later: 1 (0 held for HR review)" in text_of(client.get(f"/imports/{job_id}"))


def test_fix_row_whose_phone_matches_an_existing_candidate_merges_without_a_duplicate(fresh_db, client, admin_conn):
    (existing_id, _, phone_norm), = standard_cb_people(admin_conn, 1)
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    candidates_before = scalar(admin_conn, "select count(*) from candidates")
    sources_before = scalar(admin_conn, "select count(*) from candidate_sources where candidate_id = %s", existing_id)

    # No name: a name is needed only when the row matches no one (FR-05-11). Phone typed as 0…, stored as +84….
    typed = {"full_name": "", "email": "", "phone": local_phone(phone_norm), "skills": ""}
    assert queue_fix("cb_recruiter", job_id, row_id, typed) == "queued"
    run_worker()

    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before, "no duplicate"
    assert scalar(admin_conn, "select count(*) from candidate_sources where candidate_id = %s", existing_id) == sources_before + 1
    state = row_state(admin_conn, row_id)
    assert (state["status"], state["candidate_id"], state["fix_outcome"]) == ("imported_after_edit", existing_id, "merged")
    assert fixed_events(admin_conn, row_id)[-1]["outcome"] == "merged"


def test_fix_that_still_has_nothing_stays_in_review_and_can_be_fixed_again(fresh_db, client, admin_conn):
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)

    still_empty = {"full_name": "", "email": "", "phone": "", "skills": "Rust;Kotlin"}
    assert post_fix(client, job_id, row_id, still_empty).status_code == 200
    run_worker()

    state = row_state(admin_conn, row_id)
    assert (state["status"], state["reason"]) == ("needs_review", "missing_name_and_contact")
    assert status_of(admin_conn, row_id) == "still_needs_review"
    assert fixed_events(admin_conn, row_id)[-1]["outcome"] == "still_needs_review"
    poll = client.get(status_url(job_id, row_id))
    assert poll.status_code == 200
    shown = text_of(poll)
    assert "missing_name_and_contact" in shown and fix_url(job_id, row_id) in shown, "re-shown in place, editable"
    assert 'value="Rust;Kotlin"' in shown, "with the edited values"
    assert "hx-trigger" not in shown

    assert post_fix(client, job_id, row_id, typed_person()).status_code == 200, "a second fix is accepted"
    keys = [key for key, _, _ in fix_outbox(admin_conn, row_id)]
    assert len(keys) == 2 and len(set(keys)) == 2, "each fix round has its own outbox key"


def test_fix_matching_two_candidates_stays_in_review_and_changes_no_one(fresh_db, client, admin_conn):
    (a_id, a_email, _), (b_id, _, b_phone_norm) = standard_cb_people(admin_conn, 2)
    before = [snapshot(admin_conn, a_id), snapshot(admin_conn, b_id)]
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)

    typed = {"full_name": "Fix Two Match", "email": a_email, "phone": local_phone(b_phone_norm), "skills": ""}
    assert queue_fix("cb_recruiter", job_id, row_id, typed) == "queued"
    run_worker()

    state = row_state(admin_conn, row_id)
    assert (state["status"], state["reason"], state["candidate_id"]) == ("needs_review", "matches_two_candidates", None)
    assert status_of(admin_conn, row_id) == "still_needs_review"
    assert fixed_events(admin_conn, row_id)[-1]["outcome"] == "matches_two_candidates"
    assert [snapshot(admin_conn, a_id), snapshot(admin_conn, b_id)] == before, "never auto-merged"


# AC-05-07, 08: a match with the hidden L9 candidate ----------------------------------------------------------------------


def test_fix_with_the_l9_phone_is_held_for_hr_and_the_recruiter_sees_only_that(fresh_db, client, admin_conn):
    l9_id, _, l9_phone = l9_record(admin_conn)
    assert l9_phone, "the seeded L9 candidate has a phone"
    l9_before = snapshot(admin_conn, l9_id)
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    candidates_before = scalar(admin_conn, "select count(*) from candidates")
    typed = {"full_name": f"Fix Probe Held {next(_next):04d}", "email": "", "phone": l9_phone, "skills": ""}

    assert post_fix(client, job_id, row_id, typed).status_code == 200
    run_worker()

    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before, "no candidate created"
    assert snapshot(admin_conn, l9_id) == l9_before, "the L9 record is unchanged"
    state = row_state(admin_conn, row_id)
    assert (state["status"], state["reason"]) == ("needs_review", "restricted_match")
    assert status_of(admin_conn, row_id) == "held_for_hr"
    assert fixed_events(admin_conn, row_id)[-1]["outcome"] == "held_for_hr"

    poll = client.get(status_url(job_id, row_id))
    assert poll.status_code == 200
    shown = text_of(poll)
    assert "Held for HR review" in shown
    assert "hx-trigger" not in shown, "polling stops"
    for hint in ("restricted", "exec_band", typed["full_name"], l9_phone, str(l9_id)):
        assert hint not in shown, hint

    page = text_of(client.get(f"/imports/{job_id}"))
    assert row_id not in page and typed["full_name"] not in page, "the held row leaves the recruiter's list"
    assert "Fixed later: 0 (1 held for HR review)" in page


def test_fix_core_the_worker_turns_a_fix_with_the_l9_phone_into_restricted_match_held_for_hr(fresh_db, client, admin_conn):
    """AC-05-07, core and worker only (no web step): queue_fix, then the real worker (role `system`, the fixer's role
    for the restricted check). The row becomes restricted_match, its poll status held_for_hr, and no one is created or
    changed. The recruiter's own session can no longer see the row (RLS)."""
    l9_id, _, l9_phone = l9_record(admin_conn)
    l9_before = snapshot(admin_conn, l9_id)
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    candidates_before = scalar(admin_conn, "select count(*) from candidates")
    sources_before = scalar(admin_conn, "select count(*) from candidate_sources")
    typed = {"full_name": f"Fix Probe Held {next(_next):04d}", "email": "", "phone": l9_phone, "skills": ""}

    assert queue_fix("cb_recruiter", job_id, row_id, typed) == "queued"
    assert (row_state(admin_conn, row_id)["status"], status_of(admin_conn, row_id)) == ("fix_queued", "fix_queued")
    run_worker()

    state = row_state(admin_conn, row_id)
    assert (state["status"], state["reason"], state["candidate_id"], state["fix_outcome"]) == (
        "needs_review", "restricted_match", None, None)
    assert status_of(admin_conn, row_id) == "held_for_hr"
    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before, "no new candidate"
    assert scalar(admin_conn, "select count(*) from candidate_sources") == sources_before, "no new source"
    assert snapshot(admin_conn, l9_id) == l9_before, "the L9 record is unchanged"
    assert fixed_events(admin_conn, row_id) == [{"job_id": job_id, "row_id": row_id, "outcome": "held_for_hr"}]
    assert fix_outbox(admin_conn, row_id)[0][2] == "done"

    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, *PERSONAS["cb_recruiter"])
            assert conn.execute("select count(*) from import_rows where id = %s", (row_id,)).fetchone()[0] == 0, (
                "the held row is hidden from the recruiter")
            assert conn.execute("select status from import_row_status where row_id = %s", (row_id,)).fetchone() == (
                "held_for_hr",), "but its pod still reads the status"


def test_fix_by_hr_into_a_hidden_candidate_looks_held_to_the_recruiter(fresh_db, client, admin_conn):
    """Audit, Dec 7 (B-30): the recruiter uploads; the HR exec (same pod) fixes a row with the exec_band_L9 person's email,
    and the worker merges it (HR may see that candidate). The recruiter's job page shows that row exactly as a row held for
    HR review (byte-identical markup, still in the list): no link, no "merged", no typed value; its poll and the "Fixed
    later" line say the same."""
    l9_id, l9_email, l9_phone = l9_record(admin_conn)
    assert l9_email and l9_phone, "the seeded L9 candidate has an email and a phone"
    job_id = upload_review_job(client, "cb_recruiter", [blank_row(), blank_row()])
    hidden_row, held_row = row_id_of(admin_conn, job_id, 1), row_id_of(admin_conn, job_id, 2)
    typed = {"full_name": f"Fix Probe Hidden {next(_next):04d}", "email": l9_email, "phone": "", "skills": ""}

    login(client, "cb_hr_exec")
    assert post_fix(client, job_id, hidden_row, typed).status_code == 200
    run_worker()
    state = row_state(admin_conn, hidden_row)
    assert (state["status"], state["candidate_id"]) == ("imported_after_edit", str(l9_id)), "HR's fix merged into L9"

    login(client, "cb_recruiter")  # a real held row, to compare with: the recruiter's own fix with the L9 phone
    held_typed = {"full_name": f"Fix Probe Held {next(_next):04d}", "email": "", "phone": l9_phone, "skills": ""}
    assert post_fix(client, job_id, held_row, held_typed).status_code == 200
    run_worker()
    held_html = client.get(status_url(job_id, held_row)).text
    held = held_html.strip()  # the row's markup, without the fragment's surrounding newlines
    assert "Held for HR review" in held

    page = client.get(f"/imports/{job_id}").text
    assert page.count(held) == 1, "the hidden row is listed, byte for byte as a held row"
    for hint in (typed["full_name"], l9_email, str(l9_id), "merged into an existing candidate", "Imported after edit", hidden_row):
        assert hint not in page, hint
    assert "Fixed later: 0 (2 held for HR review)" in text_of(client.get(f"/imports/{job_id}"))
    assert client.get(status_url(job_id, hidden_row)).text == held_html, "its poll says the same"

    login(client, "cb_hr_exec")  # control: HR still sees the merge
    assert f"/candidates/{l9_id}" in client.get(f"/imports/{job_id}").text


def test_fix_by_hr_into_a_hidden_candidate_reads_as_held_in_the_recruiters_console(fresh_db, client, admin_conn):
    """Audit, Dec 7 (B-30): the stored event keeps the true outcome ("merged", plus restricted=true), so /impact and HR see
    the truth; the recruiter's event console shows it exactly as a truly held row's event: outcome "held_for_hr", no
    restricted. No event value says "merged" and "restricted" appears nowhere in the recruiter's console."""
    from app.core import impact
    from app.db.session import tenant_tx
    from app.web.auth import Persona
    from test_event_console import console

    l9_id, l9_email, l9_phone = l9_record(admin_conn)
    job_id = upload_review_job(client, "cb_recruiter", [blank_row(), blank_row()])
    hidden_row, held_row = row_id_of(admin_conn, job_id, 1), row_id_of(admin_conn, job_id, 2)
    recruiter = Persona("cb_recruiter", *PERSONAS["cb_recruiter"])
    with tenant_tx(recruiter) as conn:
        figures_before = impact.import_figures(conn)

    login(client, "cb_hr_exec")
    assert post_fix(client, job_id, hidden_row, {"full_name": f"Fix Probe Hidden {next(_next):04d}", "email": l9_email,
                                                 "phone": "", "skills": ""}).status_code == 200
    run_worker()
    login(client, "cb_recruiter")
    assert post_fix(client, job_id, held_row, {"full_name": f"Fix Probe Held {next(_next):04d}", "email": "",
                                               "phone": l9_phone, "skills": ""}).status_code == 200
    run_worker()

    assert fixed_events(admin_conn, hidden_row) == [
        {"job_id": job_id, "row_id": hidden_row, "outcome": "merged", "restricted": True}], "the truth is stored"
    page, shown = console(client)
    fixed = [e for e in shown if e["properties"].get("job_id") == job_id and "outcome" in e["properties"]]
    assert len(fixed) == 2, "the two import_row_fixed events"
    assert fixed[0] == fixed[1], "the hidden merge reads exactly as the truly held row"
    assert fixed[0]["properties"] == {"job_id": job_id, "row_id": "hidden", "outcome": "held_for_hr"}
    assert hidden_row not in page and held_row not in page
    assert "restricted" not in page
    assert not re.search(r':\s*"merged"', page), "no event value says merged (import_completed's count key may)"
    with tenant_tx(recruiter) as conn:
        assert impact.import_figures(conn) == figures_before, "/impact's figures don't move"

    login(client, "cb_hr_exec")  # HR sees it as stored
    assert of_hr(console(client)[1], hidden_row) == {"job_id": job_id, "row_id": hidden_row, "outcome": "merged",
                                                    "restricted": True}


def of_hr(shown: list[dict], row_id: str) -> dict:
    return next(e["properties"] for e in shown if e["properties"].get("row_id") == row_id)


# B-35: an HR exec's row matching the hidden L9 candidate and someone else ---------------------------------------------


def _job_page_shape(client, job_id: str) -> str:
    """The recruiter's job page without what differs between any two jobs: the job id and the upload time."""
    page = client.get(f"/imports/{job_id}").text.replace(job_id, "JOB")
    return re.sub(r'· <span class="muted">[^<]*</span>', "· TIME", page, count=1)


def test_b35_hr_upload_matching_l9_and_another_reads_held_to_the_recruiter(fresh_db, client, admin_conn):
    """Audit Case B (B-35): the HR exec uploads a row with an ordinary candidate's email and the L9 person's phone. The
    recruiter (same pod) sees that job exactly as a job whose row was held for HR: same page, same counts, same console
    figures; no reason code, no typed value. HR sees the row as restricted_match. /impact counts it as a held row."""
    from app.core import impact
    from app.db.session import tenant_tx
    from app.web.auth import Persona
    from test_event_console import console

    _, _, l9_phone = l9_record(admin_conn)
    ((_, a_email, _),) = standard_cb_people(admin_conn, 1)
    recruiter = Persona("cb_recruiter", *PERSONAS["cb_recruiter"])
    with tenant_tx(recruiter) as conn:
        figures_before = impact.import_figures(conn)
    name = f"Probe Two Hidden {next(_next):04d}"

    hr_job = upload_review_job(client, "cb_hr_exec", [{"name": name, "email": a_email, "phone": l9_phone}])
    held_job = upload_review_job(client, "cb_recruiter", [{"name": f"Probe Held {next(_next):04d}", "email": "",
                                                           "phone": l9_phone}])

    assert review_rows(admin_conn, hr_job) == [("needs_review", "restricted_match")]
    assert counts(admin_conn, hr_job) == counts(admin_conn, held_job) == (1, 0, 0, 0, 1)

    login(client, "cb_recruiter")
    hr_page = client.get(f"/imports/{hr_job}").text
    for hint in (name, a_email, l9_phone, "matches_two_candidates", "restricted"):
        assert hint not in hr_page, hint
    assert _job_page_shape(client, hr_job) == _job_page_shape(client, held_job), "byte for byte a held job"

    _, shown = console(client)
    done = {e["properties"]["job_id"]: e["properties"] for e in shown if "held_for_hr" in e["properties"]}
    figures = [{k: v for k, v in done[j].items() if k not in ("job_id", "duration_sec")} for j in (hr_job, held_job)]
    assert figures[0] == figures[1], "the console's import_completed reads as the held job's"

    with tenant_tx(recruiter) as conn:
        after = impact.import_figures(conn)
    before = figures_before or {"jobs": 0, "rows": 0, "merged": 0, "needs_review": 0}
    assert after == {**before, "jobs": before["jobs"] + 2, "rows": before["rows"] + 2}, "/impact: two held rows"

    login(client, "cb_hr_exec")  # control: HR sees the real row
    hr_view = text_of(client.get(f"/imports/{hr_job}"))
    assert "restricted_match" in hr_view and name in hr_view


def test_b35_hr_fix_matching_l9_and_another_reads_held_to_the_recruiter(fresh_db, client, admin_conn):
    """B-35, the fix path: the recruiter uploads; the HR exec fixes a row with an ordinary candidate's email and the L9
    phone. The recruiter sees it exactly as a row held for HR (its poll is byte-identical to a truly held row's, the
    page lists neither), the console shows held_for_hr with row_id hidden, HR sees the row and its true outcome, and
    /impact doesn't move."""
    from app.core import impact
    from app.db.session import tenant_tx
    from app.web.auth import Persona
    from test_event_console import console

    _, _, l9_phone = l9_record(admin_conn)
    ((a_id, a_email, _),) = standard_cb_people(admin_conn, 1)
    a_before = snapshot(admin_conn, a_id)
    job_id = upload_review_job(client, "cb_recruiter", [blank_row(), blank_row()])
    two_row, held_row = row_id_of(admin_conn, job_id, 1), row_id_of(admin_conn, job_id, 2)
    recruiter = Persona("cb_recruiter", *PERSONAS["cb_recruiter"])
    with tenant_tx(recruiter) as conn:
        figures_before = impact.import_figures(conn)
    typed = {"full_name": f"Fix Probe Two {next(_next):04d}", "email": a_email, "phone": l9_phone, "skills": ""}

    login(client, "cb_hr_exec")
    assert post_fix(client, job_id, two_row, typed).status_code == 200
    run_worker()
    login(client, "cb_recruiter")
    assert post_fix(client, job_id, held_row, {"full_name": f"Fix Probe Held {next(_next):04d}", "email": "",
                                               "phone": l9_phone, "skills": ""}).status_code == 200
    run_worker()

    state = row_state(admin_conn, two_row)
    assert (state["status"], state["reason"], state["candidate_id"]) == ("needs_review", "restricted_match", None)
    assert snapshot(admin_conn, a_id) == a_before, "never merged"
    assert client.get(status_url(job_id, two_row)).text == client.get(status_url(job_id, held_row)).text
    page = client.get(f"/imports/{job_id}").text
    for hint in (typed["full_name"], a_email, two_row, "matches_two_candidates"):
        assert hint not in page, hint
    assert "Fixed later: 0 (2 held for HR review)" in text_of(client.get(f"/imports/{job_id}"))

    page, shown = console(client)
    fixed = [e for e in shown if e["properties"].get("job_id") == job_id and "outcome" in e["properties"]]
    assert len(fixed) == 2 and fixed[0] == fixed[1]
    assert fixed[0]["properties"] == {"job_id": job_id, "row_id": "hidden", "outcome": "held_for_hr"}
    with tenant_tx(recruiter) as conn:
        assert impact.import_figures(conn) == figures_before, "/impact's figures don't move"

    login(client, "cb_hr_exec")  # control: HR sees the row and its true outcome
    assert of_hr(console(client)[1], two_row) == {"job_id": job_id, "row_id": two_row, "outcome": "held_for_hr"}
    assert "restricted_match" in client.get(f"/imports/{job_id}").text


def test_fix_held_for_hr_the_hr_exec_still_sees_the_full_restricted_row(fresh_db, client, admin_conn):
    _, _, l9_phone = l9_record(admin_conn)
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    typed = {"full_name": f"Fix Probe Held {next(_next):04d}", "email": "", "phone": l9_phone, "skills": ""}
    assert queue_fix("cb_recruiter", job_id, row_id, typed) == "queued"
    run_worker()

    login(client, "cb_hr_exec")
    page = text_of(client.get(f"/imports/{job_id}"))
    assert "restricted_match" in page and "TD-T0000" in page, "reason and raw fields"
    assert typed["full_name"] in page, "and the edited values (kept for audit, KL-05-01)"
    assert fix_url(job_id, row_id) not in page, "no Edit action, not even for HR"


# AC-05-09, 10: who may fix what ----------------------------------------------------------------------------------------


def test_fix_another_pod_or_tenant_gets_404_and_changes_nothing(fresh_db, client, admin_conn):
    job_id = upload_review_job(client, "silico_pod_a", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)

    login(client, "silico_pod_b")
    r = post_fix(client, job_id, row_id, typed_person())
    assert r.status_code == 404 and "not available" in r.text
    assert row_state(admin_conn, row_id)["status"] == "needs_review" and fix_outbox(admin_conn, row_id) == []

    login(client, "silico_pod_a")
    assert post_fix(client, job_id, row_id, typed_person()).status_code == 200
    run_worker()
    assert client.get(status_url(job_id, row_id)).status_code == 200

    for persona in ("silico_pod_b", "silico_pod_c", "cb_recruiter"):
        login(client, persona)
        assert client.get(status_url(job_id, row_id)).status_code == 404, persona
        assert post_fix(client, job_id, row_id, typed_person()).status_code == 404, persona
    client.cookies.clear()
    assert client.get(status_url(job_id, row_id)).status_code == 401
    assert post_fix(client, job_id, row_id, typed_person()).status_code == 401
    assert len(fix_outbox(admin_conn, row_id)) == 1, "only Pod A's own fix"


def test_fix_another_tenant_gets_404_on_a_row_never_fixed(fresh_db, client, admin_conn):
    """C-05-005 done-check (Dec 5): before any fix, not only after one."""
    job_id = upload_review_job(client, "silico_pod_a", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    login(client, "cb_recruiter")
    r = post_fix(client, job_id, row_id, typed_person())
    assert r.status_code == 404 and "not available" in r.text
    assert client.get(status_url(job_id, row_id)).status_code == 404
    state = row_state(admin_conn, row_id)
    assert (state["status"], state["edited"], state["fix_round"]) == ("needs_review", None, 0)
    assert fix_outbox(admin_conn, row_id) == [] and status_of(admin_conn, row_id) is None


def test_fix_hr_exec_posting_a_fix_for_a_held_row_gets_409_and_nothing_is_written(fresh_db, client, admin_conn):
    """C-05-005 done-check (Dec 5): the HR exec is in the uploading pod and can see the held row, but restricted_match is
    never editable: 409 "This row can't be edited.", nothing written."""
    _, l9_email, _ = l9_record(admin_conn)
    login(client, "cb_recruiter")
    held_job = upload_ok(client, "topdev", l9_probe_csv(l9_email), "probe.csv")
    run_worker()
    held = str(scalar(admin_conn, "select id from import_rows where job_id = %s and reason = 'restricted_match'", held_job))
    before = row_state(admin_conn, held)

    login(client, "cb_hr_exec")
    r = post_fix(client, held_job, held, typed_person())
    assert r.status_code == 409 and "This row can't be edited." in text_of(r)
    assert row_state(admin_conn, held) == before
    assert fix_outbox(admin_conn, held) == [] and status_of(admin_conn, held) is None


def test_fix_discard_of_a_queued_row_is_409_already_being_imported(fresh_db, client, admin_conn):
    """C-05-005 done-check (Dec 5): reached through the real fix POST, not by setting the status by hand."""
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    assert post_fix(client, job_id, row_id, typed_person()).status_code == 200
    r = client.post(f"/imports/{job_id}/rows/{row_id}/discard")
    assert r.status_code == 409 and "Already being imported." in text_of(r)
    assert row_state(admin_conn, row_id)["status"] == "fix_queued"
    assert status_of(admin_conn, row_id) == "fix_queued" and len(fix_outbox(admin_conn, row_id)) == 1


def test_fix_another_pods_lock_on_the_row_finds_nothing_and_does_not_wait(fresh_db, client, admin_conn):
    """C-05-005 done-check (Dec 5): while Pod A's fix holds the row's lock (uncommitted), Pod B's lock_for_update returns
    at once and locks no row (Postgres applies the UPDATE policies to `for update`), and its update changes nothing.
    A second transaction of Pod A's own does wait (the control)."""
    from app.core import imports
    from app.core.locks import lock_for_update

    job_id = upload_review_job(client, "silico_pod_a", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    holder = Holding(("silico", "pod-a"), lambda conn: imports.queue_fix(conn, job_id, row_id, typed_person()).outcome)
    try:
        assert holder.result == "queued"
        with psycopg.connect(app_dsn()) as conn:
            with conn.transaction():
                set_persona(conn, *PERSONAS["silico_pod_b"])
                conn.execute("select set_config('lock_timeout', '1s', true)")
                lock_for_update(conn, import_row_id=row_id)  # would raise LockNotAvailable if it waited
                locked = conn.execute(
                    "select count(*) from (select 1 from import_rows where id = %s for update) x", (row_id,)
                ).fetchone()[0]
                changed = conn.execute("update import_rows set status = 'discarded' where id = %s", (row_id,)).rowcount
            assert (locked, changed) == (0, 0)
            with pytest.raises(psycopg.errors.LockNotAvailable):
                with conn.transaction():
                    set_persona(conn, *PERSONAS["silico_pod_a"])
                    conn.execute("select set_config('lock_timeout', '300ms', true)")
                    lock_for_update(conn, import_row_id=row_id)
    finally:
        holder.commit()
    assert row_state(admin_conn, row_id)["status"] == "fix_queued", "Pod A's fix committed; Pod B changed nothing"


def test_fix_the_status_of_a_row_never_fixed_is_404(fresh_db, client, admin_conn):
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    assert client.get(status_url(job_id, row_id_of(admin_conn, job_id))).status_code == 404


def test_fix_restricted_row_is_404_and_discarded_or_imported_rows_are_409(fresh_db, client, admin_conn):
    _, l9_email, _ = l9_record(admin_conn)
    login(client, "cb_recruiter")
    held_job = upload_ok(client, "topdev", l9_probe_csv(l9_email), "probe.csv")
    run_worker()
    held = str(scalar(admin_conn, "select id from import_rows where job_id = %s and reason = 'restricted_match'", held_job))
    imported = str(scalar(admin_conn, "select id from import_rows where job_id = %s and status = 'imported'", held_job))
    assert post_fix(client, held_job, held, typed_person()).status_code == 404, "hidden from the recruiter: same as unknown"
    assert post_fix(client, held_job, imported, typed_person()).status_code == 409

    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    assert client.post(f"/imports/{job_id}/rows/{row_id}/discard").status_code == 200
    r = post_fix(client, job_id, row_id, typed_person())
    assert r.status_code == 409 and "Discarded" in r.text
    assert fix_outbox(admin_conn, row_id) == []


# AC-05-11: double submit --------------------------------------------------------------------------------------------------


def test_fix_double_submit_one_wins_the_other_gets_409(fresh_db, client, admin_conn):
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    first = post_fix(client, job_id, row_id, typed_person())
    second = post_fix(client, job_id, row_id, typed_person())
    assert (first.status_code, second.status_code) == (200, 409)
    assert "Already being imported" in second.text, "the row as it now is"
    assert len(fix_outbox(admin_conn, row_id)) == 1


def test_fix_double_submit_at_the_same_moment_waits_and_one_gets_409(fresh_db, client, admin_conn, monkeypatch):
    """Truly at once: Pod A's first fix holds the row's lock, uncommitted; the second waits on it, then sees fix_queued."""
    from app.core import imports

    job_id = upload_review_job(client, "silico_pod_a", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)

    holder = Holding(("silico", "pod-a"), lambda conn: imports.queue_fix(conn, job_id, row_id, typed_person()).outcome)
    assert holder.result == "queued"
    thread, out = web_in_thread(monkeypatch, "silico_pod_a", lambda c: post_fix(c, job_id, row_id, typed_person()))
    try:
        assert_waits_on(admin_conn, holder)
    except AssertionError:
        # Release the held transaction before failing: left open, it blocks the next test's DB reset forever.
        holder.commit()
        thread.join()
        raise
    finish(holder, thread, out)
    assert out["response"].status_code == 409
    assert len(fix_outbox(admin_conn, row_id)) == 1


# AC-05-12: the worker twice, and giving up ---------------------------------------------------------------------------------


def test_fix_worker_running_the_same_fix_again_changes_nothing(fresh_db, client, admin_conn):
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    assert queue_fix("cb_recruiter", job_id, row_id, typed_person()) == "queued"
    run_worker()
    candidates_after = scalar(admin_conn, "select count(*) from candidates")
    state_after = row_state(admin_conn, row_id)

    # A redelivery: the same payload under another key.
    admin_conn.execute(
        "insert into outbox (tenant_id, kind, idempotency_key, payload) values ('carbon_bank', %s, %s, %s)",
        (FIX_KIND, f"import-fix:{row_id}:redelivered", Jsonb({"job_id": job_id, "row_id": row_id})),
    )
    run_worker()
    assert scalar(admin_conn, "select count(*) from candidates") == candidates_after
    assert row_state(admin_conn, row_id) == state_after
    assert len(fixed_events(admin_conn, row_id)) == 1


def test_fix_after_three_failed_attempts_goes_back_to_review(fresh_db, client, admin_conn):
    from app.adapters.inbound import review_fix

    class Broken:
        def run_job(self, conn, payload):
            raise RuntimeError("boom")

        def on_dead(self, conn, payload):
            return review_fix.on_dead(conn, payload)

    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    typed = typed_person()
    assert queue_fix("cb_recruiter", job_id, row_id, typed) == "queued"
    run_worker(handlers={FIX_KIND: Broken()}, skip_backoff=True)

    state = row_state(admin_conn, row_id)
    assert (state["status"], state["reason"]) == ("needs_review", "missing_name_and_contact")
    assert state["edited"]["full_name"] == typed["full_name"], "the edited values are kept"
    assert status_of(admin_conn, row_id) == "still_needs_review"
    assert fixed_events(admin_conn, row_id) == [{"job_id": job_id, "row_id": row_id, "outcome": "fix_failed"}]
    assert fix_outbox(admin_conn, row_id)[0][2] == "dead"
    login(client, "cb_recruiter")
    assert post_fix(client, job_id, row_id, typed_person()).status_code == 200, "the recruiter can submit again"


# AC-05-13: personal data ----------------------------------------------------------------------------------------------------


def test_fix_typed_values_reach_no_event_outbox_status_row_log_or_worker_output(fresh_db, client, admin_conn, caplog, capsys):
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER)
    _, _, l9_phone = l9_record(admin_conn)
    job_id = upload_review_job(client, "cb_recruiter", [blank_row(), blank_row()])
    created_row, held_row = row_id_of(admin_conn, job_id, 1), row_id_of(admin_conn, job_id, 2)
    created = typed_person()
    held = {"full_name": f"Fix Probe Held {next(_next):04d}", "email": f"test.fixheld{next(_next):04d}@example.vn",
            "phone": l9_phone, "skills": ""}
    capsys.readouterr()

    assert post_fix(client, job_id, created_row, created).status_code == 200
    assert post_fix(client, job_id, held_row, held).status_code == 200
    run_worker()
    client.get(status_url(job_id, created_row))
    client.get(status_url(job_id, held_row))
    worker_output = capsys.readouterr().out
    access_log = "\n".join(r.getMessage() for r in caplog.records if r.name == ACCESS_LOGGER)

    stored = "\n".join([
        *(json.dumps(p) + json.dumps(c) for p, c in admin_conn.execute(
            "select properties, tenant_context from events where event_name = 'import_row_fixed'")),
        *(json.dumps(p) for (p,) in admin_conn.execute("select payload from outbox where kind = %s", (FIX_KIND,))),
        *(" ".join(map(str, r)) for r in admin_conn.execute("select * from import_row_status")),
    ])
    for values in (created, held):
        for key in ("full_name", "email", "phone"):
            for where, text in (("stored", stored), ("access log", access_log), ("worker output", worker_output)):
                assert values[key] not in text, (where, key)
    assert f"/imports/{{job_id}}/rows/{{row_id}}/fix" in access_log, "route templates only"
    assert all(set(p) == {"job_id", "row_id", "outcome"} for (p,) in admin_conn.execute(
        "select properties from events where event_name = 'import_row_fixed'"))


def test_fix_event_allowlist_refuses_anything_but_ids_and_an_outcome_code():
    from app.core.events import check_event

    ok = {"job_id": "8f9c2b1e-0d3a-4c4e-9b7a-1f2e3d4c5b6a", "row_id": "1a2b3c4d-5e6f-4a1b-8c9d-0e1f2a3b4c5d"}
    for outcome in ("created", "merged", "still_needs_review", "matches_two_candidates", "held_for_hr", "fix_failed"):
        check_event("import_row_fixed", "import_fix_worker", {**ok, "outcome": outcome})
    for bad in ({**ok, "outcome": "Nguyen Van A"}, {**ok, "outcome": "created", "name": "x"},
                {**ok, "outcome": "created", "phone": "0901234567"}, {"job_id": "0901234567", "outcome": "created"}):
        with pytest.raises(ValueError):
            check_event("import_row_fixed", "import_fix_worker", bad)


# AC-05-14: input too long ------------------------------------------------------------------------------------------------------


def test_fix_too_long_name_is_422_with_the_form_filled_in_and_nothing_written(fresh_db, client, admin_conn):
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    long_name = "Fix Long " + "x" * 192
    assert len(long_name) == 201

    r = post_fix(client, job_id, row_id, {**typed_person(), "full_name": long_name})
    assert r.status_code == 422
    shown = text_of(r)
    assert "Name is too long (200 characters at most)" in shown
    assert f'value="{long_name}"' in shown and shown.count(long_name) == 1, "filled in, never repeated in the message"
    state = row_state(admin_conn, row_id)
    assert (state["status"], state["edited"]) == ("needs_review", None)
    assert fix_outbox(admin_conn, row_id) == []


# AC-05-15: other pods see counts only --------------------------------------------------------------------------------------------


def test_fix_another_pod_sees_the_job_counts_but_no_review_rows(fresh_db, client, admin_conn):
    seen_email = f"test.fixpodrow{next(_next):04d}@example.vn"
    job_id = upload_review_job(client, "silico_pod_a", [{"name": "", "email": seen_email, "phone": ""}, *make_people(1)])
    row_id = row_id_of(admin_conn, job_id, 1)
    assert seen_email in text_of(client.get(f"/imports/{job_id}")), "Pod A sees its own review row"

    login(client, "silico_pod_b")
    page = text_of(client.get(f"/imports/{job_id}"))
    assert "new candidates" in page and "need a look" in page, "the counts"
    assert row_id not in page and seen_email not in page and "missing_name" not in page, "no review rows"


# FIX-03 (Dec 5, Hoang, found in H-05-006-1): a phone the app can't read is refused on the fix form, never stored unread


@pytest.mark.parametrize("phone", ["09012333210", "0162 345 6789"], ids=["hoang_typo_11_digit_09", "pre_2018_11_digit_01x"])
def test_fix_phone_the_app_cannot_read_is_422_and_nothing_is_written(fresh_db, client, admin_conn, caplog, phone):
    """AC-05-18: an 11-digit 09… (what Hoang typed) or 01x… (a pre-2018 mobile) is not a number the app reads."""
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER)
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    events_before = scalar(admin_conn, "select count(*) from events")

    r = post_fix(client, job_id, row_id, {**typed_person(), "phone": phone})
    assert r.status_code == 422
    shown = text_of(r)
    assert "Phone not recognised: check the number" in shown
    assert f'value="{phone}"' in shown and shown.count(phone) == 1, "kept in the field, never repeated in the message"
    state = row_state(admin_conn, row_id)
    assert (state["status"], state["edited"], state["fix_round"]) == ("needs_review", None, 0)
    assert fix_outbox(admin_conn, row_id) == [] and status_of(admin_conn, row_id) is None
    assert scalar(admin_conn, "select count(*) from events") == events_before, "no event for a refused form"
    assert scalar(admin_conn, "select count(*) from events where properties::text like %s or tenant_context::text like %s",
                  f"%{phone}%", f"%{phone}%") == 0
    access_log = "\n".join(rec.getMessage() for rec in caplog.records if rec.name == ACCESS_LOGGER)
    assert phone not in access_log and "/imports/{job_id}/rows/{row_id}/fix" in access_log

    assert post_fix(client, job_id, row_id, {**typed_person(), "phone": ""}).status_code == 200, "an empty phone is fine"


@pytest.mark.parametrize("typed_phone, expected", [
    ("+1 415 555 {k:04d}", "+1415555{k:04d}"),
    ("+49 30 12{k:02d} 34{k:02d}", "+493012{k:02d}34{k:02d}"),
    ("0933 1{k:02d} 4{k:02d}", "+849331{k:02d}4{k:02d}"),  # 0 + 9 digits
    ("024 38{k:02d} 12{k:02d}", "+842438{k:02d}12{k:02d}"),
], ids=["us_plus_1", "germany_plus_49", "vn_mobile_10_digit", "vn_landline"])
def test_fix_with_an_international_or_landline_phone_is_accepted_and_imported(fresh_db, client, admin_conn, typed_phone, expected):
    job_id = upload_review_job(client, "cb_recruiter", [blank_row()])
    row_id = row_id_of(admin_conn, job_id)
    k = next(_next) % 100
    typed = {**typed_person(), "phone": typed_phone.format(k=k)}

    assert post_fix(client, job_id, row_id, typed).status_code == 200
    run_worker()
    state = row_state(admin_conn, row_id)
    assert (state["status"], state["fix_outcome"]) == ("imported_after_edit", "created")
    assert scalar(admin_conn, "select phone_norm from candidates where id = %s", state["candidate_id"]) == expected.format(k=k)
