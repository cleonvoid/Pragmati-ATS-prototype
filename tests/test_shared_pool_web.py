"""Acceptance tests for SPEC-01, pages: import pages, pool search, profile, notes, contact (row 01).

AC-01-10, 12, 13, 14, 15, 17 (page), 18, 19 (profile). The API and worker are in test_shared_pool_import.py.

Written before any row 01 code (C-01-001). Test names carry the keyword their card's done-check
selects with `pytest -k`: import_page / discard (008), pool_search (009), profile / notes (010),
contacted (011).

Markup these tests pin (decided here, so a card may propose a change):
- every candidate in /pool/results starts with the attribute data-candidate-id="<uuid>"; the text up to
  the next such attribute belongs to that candidate;
- the UI never shows another pod's name (a pod name is a client account). The contacted flag reads "contacted this
  week by a recruiter in your pod" and/or "contacted this week by a recruiter in another pod" (one "another pod" flag however many pods); results and
  the profile say "in process with your pod" and/or "in process with N other pods" ("1 other pod" for one);
- dates on pages are ISO (YYYY-MM-DD);
- a needs-review row on /imports/{job_id} shows its reason code and a Discard action posting to
  /imports/{job_id}/rows/{row_id}/discard;
- a recruiter's job page says "N row(s) held for HR review" and nothing else about those rows;
- a job row polls with hx-trigger="every 1s" while it is queued or running, and not once it is done.

Tests that run the worker or mutate data use `fresh_db`; the others only read.
"""

import html as html_lib
import re
import uuid
from zoneinfo import ZoneInfo

import pytest

from conftest import (
    RESTRICTED_NAME,
    changer_emails,
    engineer_id,
    import_fixtures,
    l9_probe_csv,
    l9_record,
    login,
    make_people,
    run_worker,
    topdev_csv,
    upload_ok,
)

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def scalar(conn, query, *args):
    return conn.execute(query, args).fetchone()[0]


def text_of(response) -> str:
    """The page with HTML entities decoded, so "Vũ" or an apostrophe compares as plain text."""
    return html_lib.unescape(response.text)


def result_ids(page: str) -> list[str]:
    """The candidate ids in a /pool/results fragment, in page order."""
    return re.findall(rf'data-candidate-id="({UUID})"', page)


def result_block(page: str, candidate_id: str) -> str:
    """The text of one result: from its marker to the next marker (or the end)."""
    marker = f'data-candidate-id="{candidate_id}"'
    assert marker in page, f"candidate {candidate_id} is not in the results: {page[:200]!r}"
    start = page.index(marker)
    nxt = page.find("data-candidate-id=", start + 1)
    return page[start: nxt if nxt != -1 else len(page)]


# A pod's name or id as it could leak: "Pod A", "pod-a", "Pod  C" ...
NAMES_A_POD = re.compile(r"\bpod[\s_-]*[a-c]\b", re.IGNORECASE)


# What Pod B must never see: Pod A or Pod C by name or id ("Pod A", "pod-a", "pod c"), as whole words, any case.
OTHER_PODS_FROM_POD_B = re.compile(r"\bpod[ -]?[ac]\b", re.IGNORECASE)


def main_of(page: str) -> str:
    """What is inside <main>: the page without the header (whose persona picker lists every persona)
    and without the event console."""
    match = re.search(r"<main>(.*?)</main>", page, re.DOTALL)
    assert match, "page has no <main>"
    return match.group(1)


def search_page(client, persona, **params) -> str:
    """Log in as the persona and return the text of /pool/results for these filters."""
    login(client, persona)
    return text_of(client.get("/pool/results", params=params))


def last_event(conn, name, tenant):
    return conn.execute(
        "select properties from events where event_name = %s and tenant_id = %s order by id desc limit 1",
        (name, tenant),
    ).fetchone()[0]


# ---------------------------------------------------------------------------------------------
# Every new page fails closed
# ---------------------------------------------------------------------------------------------

SOME_ID = str(uuid.uuid4())


@pytest.mark.parametrize(
    "method, path",
    [
        ("get", "/imports"),
        ("get", f"/imports/{SOME_ID}"),
        ("get", f"/imports/{SOME_ID}/status"),
        ("post", f"/imports/{SOME_ID}/rows/{SOME_ID}/discard"),
        ("get", "/pool"),
        ("get", "/pool/results?skill=Go"),
        ("get", f"/candidates/{SOME_ID}"),
        ("post", f"/candidates/{SOME_ID}/notes"),
        ("post", f"/candidates/{SOME_ID}/contact"),
    ],
)
def test_pages_without_a_persona_are_401(client, method, path):
    client.cookies.clear()
    assert getattr(client, method)(path).status_code == 401


def test_nav_links_home_import_and_pool(client):
    login(client, "cb_recruiter")
    page = client.get("/").text
    assert 'href="/imports"' in page and 'href="/pool"' in page


# ---------------------------------------------------------------------------------------------
# Import pages (C-01-008): AC-01-10 and AC-01-17 (page)
# ---------------------------------------------------------------------------------------------


def test_import_page_has_the_upload_form(client):
    """Flow 1. htmx 4 needs the encoding named, and the key goes in a header."""
    login(client, "cb_recruiter")
    r = client.get("/imports")
    assert r.status_code == 200
    for needle in ('hx-encoding="multipart/form-data"', 'name="board"', 'name="file"', "Idempotency-Key"):
        assert needle in r.text, needle
    for board in ("itviec", "topdev", "linkedin"):
        assert board in r.text


def test_import_page_polls_every_second_only_while_the_job_is_queued(fresh_db, client):
    login(client, "cb_recruiter")
    job_id = upload_ok(client, "topdev", topdev_csv(make_people(2)), "a.csv")
    listing = client.get("/imports").text
    assert job_id in listing
    queued = client.get(f"/imports/{job_id}/status")
    assert queued.status_code == 200
    assert 'hx-trigger="every 1s"' in queued.text and f"/imports/{job_id}/status" in queued.text

    run_worker()
    done = client.get(f"/imports/{job_id}/status")
    assert done.status_code == 200
    assert "done" in done.text
    assert "every 1s" not in done.text, "a finished job stops polling"


def test_import_page_lists_review_rows_and_discard_keeps_them(fresh_db, client, admin_conn):
    """AC-01-10."""
    login(client, "cb_recruiter")
    jobs = import_fixtures(client)
    topdev_job = jobs[1]  # the TopDev export has one malformed row

    rows = admin_conn.execute(
        "select id, raw, reason from import_rows where job_id = %s and status = 'needs_review'", (topdev_job,)
    ).fetchall()
    assert len(rows) == 1
    row_id, raw, reason = rows[0]
    page = text_of(client.get(f"/imports/{topdev_job}"))
    assert reason in page, "the reason is shown"
    assert f"/imports/{topdev_job}/rows/{row_id}/discard" in page, "with its Discard action"
    identifying = [v for v in raw.values() if isinstance(v, str) and 3 <= len(v) <= 60]
    assert identifying, "the raw row keeps something that identifies it"
    assert all(v in page for v in identifying), "the raw fields are shown"

    # Discard: the row stays for audit, an event says so.
    r = client.post(f"/imports/{topdev_job}/rows/{row_id}/discard")
    assert r.status_code == 200 and "discarded" in r.text
    status, discarded_at = admin_conn.execute(
        "select status, discarded_at from import_rows where id = %s", (row_id,)
    ).fetchone()
    assert status == "discarded" and discarded_at is not None
    assert last_event(admin_conn, "import_row_discarded", "carbon_bank") == {"job_id": topdev_job, "row_id": str(row_id)}
    assert "discarded" in text_of(client.get(f"/imports/{topdev_job}"))

    # Twice, a row that was never in review, an unknown row, another tenant's row.
    assert client.post(f"/imports/{topdev_job}/rows/{row_id}/discard").status_code == 409
    imported_id = scalar(admin_conn, "select id from import_rows where job_id = %s and status = 'imported' limit 1", topdev_job)
    assert client.post(f"/imports/{topdev_job}/rows/{imported_id}/discard").status_code == 409
    assert client.post(f"/imports/{topdev_job}/rows/{uuid.uuid4()}/discard").status_code == 404
    login(client, "silico_pod_a")
    assert client.post(f"/imports/{topdev_job}/rows/{row_id}/discard").status_code == 404


def test_import_page_held_for_hr_shows_the_recruiter_only_a_count(fresh_db, client, admin_conn):
    """AC-01-17, page side: the recruiter learns nothing about the hidden candidate; the HR exec sees the row."""
    l9_id, l9_email, _ = l9_record(admin_conn)
    l9_name = scalar(admin_conn, "select full_name from candidates where id = %s", l9_id)

    login(client, "cb_recruiter")
    job_id = upload_ok(client, "topdev", l9_probe_csv(l9_email), "probe.csv")
    run_worker()

    recruiter_page = text_of(client.get(f"/imports/{job_id}"))
    assert "1 row held for HR review" in recruiter_page
    for hidden in (RESTRICTED_NAME, l9_name, l9_email, l9_email.upper(), "exec_band", "restricted", f"/candidates/{l9_id}"):
        assert hidden not in recruiter_page, f"the recruiter's job page must not show {hidden!r}"
    assert "restricted" not in client.get(f"/v1/imports/{job_id}").text

    login(client, "cb_hr_exec")
    hr_page = text_of(client.get(f"/imports/{job_id}"))
    assert RESTRICTED_NAME in hr_page and "restricted_match" in hr_page


HTMX = {"HX-Request": "true"}


def test_import_page_every_render_has_a_fresh_idempotency_key(client):
    """Flow 1: the key is per page load, so a double click is one job and a second file is a second job."""
    login(client, "cb_recruiter")
    keys = [re.search(rf'"Idempotency-Key":\s*"({UUID})"', client.get("/imports").text) for _ in range(2)]
    assert all(keys), "the upload form carries an Idempotency-Key header value"
    assert keys[0].group(1) != keys[1].group(1)


def test_import_page_htmx_upload_returns_the_panel_with_a_polling_job_row_and_a_new_key(fresh_db, client):
    """htmx 4 only sends a file with hx-encoding multipart; the reply is the whole panel, so the key is renewed."""
    login(client, "cb_recruiter")
    key = str(uuid.uuid4())
    r = client.post(
        "/v1/candidates/import", data={"board": "topdev"}, headers={**HTMX, "Idempotency-Key": key},
        files={"file": ("a.csv", topdev_csv(make_people(2)), "text/csv")},
    )
    assert r.status_code == 202
    assert 'id="upload-panel"' in r.text and 'hx-trigger="every 1s"' in r.text
    new_key = re.search(rf'"Idempotency-Key":\s*"({UUID})"', r.text).group(1)
    assert new_key != key, "a second file uploaded from the same page must not collide with the first"

    second = client.post(
        "/v1/candidates/import", data={"board": "topdev"}, headers={**HTMX, "Idempotency-Key": new_key},
        files={"file": ("b.csv", topdev_csv(make_people(2)), "text/csv")},
    )
    assert second.status_code == 202, "the renewed key works for a different file"
    third_key = re.search(rf'"Idempotency-Key":\s*"({UUID})"', second.text).group(1)
    assert len({key, new_key, third_key}) == 3, "every reply carries a key nobody has used"


@pytest.mark.parametrize(
    "data, files, headers, status",
    [
        ({"board": "topdev"}, {"file": ("a.csv", b"", "text/csv")}, {"Idempotency-Key": "k-empty"}, 422),
        ({"board": "monster"}, {"file": ("a.csv", b"x", "text/csv")}, {"Idempotency-Key": "k-board"}, 422),
        ({"board": "topdev"}, None, {"Idempotency-Key": "k-nofile"}, 422),
        ({"board": "topdev"}, {"file": ("a.csv", b"x", "text/csv")}, {}, 400),
    ],
    ids=["empty_file", "bad_board", "no_file_chosen", "no_key"],
)
def test_import_page_htmx_upload_errors_come_back_as_a_panel_not_json(client, data, files, headers, status):
    """htmx 4 swaps 4xx responses into the page, so the API answers an htmx request with a fragment on purpose."""
    login(client, "cb_recruiter")
    r = client.post("/v1/candidates/import", data=data, files=files or {}, headers={**HTMX, **headers})
    assert r.status_code == status
    assert r.headers["content-type"].startswith("text/html")
    assert 'id="upload-panel"' in r.text and "detail" not in r.text and "{" not in re.sub(r"hx-headers='[^']*'", "", r.text)


def test_import_page_htmx_409_for_a_reused_key_tells_the_user_and_renews_the_key(client):
    login(client, "cb_recruiter")
    key = str(uuid.uuid4())
    upload_ok(client, "topdev", topdev_csv(make_people(1)), "a.csv", key=key)
    r = client.post(
        "/v1/candidates/import", data={"board": "topdev"}, headers={**HTMX, "Idempotency-Key": key},
        files={"file": ("b.csv", topdev_csv(make_people(1)), "text/csv")},
    )
    assert r.status_code == 409 and 'id="upload-panel"' in r.text and "different file" in r.text
    assert key not in r.text


def test_import_page_signed_out_htmx_request_gets_a_one_line_fragment_not_the_picker_page(client):
    client.cookies.clear()
    for method, path in [("get", f"/imports/{SOME_ID}/status"), ("post", f"/imports/{SOME_ID}/rows/{SOME_ID}/discard")]:
        r = getattr(client, method)(path, headers=HTMX)
        assert r.status_code == 401
        assert "<html" not in r.text.lower() and "Signed out" in r.text


def test_import_page_unknown_job_status_is_a_404_fragment(client):
    login(client, "cb_recruiter")
    r = client.get(f"/imports/{uuid.uuid4()}/status", headers=HTMX)
    assert r.status_code == 404 and "detail" not in r.text


def test_import_page_shows_the_file_name_only_to_the_pod_that_uploaded_it(fresh_db, client):
    """A file name can name a client. Another pod sees the job (it is the tenant's) but not what it was called."""
    login(client, "silico_pod_a")
    job_id = upload_ok(client, "topdev", topdev_csv(make_people(1)), "acme_bank_shortlist.csv")
    assert "acme_bank_shortlist.csv" in client.get("/imports").text
    assert "acme_bank_shortlist.csv" in client.get(f"/imports/{job_id}").text
    login(client, "silico_pod_b")
    for path in ("/imports", f"/imports/{job_id}", f"/imports/{job_id}/status"):
        page = text_of(client.get(path))
        assert "acme_bank_shortlist" not in page, path
    assert job_id in client.get("/imports").text, "still listed as a job of the tenant"
    assert "another pod" in text_of(client.get(f"/imports/{job_id}")).lower()


def test_import_page_discard_needs_the_rows_own_job_in_the_url(fresh_db, client, admin_conn):
    login(client, "cb_recruiter")
    jobs = import_fixtures(client)
    row_id = scalar(admin_conn, "select id from import_rows where job_id = %s and status = 'needs_review'", jobs[1])
    assert client.post(f"/imports/{jobs[2]}/rows/{row_id}/discard").status_code == 404, "another job's id"
    assert scalar(admin_conn, "select status from import_rows where id = %s", row_id) == "needs_review"
    assert client.post(f"/imports/{jobs[1]}/rows/{row_id}/discard").status_code == 200


def test_import_page_discard_by_another_pod_is_a_404_and_changes_nothing(fresh_db, client, admin_conn):
    """SPEC-01 change note (Dec 5) / SPEC-05 FR-05-13, AC-05-15: only the pod that uploaded a job may change its rows."""
    login(client, "silico_pod_a")
    job_id = upload_ok(client, "topdev", topdev_csv([{"name": "", "email": "", "phone": ""}]), "rows.csv")
    run_worker()
    row_id = scalar(admin_conn, "select id from import_rows where job_id = %s", job_id)
    login(client, "silico_pod_b")
    r = client.post(f"/imports/{job_id}/rows/{row_id}/discard")
    assert r.status_code == 404 and "not available" in r.text
    assert scalar(admin_conn, "select status from import_rows where id = %s", row_id) == "needs_review"
    login(client, "silico_pod_a")
    assert client.post(f"/imports/{job_id}/rows/{row_id}/discard").status_code == 200, "the uploading pod still can"


def test_import_page_discard_of_a_row_held_for_hr_is_a_404_for_the_recruiter(fresh_db, client, admin_conn):
    """The recruiter must not be able to tell a held row from a missing one."""
    l9_id, l9_email, _ = l9_record(admin_conn)
    login(client, "cb_recruiter")
    job_id = upload_ok(client, "topdev", l9_probe_csv(l9_email), "probe.csv")
    run_worker()
    held = scalar(admin_conn, "select id from import_rows where job_id = %s and reason = 'restricted_match'", job_id)
    assert client.post(f"/imports/{job_id}/rows/{held}/discard").status_code == 404
    assert scalar(admin_conn, "select status from import_rows where id = %s", held) == "needs_review"
    login(client, "cb_hr_exec")
    assert client.post(f"/imports/{job_id}/rows/{held}/discard").status_code == 200


# ---------------------------------------------------------------------------------------------
# Pool search (C-01-009): AC-01-12
# ---------------------------------------------------------------------------------------------


def expected_ids(conn, tenant="silico", skill="", seniority="", availability="", q=""):
    """What a search must return, worked out in SQL: a skill is a whole word (Go is not Django), any case."""
    rows = conn.execute(
        "select id from candidates where tenant_id = %s and confidentiality_tier = 'standard' "
        "and (%s = '' or exists (select 1 from unnest(skills) s where lower(s) = lower(%s))) "
        "and (%s = '' or seniority = %s) and (%s = '' or availability = %s) "
        "and (%s = '' or full_name ilike '%%' || %s || '%%')",
        (tenant, skill, skill, seniority, seniority, availability, availability, q, q),
    )
    return {str(r[0]) for r in rows}


def test_pool_search_form_page(client):
    login(client, "silico_pod_b")
    r = client.get("/pool")
    assert r.status_code == 200
    for field in ("skill", "seniority", "availability", "q"):
        assert f'name="{field}"' in r.text, field


def test_pool_search_pod_b_go_senior_available_finds_nobody_but_go_finds_every_go_engineer(client, admin_conn):
    """AC-01-12: before row 03 no senior Go engineer is available; "Go" alone spans every pod."""
    login(client, "silico_pod_b")

    senior = {"skill": "Go", "seniority": "senior", "availability": "available"}
    assert expected_ids(admin_conn, **senior) == set()
    r = client.get("/pool/results", params=senior)
    assert r.status_code == 200
    assert result_ids(r.text) == []
    assert last_event(admin_conn, "pool_search", "silico")["results"] == 0

    go = expected_ids(admin_conn, skill="Go")
    assert len(go) == 8
    r = client.get("/pool/results", params={"skill": "Go"})
    assert sorted(result_ids(r.text)) == sorted(go)
    event = last_event(admin_conn, "pool_search", "silico")
    assert event["results"] == 8 and event["pods_covered"] == 3
    assert event["latency_ms"] >= 0


@pytest.mark.parametrize(
    "params",
    [
        {"skill": "Go"},
        {"skill": "go"},                                  # any case
        {"skill": "Django"},                              # "Go" must not find it, "Django" must
        {"skill": "Go", "seniority": "senior"},
        {"skill": "Go", "availability": "assigned"},
        {"seniority": "junior", "availability": "available"},
        {"q": "Thanh Giang"},                             # name contains
    ],
    ids=["go", "go_lowercase", "django", "go_senior", "go_assigned", "junior_available", "name"],
)
def test_pool_search_filters(client, admin_conn, params):
    login(client, "silico_pod_c")
    expected = expected_ids(admin_conn, **params)
    assert expected, "the seed has someone for this search"
    ids = result_ids(client.get("/pool/results", params=params).text)
    assert sorted(ids) == sorted(expected)
    assert len(ids) == len(set(ids)), "nobody is listed twice"


def test_pool_search_result_shows_skills_seniority_availability_and_pods(client, admin_conn):
    page = search_page(client, "silico_pod_b", skill=".NET")
    collision = engineer_id(admin_conn, "ERP-ENG-136")  # Huỳnh Bảo An: .NET, C#, Azure; junior, assigned
    block = result_block(page, collision)
    for shown in ("Huỳnh Bảo An", ".NET", "C#", "Azure"):
        assert shown in block, shown
    assert "junior" in block.lower() and "assigned" in block.lower()
    assert "in process with your pod" in block and "in process with 1 other pod" in block, "Pod B and one other pod (Pod A)"
    assert not NAMES_A_POD.search(block)
    assert "in process with 2 other pods" in result_block(search_page(client, "silico_pod_c", skill=".NET"), collision)

    # An available engineer shows the date from which he or she is free.
    go = search_page(client, "silico_pod_b", skill="Go", availability="available")
    for cid, available_from in admin_conn.execute(
        "select id, available_from from candidates where tenant_id = 'silico' and 'Go' = any(skills) "
        "and availability = 'available'"
    ).fetchall():
        block = result_block(go, str(cid))
        assert "available" in block.lower() and available_from.isoformat() in block

    # Someone no pod has contacted carries no flag.
    quiet = engineer_id(admin_conn, "ERP-ENG-130")
    assert "contacted this week" not in result_block(search_page(client, "silico_pod_b", skill="Go"), quiet)


def test_pool_search_hides_the_l9_candidate_from_a_recruiter(client, admin_conn):
    l9_id, _, _ = l9_record(admin_conn)
    name = scalar(admin_conn, "select full_name from candidates where id = %s", l9_id)

    login(client, "cb_recruiter")
    r = client.get("/pool/results", params={"q": name})
    assert result_ids(r.text) == [] and name not in r.text
    assert last_event(admin_conn, "pool_search", "carbon_bank")["pods_covered"] == 1

    login(client, "cb_hr_exec")
    assert result_ids(client.get("/pool/results", params={"q": name}).text) == [str(l9_id)]


# ---------------------------------------------------------------------------------------------
# The contacted flag and Log contact (C-01-011): AC-01-13
# ---------------------------------------------------------------------------------------------


YOURS, OTHER = "contacted this week by a recruiter in your pod", "contacted this week by a recruiter in another pod"


def flags(block: str) -> set[str]:
    """The distinct contacted-flag phrases in a result (lower case)."""
    return {m.lower() for m in re.findall(r"contacted this week by a recruiter in [a-z]+ pod", block, flags=re.IGNORECASE)}


def test_contacted_flag_says_your_pod_or_another_pod_and_log_contact_from_pod_c_adds_one(fresh_db, client, admin_conn):
    """AC-01-13: no pod name in the flag, and one "another pod" however many other pods."""
    cid = engineer_id(admin_conn, "ERP-ENG-136")  # active in Pod A (contacted 2 days ago) and Pod B (9 days ago)

    block = result_block(search_page(client, "silico_pod_b", skill=".NET"), cid)
    assert OTHER in block, "Pod A contacted this week"
    assert YOURS not in block, "Pod B's own contact is 9 days old"
    assert not re.search(r"contacted this week by (a recruiter in )?pod", block, re.IGNORECASE), "the flag names no pod"

    login(client, "silico_pod_c")
    r = client.post(
        f"/candidates/{cid}/contact",
        data={"acknowledge": "yes", "ack_reason": "Pod C client asked for an extra .NET engineer on a separate brief."},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"].endswith(f"/candidates/{cid}")
    status, fresh = admin_conn.execute(
        "select status, contacted_at > now() - interval '1 minute' from submittals where candidate_id = %s and pod_id = 'pod-c'",
        (cid,),
    ).fetchone()
    assert (status, fresh) == ("active", True), "Log contact creates an active submittal for the pod"
    assert last_event(admin_conn, "contact_logged", "silico") == {"candidate_id": cid, "pod_id": "pod-c"}

    for persona in ("silico_pod_a", "silico_pod_c"):  # each sees its own contact and the other pod's
        block = result_block(search_page(client, persona, skill=".NET"), cid)
        assert flags(block) == {YOURS, OTHER}, (persona, flags(block))
        assert "in process with your pod" in block and "in process with 2 other pods" in block, "three pods are active now"
        assert not NAMES_A_POD.search(block)
    # Pod B's own contact is still old, so Pod B sees only "another pod" (two other pods contacted, one flag).
    block = result_block(search_page(client, "silico_pod_b", skill=".NET"), cid)
    assert flags(block) == {OTHER}, flags(block)


def test_contacted_log_contact_again_updates_the_pods_existing_submittal(fresh_db, client, admin_conn):
    cid = engineer_id(admin_conn, "ERP-ENG-136")
    login(client, "silico_pod_b")
    assert client.post(f"/candidates/{cid}/contact", follow_redirects=False).status_code == 303
    assert client.post(f"/candidates/{cid}/contact", follow_redirects=False).status_code == 303
    rows = admin_conn.execute(
        "select status, contacted_at > now() - interval '1 minute' from submittals "
        "where candidate_id = %s and pod_id = 'pod-b'", (cid,)
    ).fetchall()
    assert rows == [("active", True)], "one active submittal per pod, its contact time refreshed"
    assert YOURS in result_block(search_page(client, "silico_pod_b", skill=".NET"), cid)


# ---------------------------------------------------------------------------------------------
# Profile and pod notes (C-01-010): AC-01-14, 15, 18, 19
# ---------------------------------------------------------------------------------------------


def profile(client, candidate_id):
    return client.get(f"/candidates/{candidate_id}")


def test_profile_shows_how_many_other_pods_are_active_and_the_contacted_flag(fresh_db, client, admin_conn):
    # fresh_db: it reads the seeded contact times, and the contacted tests above change them in the shared test DB.
    cid = engineer_id(admin_conn, "ERP-ENG-136")  # active in Pod A and Pod B; Pod A contacted 2 days ago
    # persona -> (what its profile must say, what it must not). Pod B's own contact is 9 days old: no "your pod" flag.
    expected = {
        "silico_pod_c": (["in process with 2 other pods", OTHER], ["in process with your pod"]),
        "silico_pod_b": (["in process with your pod", "in process with 1 other pod", OTHER], [YOURS]),
    }
    for persona, (must, must_not) in expected.items():
        login(client, persona)
        page = main_of(text_of(profile(client, cid)))
        assert "Huỳnh Bảo An" in page
        assert all(line in page for line in must), (persona, must)
        assert not any(line in page for line in must_not), (persona, must_not)
        assert not NAMES_A_POD.search(page), f"{persona}: the profile names a pod"


def test_profile_notes_are_private_to_each_pod(fresh_db, client, admin_conn):
    """AC-01-14."""
    cid = engineer_id(admin_conn, "ERP-ENG-130")
    notes = {"silico_pod_a": f"Pod A private {uuid.uuid4()}", "silico_pod_b": f"Pod B private {uuid.uuid4()}"}
    for persona, body in notes.items():
        login(client, persona)
        r = client.post(f"/candidates/{cid}/notes", data={"body": body}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith(f"/candidates/{cid}")
        assert last_event(admin_conn, "pod_note_added", "silico") == {"candidate_id": cid}

    a_body, b_body = notes["silico_pod_a"], notes["silico_pod_b"]
    expectations = {"silico_pod_a": (a_body, b_body), "silico_pod_b": (b_body, a_body), "silico_pod_c": (None, None)}
    for persona, (mine, theirs) in expectations.items():
        login(client, persona)
        page = text_of(profile(client, cid))
        if mine:
            assert mine in page, f"{persona} sees its own note"
            assert theirs not in page, f"{persona} must not see the other pod's note"
        else:
            assert a_body not in page and b_body not in page

    pods = dict(admin_conn.execute("select body, pod_id from pod_notes where candidate_id = %s", (cid,)).fetchall())
    assert pods == {a_body: "pod-a", b_body: "pod-b"}
    assert scalar(admin_conn, "select count(*) from events where properties::text like %s", f"%{a_body}%") == 0


@pytest.mark.parametrize("body, status", [("", 422), ("x" * 2001, 422), ("x" * 2000, 303)], ids=["empty", "too_long", "longest_allowed"])
def test_profile_note_length_limits(fresh_db, client, admin_conn, body, status):
    cid = engineer_id(admin_conn, "ERP-ENG-130")
    login(client, "silico_pod_a")
    before = scalar(admin_conn, "select count(*) from pod_notes")
    r = client.post(f"/candidates/{cid}/notes", data={"body": body}, follow_redirects=False)
    assert r.status_code == status
    assert scalar(admin_conn, "select count(*) from pod_notes") == before + (1 if status == 303 else 0)


def test_profile_of_a_candidate_the_persona_cannot_see_is_404(client, admin_conn):
    """AC-01-15: the same answer as for an id that does not exist, and no hint of who it is."""
    l9_id, _, _ = l9_record(admin_conn)
    l9_name = scalar(admin_conn, "select full_name from candidates where id = %s", l9_id)
    silico = engineer_id(admin_conn, "ERP-ENG-130")
    cb_candidate = scalar(admin_conn, "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' limit 1")

    login(client, "cb_recruiter")
    hidden, missing = profile(client, l9_id), profile(client, uuid.uuid4())
    assert hidden.status_code == missing.status_code == 404
    assert l9_name not in hidden.text and "exec_band" not in hidden.text
    assert profile(client, silico).status_code == 404, "another tenant's candidate"
    # Writing to a candidate you cannot see is no different from reading one.
    assert client.post(f"/candidates/{l9_id}/notes", data={"body": "hello"}, follow_redirects=False).status_code == 404
    assert client.post(f"/candidates/{l9_id}/contact", follow_redirects=False).status_code == 404
    assert scalar(admin_conn, "select count(*) from pod_notes where candidate_id = %s", l9_id) == 0

    login(client, "cb_hr_exec")
    assert profile(client, l9_id).status_code == 200
    login(client, "silico_pod_a")
    assert profile(client, cb_candidate).status_code == 404


def test_import_page_of_another_tenants_job_is_404(client):
    """AC-01-15, page side (the JSON side is in test_shared_pool_import.py)."""
    login(client, "cb_recruiter")
    job_id = upload_ok(client, "topdev", topdev_csv(make_people(1)), "a.csv")
    assert client.get(f"/imports/{job_id}").status_code == 200
    login(client, "silico_pod_a")
    assert client.get(f"/imports/{job_id}").status_code == 404
    assert client.get(f"/imports/{job_id}/status").status_code == 404


def iso_dates(moment):
    """The dates a timestamp may be shown as: in UTC (the DB) or in Vietnam time (the clinic)."""
    return {moment.date().isoformat(), moment.astimezone(ZoneInfo("Asia/Ho_Chi_Minh")).date().isoformat()}


def test_profile_says_consent_not_verified_for_imports_and_shows_the_date_for_seeded(fresh_db, client, admin_conn):
    """AC-01-18."""
    login(client, "cb_recruiter")
    import_fixtures(client)

    imported = scalar(admin_conn, "select id from candidates where consent_source = 'board_export_unverified' limit 1")
    page = text_of(profile(client, imported))
    assert "Consent not verified" in page and "board_export_unverified" in page

    seeded, name, email, phone, consent_at = admin_conn.execute(
        "select id, full_name, email, phone, consent_at from candidates where tenant_id = 'carbon_bank' "
        "and confidentiality_tier = 'standard' and consent_at is not null order by email_norm limit 1"
    ).fetchone()
    page = text_of(profile(client, seeded))
    assert "Consent not verified" not in page
    assert any(d in page for d in iso_dates(consent_at)), "the consent date"
    # The shared fields, contacts included (RLS keeps them inside the tenant).
    assert name in page and email in page and phone.replace(" ", "") in page.replace(" ", "")


def test_profile_lists_both_emails_of_a_changed_email(fresh_db, client, admin_conn):
    """AC-01-19, profile side: the newest email on top, every email ever seen under sources."""
    b, a = changer_emails()
    login(client, "cb_recruiter")
    import_fixtures(client)
    cid = scalar(admin_conn, "select id from candidates where email_norm = %s", b.lower())

    page = text_of(profile(client, cid))
    assert a in page and b in page
    for board in ("itviec", "topdev", "linkedin"):
        assert board in page.lower(), f"{board} is listed as a source"


# ---------------------------------------------------------------------------------------------
# AC-01-23: the UI never shows another pod's name. A guard across every page; it needs all the
# pages, so it goes green with the last of them (C-01-012 runs it), not with one card.
# ---------------------------------------------------------------------------------------------


def test_ui_never_shows_another_pods_name(fresh_db, client, admin_conn):
    cid = engineer_id(admin_conn, "ERP-ENG-136")       # active in Pod A and Pod B, contacted by both
    login(client, "silico_pod_a")
    job_id = upload_ok(client, "topdev", topdev_csv(make_people(2)), "from_pod_a.csv")  # a job Pod A uploaded
    assert client.post(f"/candidates/{cid}/notes", data={"body": "Pod A only"}, follow_redirects=False).status_code == 303
    login(client, "silico_pod_c")
    assert client.post(
        f"/candidates/{cid}/contact",
        data={"acknowledge": "yes", "ack_reason": "Pod C client asked for an extra .NET engineer on a separate brief."},
        follow_redirects=False,
    ).status_code == 303  # Pod C contacts too

    login(client, "silico_pod_b")
    pages = {
        "/": client.get("/"),
        "/imports": client.get("/imports"),
        f"/imports/{job_id}": client.get(f"/imports/{job_id}"),
        "/pool": client.get("/pool"),
        "/pool/results (.NET)": client.get("/pool/results", params={"skill": ".NET"}),
        "/pool/results (Go)": client.get("/pool/results", params={"skill": "Go"}),
        "/candidates/<collision>": client.get(f"/candidates/{cid}"),
    }
    for where, response in pages.items():
        assert response.status_code == 200, (where, response.status_code)
        content = main_of(text_of(response)) if "<main>" in response.text else text_of(response)
        # Whole words, so "your pod can" is fine and "Pod C", "pod-c" or "pod c" are not.
        leak = OTHER_PODS_FROM_POD_B.search(content)
        assert not leak, f"{where} shows {leak.group(0)!r} to Pod B"
