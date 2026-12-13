"""Acceptance tests for SPEC-01, import side: API, parsers, worker, dedupe, roles (row 01).

AC-01-01…09, 11, 16, 17 (DB side), 19 (DB side), 20, 21, 22. The pages are in test_shared_pool_web.py.

Written before any row 01 code (C-01-001), so every test here fails first, on a missing route,
table, role or module. Each test name carries the keyword its card's done-check selects with
`pytest -k`: parser (006), import_api (005), outbox / two_workers / retry (004),
import_counts / reimport / two_candidates / restricted / email_changer / failed / no_pii (007),
worker_role / sources_rls / migration (003).

Interfaces these tests pin (decided here, so a card may propose a change):
- parsers: app.adapters.inbound.boards.parse_board(board, data: bytes) -> list[dict], raising
  boards.BoardFileError with .code; each row has the keys row_no (1-based), raw, name, email,
  phone, skills (list), years (int or None), cv_text, external_ref;
- worker: app.worker.run_once(handlers=None) -> int (see conftest.run_worker);
- outbox: status pending / done / dead, attempts counted at claim, last_error = the exception's
  class name, idempotency_key = "import:<job_id>".

Tests that run the worker or count exactly use `fresh_db`: the worker handles every queued job,
including leftovers from earlier tests.
"""

import io
import json
import os
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import jwt
import psycopg
import pytest
from psycopg import errors

import pii_scan
from conftest import (
    COOKIE,
    FIXTURES,
    RESTRICTED_NAME,
    admin_dsn,
    changer_emails,
    import_fixtures,
    job_row,
    l9_probe_csv,
    l9_record,
    login,
    make_due,
    make_people,
    review_rows,
    run_worker,
    set_persona,
    topdev_csv,
    upload,
    upload_ok,
)

CORE = Path(__file__).resolve().parent.parent / "app" / "core"
ITVIEC_JSON = FIXTURES / "itviec_export.json"
ITVIEC_ZIP = FIXTURES / "itviec_export.zip"
TOPDEV_CSV = FIXTURES / "topdev_export.csv"
LINKEDIN_CSV = FIXTURES / "linkedin_export.csv"


def scalar(conn, query, *args):
    return conn.execute(query, args).fetchone()[0]


def candidate_snapshot(conn, candidate_id):
    """The whole candidate row plus how many sources it has: equal before and after = unchanged."""
    return conn.execute(
        "select to_jsonb(c), (select count(*) from candidate_sources s where s.candidate_id = c.id) "
        "from candidates c where c.id = %s",
        (candidate_id,),
    ).fetchone()


def zip_of(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


# What Finder puts in a ZIP next to the real file: an AppleDouble resource fork (not JSON) named ._<file>.
FINDER_FORK = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02 not json"
FINDER_ZIP_MEMBERS = {"export.json": None, "__MACOSX/._export.json": FINDER_FORK, "__MACOSX/": b"", ".DS_Store": b"\x00\x00"}


# Files the parsers must refuse: (id, board, filename, content, the code the job fails with) --------
# Content is a function so the 21 MB zip bomb is only built by the test that needs it.
BAD_FILES = [
    ("itviec_not_json", "itviec", "x.json", lambda: b"{this is not json", "file_unreadable"),
    ("itviec_wrong_shape", "itviec", "x.json", lambda: b'{"hello": 1}', "wrong_board_format"),
    ("itviec_zip_garbage", "itviec", "x.zip", lambda: b"PK\x03\x04 this is not a zip", "file_unreadable"),
    # 21 MB of spaces compresses to about 21 KB: small upload, over the 20 MB uncompressed cap.
    ("itviec_zip_bomb", "itviec", "x.zip", lambda: zip_of({"export.json": b" " * (21 * 1024 * 1024)}), "file_unreadable"),
    # Two .json files: we refuse rather than guess which one is the export (never silently read just the first).
    ("itviec_zip_two_json_files", "itviec", "x.zip",
     lambda: zip_of({"export.json": ITVIEC_JSON.read_bytes(), "older_export.json": ITVIEC_JSON.read_bytes()}), "multiple_files"),
    ("itviec_zip_two_json_files_and_finder_metadata", "itviec", "x.zip",
     lambda: zip_of({"export.json": ITVIEC_JSON.read_bytes(), "older_export.json": ITVIEC_JSON.read_bytes(),
                     "__MACOSX/._export.json": FINDER_FORK}), "multiple_files"),
    ("itviec_zip_only_finder_metadata", "itviec", "x.zip",
     lambda: zip_of({"__MACOSX/._export.json": FINDER_FORK, "._other.json": FINDER_FORK}), "wrong_board_format"),
    ("itviec_zip_no_json_file", "itviec", "x.zip", lambda: zip_of({"README.txt": b"nothing here"}), "wrong_board_format"),
    ("topdev_not_utf8", "topdev", "x.csv", lambda: b"\xff\xfe\x00\x00 binary", "file_unreadable"),
    ("linkedin_gets_topdev", "linkedin", "x.csv", lambda: TOPDEV_CSV.read_bytes(), "wrong_board_format"),
    ("topdev_gets_linkedin", "topdev", "x.csv", lambda: LINKEDIN_CSV.read_bytes(), "wrong_board_format"),
    ("topdev_gets_itviec_json", "topdev", "x.csv", lambda: ITVIEC_JSON.read_bytes(), "wrong_board_format"),
]
BAD_FILE_PARAMS = [pytest.param(b, f, c, code, id=i) for i, b, f, c, code in BAD_FILES]

ROW_KEYS = {"row_no", "raw", "name", "email", "phone", "skills", "years", "cv_text", "external_ref"}


# ---------------------------------------------------------------------------------------------
# Parsers (C-01-006): AC-01-04 and AC-01-07, the parse side. No database.
# ---------------------------------------------------------------------------------------------


def parse(board, data):
    from app.adapters.inbound import boards

    return boards.parse_board(board, data)


def check_row(row, n, expected):
    assert set(row) == ROW_KEYS
    assert row["row_no"] == n
    for key, value in expected.items():
        if key in ("email", "phone"):
            assert (row[key] or None) == (value or None), key  # an empty cell may be "" or None
        else:
            assert row[key] == value, key


def test_parser_itviec_json_rows():
    candidates = json.loads(ITVIEC_JSON.read_bytes())["candidates"]
    rows = parse("itviec", ITVIEC_JSON.read_bytes())
    assert len(rows) == len(candidates) == 23
    for n, (row, c) in enumerate(zip(rows, candidates), start=1):
        check_row(row, n, {
            "raw": c, "name": c["ho_ten"], "email": c["email"], "phone": c["so_dien_thoai"],
            "skills": c["ky_nang"], "years": c["kinh_nghiem_nam"], "cv_text": c["cv_text"],
            "external_ref": c["itviec_id"],
        })


def test_parser_itviec_zip_rows_equal_the_json_rows():
    """AC-01-04, parse side: a ZIP holding the JSON gives the same rows; other files in it (a README) are ignored."""
    assert ITVIEC_ZIP.exists(), "fixtures/itviec_export.zip is written by scripts/make_fixtures.py (C-01-006)"
    from_json = parse("itviec", ITVIEC_JSON.read_bytes())
    assert parse("itviec", ITVIEC_ZIP.read_bytes()) == from_json
    with_decoy = zip_of({"README.txt": b"not the export", "export.json": ITVIEC_JSON.read_bytes()})
    assert parse("itviec", with_decoy) == from_json


def test_parser_finder_zip_with_macos_metadata_gives_the_same_rows():
    """A ZIP made by Finder holds __MACOSX/._export.json next to the real file. That is not a second export."""
    from_json = parse("itviec", ITVIEC_JSON.read_bytes())
    finder_zip = zip_of({**FINDER_ZIP_MEMBERS, "export.json": ITVIEC_JSON.read_bytes()})
    assert parse("itviec", finder_zip) == from_json
    nested = zip_of({"Export/export.json": ITVIEC_JSON.read_bytes(), "Export/._export.json": FINDER_FORK,
                     "__MACOSX/Export/._export.json": FINDER_FORK})
    assert parse("itviec", nested) == from_json


def test_parser_a_second_real_json_in_a_finder_zip_is_still_multiple_files():
    from app.adapters.inbound import boards

    two_real = zip_of({**FINDER_ZIP_MEMBERS, "export.json": ITVIEC_JSON.read_bytes(), "older.json": ITVIEC_JSON.read_bytes()})
    with pytest.raises(boards.BoardFileError) as refused:
        boards.parse_board("itviec", two_real)
    assert refused.value.code == "multiple_files"


def test_parser_topdev_rows():
    import csv

    source = list(csv.DictReader(io.StringIO(TOPDEV_CSV.read_text(encoding="utf-8"))))
    rows = parse("topdev", TOPDEV_CSV.read_bytes())
    assert len(rows) == len(source) == 21
    for n, (row, c) in enumerate(zip(rows, source), start=1):
        check_row(row, n, {
            "raw": c, "name": c["full_name"], "email": c["email"], "phone": c["phone"],
            "skills": [s for s in c["skills"].split(";") if s], "years": int(c["years_experience"]),
            "cv_text": c["cv_text"], "external_ref": c["topdev_id"],
        })


def test_parser_linkedin_rows():
    import csv

    source = list(csv.DictReader(io.StringIO(LINKEDIN_CSV.read_text(encoding="utf-8"))))
    rows = parse("linkedin", LINKEDIN_CSV.read_bytes())
    assert len(rows) == len(source) == 21
    for n, (row, c) in enumerate(zip(rows, source), start=1):
        check_row(row, n, {
            "raw": c, "name": f'{c["First Name"]} {c["Last Name"]}'.strip(),
            "email": c["Email Address"], "phone": c["Phone Number"],
            "skills": [s.strip() for s in c["Skills"].split(",") if s.strip()], "years": None,
            "cv_text": c["Summary"], "external_ref": c["Profile URL"],
        })


def test_parser_zip_fixture_is_inside_both_size_limits():
    """The clinic uploads the ZIP as it comes: it must pass the 10 MB upload cap, and unpack under the 20 MB zip cap."""
    with zipfile.ZipFile(ITVIEC_ZIP) as z:
        unpacked = sum(m.file_size for m in z.infolist())
    assert ITVIEC_ZIP.stat().st_size < 10 * 1024 * 1024
    assert unpacked < 20 * 1024 * 1024


@pytest.mark.parametrize("board, filename, content, code", BAD_FILE_PARAMS)
def test_parser_refuses_unreadable_or_wrong_board_files(board, filename, content, code):
    from app.adapters.inbound import boards

    with pytest.raises(boards.BoardFileError) as refused:
        boards.parse_board(board, content())
    assert refused.value.code == code


# ---------------------------------------------------------------------------------------------
# Import API (C-01-005): AC-01-01, AC-01-02, and AC-01-15 (job 404)
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("rows", [60, 150])
def test_import_api_returns_202_at_once_and_parses_nothing(client, admin_conn, rows):
    """AC-01-01: the 60-row file (">25 CVs gives 504" is fixed) and a 150-row file."""
    login(client, "cb_recruiter")
    candidates_before = scalar(admin_conn, "select count(*) from candidates")
    key = str(uuid.uuid4())

    started = time.perf_counter()
    r = upload(client, "topdev", topdev_csv(make_people(rows)), f"{rows}_rows.csv", key=key)
    elapsed = time.perf_counter() - started

    assert r.status_code == 202, r.text
    assert elapsed < 1.2, f"202 took {elapsed:.2f} s"
    body = r.json()
    assert body["status"] == "queued"
    job_id = body["job_id"]
    assert client.get(body["status_url"]).json()["job_id"] == job_id

    assert job_row(admin_conn, job_id)["status"] == "queued"
    assert scalar(admin_conn, "select count(*) from import_rows where job_id = %s", job_id) == 0
    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before


def test_import_api_repeat_key_same_file_is_the_same_job(client, admin_conn):
    login(client, "cb_recruiter")
    key, content = str(uuid.uuid4()), topdev_csv(make_people(3))
    first = upload(client, "topdev", content, "a.csv", key=key)
    second = upload(client, "topdev", content, "a.csv", key=key)
    assert first.status_code == second.status_code == 202
    job_id = first.json()["job_id"]
    assert second.json()["job_id"] == job_id
    assert scalar(admin_conn, "select count(*) from import_jobs where idempotency_key = %s", key) == 1
    assert scalar(admin_conn, "select count(*) from outbox where idempotency_key = %s", f"import:{job_id}") == 1


def test_import_api_repeat_key_different_file_is_409_and_stores_nothing(client, admin_conn):
    login(client, "cb_recruiter")
    key = str(uuid.uuid4())
    job_id = upload_ok(client, "topdev", topdev_csv(make_people(3)), "a.csv", key=key)
    again = upload(client, "topdev", topdev_csv(make_people(3)), "b.csv", key=key)
    assert again.status_code == 409
    assert scalar(admin_conn, "select count(*) from import_jobs where idempotency_key = %s", key) == 1
    assert scalar(admin_conn, "select count(*) from outbox where idempotency_key = %s", f"import:{job_id}") == 1


def test_import_api_same_key_in_another_tenant_is_a_different_job(client):
    """The key is unique per tenant: a Silico upload must never get Carbon Bank's job back."""
    key, content = str(uuid.uuid4()), topdev_csv(make_people(2))
    login(client, "cb_recruiter")
    cb_job = upload_ok(client, "topdev", content, "a.csv", key=key)
    login(client, "silico_pod_a")
    silico_job = upload_ok(client, "topdev", content, "a.csv", key=key)
    assert silico_job != cb_job


def test_import_api_rejects_a_missing_key_with_400(client, admin_conn):
    login(client, "cb_recruiter")
    jobs_before = scalar(admin_conn, "select count(*) from import_jobs")
    assert upload(client, "topdev", topdev_csv(make_people(1)), "a.csv", key=None).status_code == 400
    assert scalar(admin_conn, "select count(*) from import_jobs") == jobs_before


@pytest.mark.parametrize(
    "board, content, status",
    [
        ("monster", topdev_csv(make_people(1)), 422),   # not one of itviec, topdev, linkedin
        ("topdev", b"", 422),                           # empty file
        ("topdev", b"x" * (10 * 1024 * 1024 + 1), 413),  # over 10 MB
    ],
    ids=["bad_board", "empty_file", "over_10mb"],
)
def test_import_api_rejects_bad_requests_and_stores_nothing(client, admin_conn, board, content, status):
    login(client, "cb_recruiter")
    jobs_before = scalar(admin_conn, "select count(*) from import_jobs")
    assert upload(client, board, content, "a.csv").status_code == status
    assert scalar(admin_conn, "select count(*) from import_jobs") == jobs_before


def test_import_api_requires_a_persona(client):
    client.cookies.clear()
    assert upload(client, "topdev", topdev_csv(make_people(1)), "a.csv").status_code == 401
    assert client.get(f"/v1/imports/{uuid.uuid4()}").status_code == 401


def test_import_api_job_of_another_tenant_or_unknown_is_404(client):
    """AC-01-15 (API part)."""
    login(client, "cb_recruiter")
    job_id = upload_ok(client, "topdev", topdev_csv(make_people(1)), "a.csv")
    body = client.get(f"/v1/imports/{job_id}").json()
    assert body.items() >= {
        "job_id": job_id, "board": "topdev", "status": "queued", "rows": 0, "created": 0, "merged": 0,
        "needs_review": 0, "error_code": None,
    }.items()
    login(client, "silico_pod_a")
    assert client.get(f"/v1/imports/{job_id}").status_code == 404
    assert client.get(f"/v1/imports/{uuid.uuid4()}").status_code == 404


# ---------------------------------------------------------------------------------------------
# The import itself (C-01-007): AC-01-03 … AC-01-07, 11, 17, 19, 21
# ---------------------------------------------------------------------------------------------


def visible_candidates(app_conn, tenant, pod, role):
    with app_conn.transaction():
        set_persona(app_conn, tenant, pod, role)
        return app_conn.execute("select count(*) from candidates").fetchone()[0]


def test_import_counts_three_exports_in_order(fresh_db, client, admin_conn, app_conn):
    """AC-01-03: 65 rows into the seeded Carbon Bank pool."""
    login(client, "cb_recruiter")
    jobs = import_fixtures(client)

    got = []
    for job_id in jobs:
        body = client.get(f"/v1/imports/{job_id}").json()
        assert body["status"] == "done", body
        got.append((body["rows"], body["created"], body["merged"], body["needs_review"]))
    assert got == [(23, 20, 3, 0), (21, 12, 8, 1), (21, 10, 10, 1)]  # ITviec, TopDev, LinkedIn

    totals = admin_conn.execute(
        "select sum(created), sum(merged), sum(needs_review), sum(held_for_hr) from import_jobs"
    ).fetchone()
    assert totals == (42, 21, 2, 0)
    assert visible_candidates(app_conn, "carbon_bank", "cb-ta", "recruiter") == 57
    assert visible_candidates(app_conn, "carbon_bank", "cb-ta", "hr_exec") == 58  # + the exec_band_L9 candidate

    assert scalar(admin_conn, "select count(*) from (select 1 from candidates where email_norm is not null "
                              "group by tenant_id, email_norm having count(*) > 1) d") == 0
    assert scalar(admin_conn, "select count(*) from (select 1 from candidates where phone_norm is not null "
                              "group by tenant_id, phone_norm having count(*) > 1) d") == 0

    # Consent is never invented; a merge never overwrites the seeded consent.
    assert scalar(admin_conn, "select count(*) from candidates where tenant_id = 'carbon_bank' "
                              "and consent_source = 'board_export_unverified' and consent_at is null") == 42
    assert scalar(admin_conn, "select count(*) from candidates where tenant_id = 'carbon_bank' "
                              "and consent_at is not null") == 16  # the 15 seeded + the L9 candidate

    # The two malformed fixture rows (no name, no email, no phone) wait for review; the batch went on.
    reasons = [r for job in jobs for status, r in review_rows(admin_conn, job) if status == "needs_review"]
    assert reasons == ["missing_name_and_contact", "missing_name_and_contact"]


def test_import_counts_itviec_archive_matches_the_json(fresh_db, client, admin_conn):
    """AC-01-04, end to end: the ZIP gives the same result as the JSON file."""
    login(client, "cb_recruiter")

    def itviec_result(filename, content):
        job_id = upload_ok(client, "itviec", content, filename, content_type="application/octet-stream")
        run_worker()
        job = job_row(admin_conn, job_id)
        emails = admin_conn.execute(
            "select email_norm from candidates where tenant_id = 'carbon_bank' order by email_norm"
        ).fetchall()
        return (job["status"], job["rows"], job["created"], job["merged"], job["needs_review"]), emails

    from_json = itviec_result("itviec_export.json", ITVIEC_JSON.read_bytes())
    assert from_json[0] == ("done", 23, 20, 3, 0)

    fresh_db()  # a second clean database for the ZIP run
    assert ITVIEC_ZIP.exists(), "fixtures/itviec_export.zip is written by scripts/make_fixtures.py (C-01-006)"
    assert itviec_result("itviec_export.zip", ITVIEC_ZIP.read_bytes()) == from_json


def test_import_counts_finder_zip_imports_like_the_json(fresh_db, client, admin_conn):
    """AC-01-04 for a ZIP made by macOS Finder: the __MACOSX/ metadata is not a second export, so the job is done."""
    login(client, "cb_recruiter")
    finder_zip = zip_of({**FINDER_ZIP_MEMBERS, "export.json": ITVIEC_JSON.read_bytes()})
    job_id = upload_ok(client, "itviec", finder_zip, "itviec_export.zip", content_type="application/zip")
    run_worker()
    job = job_row(admin_conn, job_id)
    assert (job["status"], job["error_code"], job["rows"], job["created"], job["merged"], job["needs_review"]) == (
        "done", None, 23, 20, 3, 0,
    )


def test_reimport_creates_nobody(fresh_db, client, admin_conn):
    """AC-01-05: the same three files again, under new keys."""
    login(client, "cb_recruiter")
    import_fixtures(client)
    cb_candidates = "select count(*) from candidates where tenant_id = 'carbon_bank'"  # admin_conn sees Silico too
    candidates_after_first = scalar(admin_conn, cb_candidates)

    for job_id in import_fixtures(client):
        body = client.get(f"/v1/imports/{job_id}").json()
        assert body["status"] == "done" and body["created"] == 0, body
        assert body["merged"] + body["needs_review"] == body["rows"]
    assert scalar(admin_conn, cb_candidates) == candidates_after_first == 58


def test_import_two_candidates_match_and_nameless_row_go_to_review(fresh_db, client, admin_conn):
    """AC-01-06: email of one person + phone of another is never auto-merged; a row with no name is not created."""
    (a_id, a_email, _), (b_id, _, b_phone) = admin_conn.execute(
        "select id, email, phone from candidates where tenant_id = 'carbon_bank' "
        "and confidentiality_tier = 'standard' order by email_norm limit 2"
    ).fetchall()
    people = [
        {"name": "Probe Two Match", "email": a_email, "phone": b_phone},                 # matches A and B
        {"name": "", "email": "test.nameless@example.vn", "phone": ""},                  # contact, no name, no match
        *make_people(1),                                                                   # the batch goes on
    ]
    before = [candidate_snapshot(admin_conn, i) for i in (a_id, b_id)]
    candidates_before = scalar(admin_conn, "select count(*) from candidates")

    login(client, "cb_recruiter")
    job_id = upload_ok(client, "topdev", topdev_csv(people), "planted.csv")
    run_worker()

    assert review_rows(admin_conn, job_id) == [
        ("needs_review", "matches_two_candidates"),
        ("needs_review", "missing_name"),
        ("imported", None),
    ]
    job = job_row(admin_conn, job_id)
    assert (job["status"], job["created"], job["merged"], job["needs_review"]) == ("done", 1, 0, 2)
    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before + 1
    assert [candidate_snapshot(admin_conn, i) for i in (a_id, b_id)] == before, "neither person may change"
    assert scalar(admin_conn, "select count(*) from candidates where email_norm = 'test.nameless@example.vn'") == 0


@pytest.mark.parametrize("board, filename, content, code", BAD_FILE_PARAMS)
def test_import_failed_job_for_unreadable_or_wrong_board_file(fresh_db, client, admin_conn, board, filename, content, code):
    """AC-01-07: the job fails with a code, nothing is imported, import_failed is emitted."""
    login(client, "cb_recruiter")
    counts = "select (select count(*) from candidates), (select count(*) from candidate_sources)"
    before = admin_conn.execute(counts).fetchone()

    job_id = upload_ok(client, board, content(), filename, content_type="application/octet-stream")
    run_worker()

    job = job_row(admin_conn, job_id)
    assert (job["status"], job["error_code"]) == ("failed", code)
    assert client.get(f"/v1/imports/{job_id}").json()["error_code"] == code
    assert admin_conn.execute(counts).fetchone() == before
    assert scalar(admin_conn, "select count(*) from import_rows where job_id = %s", job_id) == 0
    failed = admin_conn.execute(
        "select properties from events where event_name = 'import_failed' and properties->>'job_id' = %s", (job_id,)
    ).fetchall()
    assert [p for (p,) in failed] == [{"job_id": job_id, "reason": code}]


def test_import_counts_events_and_payloads_carry_ids_and_counts_only(fresh_db, client, admin_conn):
    """AC-01-11 (import part)."""
    from app.core.events import check_event

    login(client, "cb_recruiter")
    jobs = import_fixtures(client)

    started = admin_conn.execute("select properties from events where event_name = 'import_started' order by id").fetchall()
    assert [p["job_id"] for (p,) in started] == jobs
    assert [p["board"] for (p,) in started] == ["itviec", "topdev", "linkedin"]

    completed = admin_conn.execute("select properties from events where event_name = 'import_completed' order by id").fetchall()
    assert len(completed) == 3
    for (props,), job_id in zip(completed, jobs):
        job = job_row(admin_conn, job_id)
        assert props["job_id"] == job_id
        assert {k: props[k] for k in ("rows", "created", "merged", "needs_review")} == {
            k: job[k] for k in ("rows", "created", "merged", "needs_review")
        }
        assert props["duration_sec"] >= 0

    # Every stored event passes the allowlist again (nothing was written around emit()).
    for name, trigger, props in admin_conn.execute("select event_name, ui_trigger, properties from events"):
        check_event(name, trigger, props)

    payloads = admin_conn.execute("select payload from outbox where kind = 'import.parse'").fetchall()
    assert sorted(p["job_id"] for (p,) in payloads) == sorted(jobs)
    assert all(set(p) == {"job_id"} for (p,) in payloads)


def test_no_pii_in_worker_output(fresh_db, client, admin_conn, capsys):
    """AC-01-11: what the worker prints for imported jobs holds no imported name, email or phone."""
    login(client, "cb_recruiter")
    import_fixtures(client)
    printed = capsys.readouterr()
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        pii = pii_scan.current_pii(conn)
    assert len(pii) > 500  # the scan really has the imported people in it
    assert [v for v in pii if v in printed.out + printed.err] == []


# A worker process that dies for real (os._exit: no rollback, no cleanup, the connection just drops) on the 3rd row.
DIES_ON_THE_THIRD_ROW = """
import os
from app.core import pool

real, seen = pool.import_row, []
def dying(*args, **kwargs):
    seen.append(1)
    if len(seen) == 3:
        os._exit(1)
    return real(*args, **kwargs)
pool.import_row = dying

from app import worker
worker.run_once()
"""


def test_import_running_job_survives_a_worker_that_dies_mid_job_and_the_retry_finishes_it(fresh_db, client, admin_conn):
    """C-01-007b: `running` is committed on its own before the import, the import stays all-or-nothing.
    A worker killed on the 3rd row leaves the job `running` (not `queued`) with no half import; the outbox retry
    then runs the whole job."""
    login(client, "cb_recruiter")
    job_id = upload_ok(client, "topdev", topdev_csv(make_people(6)), "six.csv")
    candidates_before = scalar(admin_conn, "select count(*) from candidates")

    died = subprocess.run([sys.executable, "-c", DIES_ON_THE_THIRD_ROW], cwd=CORE.parent.parent, capture_output=True, timeout=60)
    assert died.returncode == 1, died.stderr.decode()[-500:]

    assert job_row(admin_conn, job_id)["status"] == "running"
    assert client.get(f"/v1/imports/{job_id}").json()["status"] == "running"
    assert scalar(admin_conn, "select count(*) from import_rows where job_id = %s", job_id) == 0, "all or nothing"
    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before
    status, attempts, _, wait = outbox_state(admin_conn, job_id)
    assert (status, attempts) == ("pending", 1) and wait > timedelta(0), "claimed, not finished, waiting to retry"

    assert make_due(), "the retry was waiting for its backoff"
    assert run_worker() == 1
    job = job_row(admin_conn, job_id)
    assert (job["status"], job["rows"], job["created"], job["merged"]) == ("done", 6, 6, 0)
    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before + 6
    assert outbox_state(admin_conn, job_id)[:2] == ("done", 2)


def test_import_job_is_failed_with_retries_exhausted_after_three_crashes(fresh_db, client, admin_conn, monkeypatch):
    """The job is `running` after the first try; when the outbox gives up, on_dead ends it as failed."""
    from app.core import pool

    def broken(*args, **kwargs):
        raise RuntimeError("test.leak@example.vn")  # a message with a contact in it: it must never be stored

    monkeypatch.setattr(pool, "import_row", broken)
    login(client, "cb_recruiter")
    job_id = upload_ok(client, "topdev", topdev_csv(make_people(2)), "two.csv")

    run_worker(skip_backoff=True)

    job = job_row(admin_conn, job_id)
    assert (job["status"], job["error_code"], job["file_bytes"]) == ("failed", "retries_exhausted", None)
    assert outbox_state(admin_conn, job_id)[:3] == ("dead", 3, "RuntimeError")
    failed = admin_conn.execute(
        "select properties from events where event_name = 'import_failed' and properties->>'job_id' = %s", (job_id,)
    ).fetchall()
    assert [p for (p,) in failed] == [{"job_id": job_id, "reason": "retries_exhausted"}]


def test_import_counts_when_a_pair_of_workers_share_the_queue(fresh_db, client, admin_conn):
    """AC-01-08 with the real import: five 12-row jobs, two workers, no duplicate people."""
    login(client, "cb_recruiter")
    jobs = [upload_ok(client, "topdev", topdev_csv(make_people(12)), f"batch{i}.csv") for i in range(5)]
    candidates_before = scalar(admin_conn, "select count(*) from candidates")

    with ThreadPoolExecutor(max_workers=2) as pool:
        handled = [f.result() for f in [pool.submit(run_worker), pool.submit(run_worker)]]

    assert sum(handled) == 5
    for job_id in jobs:
        job = job_row(admin_conn, job_id)
        assert (job["status"], job["rows"], job["created"]) == ("done", 12, 12)
        assert scalar(admin_conn, "select count(*) from import_rows where job_id = %s", job_id) == 12
    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before + 60
    assert scalar(admin_conn, "select count(*) from events where event_name = 'import_completed'") == 5


def test_restricted_match_by_a_recruiter_is_held_for_hr_and_changes_nothing(fresh_db, client, admin_conn):
    """AC-01-17, DB side."""
    l9_id, l9_email, _ = l9_record(admin_conn)
    before = candidate_snapshot(admin_conn, l9_id)
    candidates_before = scalar(admin_conn, "select count(*) from candidates")

    login(client, "cb_recruiter")
    job_id = upload_ok(client, "topdev", l9_probe_csv(l9_email), "probe.csv")
    run_worker()

    job = job_row(admin_conn, job_id)
    assert (job["status"], job["rows"], job["created"], job["merged"], job["needs_review"], job["held_for_hr"]) == (
        "done", 2, 1, 0, 0, 1,
    )
    assert review_rows(admin_conn, job_id) == [("needs_review", "restricted_match"), ("imported", None)]
    assert candidate_snapshot(admin_conn, l9_id) == before
    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before + 1  # only the ordinary person
    assert scalar(admin_conn, "select count(*) from candidates where full_name = %s", RESTRICTED_NAME) == 0


def test_restricted_match_by_the_hr_exec_merges_into_the_record(fresh_db, client, admin_conn):
    """AC-01-17: the same file from the HR exec, who may see the L9 record, merges normally."""
    l9_id, l9_email, _ = l9_record(admin_conn)
    sources_before = scalar(admin_conn, "select count(*) from candidate_sources where candidate_id = %s", l9_id)
    candidates_before = scalar(admin_conn, "select count(*) from candidates")

    login(client, "cb_hr_exec")
    job_id = upload_ok(client, "topdev", topdev_csv([{"name": RESTRICTED_NAME, "email": l9_email.upper(), "phone": ""}]), "probe.csv")
    run_worker()

    job = job_row(admin_conn, job_id)
    assert (job["created"], job["merged"], job["needs_review"], job["held_for_hr"]) == (0, 1, 0, 0)
    assert review_rows(admin_conn, job_id) == [("merged", None)]
    assert scalar(admin_conn, "select candidate_id from import_rows where job_id = %s", job_id) == l9_id
    assert scalar(admin_conn, "select full_name from candidates where id = %s", l9_id) == RESTRICTED_NAME  # newest wins
    assert scalar(admin_conn, "select count(*) from candidate_sources where candidate_id = %s", l9_id) == sources_before + 1
    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before


def test_email_changer_is_one_candidate_with_three_sources(fresh_db, client, admin_conn):
    """AC-01-19, DB side."""
    b, a = changer_emails()
    login(client, "cb_recruiter")
    import_fixtures(client)

    rows = admin_conn.execute("select id from candidates where email_norm = %s", (b.lower(),)).fetchall()
    assert len(rows) == 1, "one candidate, showing the newest email (B)"
    changer = rows[0][0]
    assert scalar(admin_conn, "select count(*) from candidates where email_norm = %s", a.lower()) == 0

    sources = dict(admin_conn.execute(
        "select board, email from candidate_sources where candidate_id = %s", (changer,)
    ).fetchall())
    assert sources == {"itviec": a, "topdev": b, "linkedin": a}, "each board's email exactly as it gave it"

    # Old email A points to the changer, a phone points to someone else: never auto-merged.
    other_phone = scalar(admin_conn, "select phone from candidates where tenant_id = 'carbon_bank' "
                                     "and id <> %s and phone is not null order by email_norm limit 1", changer)
    before = candidate_snapshot(admin_conn, changer)
    job_id = upload_ok(client, "topdev", topdev_csv([{"name": "Probe Mixed Up", "email": a, "phone": other_phone}]), "mixed.csv")
    run_worker()
    assert review_rows(admin_conn, job_id) == [("needs_review", "matches_two_candidates")]
    assert candidate_snapshot(admin_conn, changer) == before


@pytest.mark.parametrize("kind", ["email", "phone"])
def test_restricted_match_on_an_old_contact_of_the_l9_record(fresh_db, client, admin_conn, kind):
    """AC-01-21: only an OLD contact (kept on candidate_sources, no longer on candidates) matches the L9 record."""
    l9_id, _, _ = l9_record(admin_conn)
    old = {"email": f"old.exec.{uuid.uuid4().hex[:8]}@example.vn", "phone": "0911999001"}
    admin_conn.execute(
        "insert into candidate_sources (tenant_id, candidate_id, board, email, phone, email_norm, phone_norm) "
        "values ('carbon_bank', %s, 'linkedin', %s, %s, %s, '+84911999001')",
        (l9_id, old["email"], old["phone"], old["email"]),
    )
    probe = {"name": "Probe Old Contact", "email": "", "phone": ""}
    probe[kind] = old[kind]
    before = candidate_snapshot(admin_conn, l9_id)
    sources_before = scalar(admin_conn, "select count(*) from candidate_sources")
    candidates_before = scalar(admin_conn, "select count(*) from candidates")

    login(client, "cb_recruiter")
    job_id = upload_ok(client, "topdev", topdev_csv([probe]), "old_contact.csv")
    run_worker()

    job = job_row(admin_conn, job_id)
    assert (job["created"], job["merged"], job["held_for_hr"]) == (0, 0, 1)
    assert review_rows(admin_conn, job_id) == [("needs_review", "restricted_match")]
    assert scalar(admin_conn, "select count(*) from candidates") == candidates_before, "no new candidate"
    assert scalar(admin_conn, "select count(*) from candidate_sources") == sources_before
    assert candidate_snapshot(admin_conn, l9_id) == before


# ---------------------------------------------------------------------------------------------
# Outbox and worker (C-01-004): AC-01-08, AC-01-09, AC-01-16
#
# These use stand-in handlers and put rows in the outbox directly, so they need neither the
# upload API (005) nor the parsers (006): card 004 has to be able to pass them on its own.
# ---------------------------------------------------------------------------------------------

LEAK = "test.leak@example.vn"  # stands in for a value psycopg puts in an error: Key (email_norm)=(...)


def enqueue_job(conn, tenant="carbon_bank") -> str:
    """Put one import.parse row in the outbox, as create_job does. Returns the job_id it points at."""
    job_id = str(uuid.uuid4())
    conn.execute(
        "insert into outbox (tenant_id, kind, idempotency_key, payload) values (%s, 'import.parse', %s, %s)",
        (tenant, f"import:{job_id}", json.dumps({"job_id": job_id})),
    )
    return job_id


def handlers_for(run_job, on_dead=None):
    """A stand-in for app.adapters.inbound.unified_import: the worker needs run_job and on_dead."""
    return {"import.parse": SimpleNamespace(run_job=run_job, on_dead=on_dead or (lambda conn, payload: None))}


def outbox_state(conn, job_id):
    """(status, attempts, last_error, time until it is due again) of the job's outbox row."""
    return conn.execute(
        "select status, attempts, last_error, next_try_at - now() from outbox where idempotency_key = %s",
        (f"import:{job_id}",),
    ).fetchone()


def test_two_workers_process_each_job_once(fresh_db, admin_conn):
    """AC-01-08: two worker loops over 5 queued rows. Each is handled once, by one of the two."""
    from app.core.events import emit

    jobs = [enqueue_job(admin_conn) for _ in range(5)]
    seen = []  # (thread, job_id)

    def slow_job(conn, payload):
        time.sleep(0.05)  # long enough that both workers really are busy at the same time
        seen.append((threading.current_thread().name, payload["job_id"]))
        emit(conn, "import_completed", "worker", {"job_id": payload["job_id"], "rows": 1})

    handlers = handlers_for(slow_job)
    with ThreadPoolExecutor(max_workers=2) as pool:
        handled = [f.result() for f in [pool.submit(run_worker, handlers), pool.submit(run_worker, handlers)]]

    assert sum(handled) == 5
    assert sorted(job for _, job in seen) == sorted(jobs), "each job exactly once"
    assert len({thread for thread, _ in seen}) == 2, "both workers took part"
    assert admin_conn.execute("select status, attempts from outbox").fetchall() == [("done", 1)] * 5
    assert scalar(admin_conn, "select count(*) from events where event_name = 'import_completed'") == 5


def test_retry_after_backoff_then_done(fresh_db, admin_conn, capsys):
    """AC-01-09: a handler that fails once is retried after the 1 s wait and then done."""
    from app import worker

    job_id = enqueue_job(admin_conn)
    calls = []

    def fails_once(conn, payload):
        calls.append(payload)
        if len(calls) == 1:
            raise RuntimeError(f"Key (email_norm)=({LEAK}) already exists")

    handlers = handlers_for(fails_once)
    assert worker.run_once(handlers) == 1
    status, attempts, last_error, wait = outbox_state(admin_conn, job_id)
    assert (status, attempts) == ("pending", 1)
    assert last_error == "RuntimeError", "only the exception's class name is kept, never its message"
    assert timedelta(0) < wait <= timedelta(seconds=1)
    assert worker.run_once(handlers) == 0, "not due yet: the worker must not retry at once"

    assert run_worker(handlers, skip_backoff=True) == 1
    assert outbox_state(admin_conn, job_id)[:2] == ("done", 2)
    assert calls == [{"job_id": job_id}] * 2

    printed = capsys.readouterr()
    assert LEAK not in printed.out + printed.err, "worker output must not repeat an exception message"
    assert scalar(admin_conn, "select count(*) from events where properties::text like %s", f"%{LEAK}%") == 0


def test_outbox_row_is_dead_after_three_failed_attempts(fresh_db, admin_conn):
    """AC-01-09: fail, wait 1 s, fail, wait 2 s, fail, dead. on_dead runs once."""
    from app import worker

    job_id = enqueue_job(admin_conn)
    calls, dead = [], []

    def always_fails(conn, payload):
        calls.append(payload)
        raise RuntimeError("boom")

    handlers = handlers_for(always_fails, on_dead=lambda conn, payload: dead.append(payload))
    waits = []
    for attempt in (1, 2, 3):
        assert worker.run_once(handlers) == 1
        status, attempts, last_error, wait = outbox_state(admin_conn, job_id)
        assert attempts == attempt
        if attempt < 3:
            assert status == "pending"
            waits.append(wait)
            make_due()
    assert (status, last_error) == ("dead", "RuntimeError")
    assert timedelta(0) < waits[0] <= timedelta(seconds=1)
    assert timedelta(seconds=1) < waits[1] <= timedelta(seconds=2)
    assert dead == [{"job_id": job_id}]

    assert run_worker(handlers, skip_backoff=True) == 0, "a dead row is never claimed again"
    assert len(calls) == 3


def test_outbox_row_claimed_after_a_crash_on_its_last_try_goes_dead_without_running(fresh_db, admin_conn):
    """A worker that died on attempt 3 counted it (the count is committed before the handler starts) but never recorded
    the failure. The next claim ends the row without running it, and without counting a try that never ran: attempts stays 3."""
    from app import worker

    job_id = enqueue_job(admin_conn)
    admin_conn.execute("update outbox set attempts = 3 where idempotency_key = %s", (f"import:{job_id}",))
    calls, dead = [], []
    handlers = handlers_for(lambda conn, payload: calls.append(payload), on_dead=lambda conn, payload: dead.append(payload))

    assert worker.run_once(handlers) == 1
    assert outbox_state(admin_conn, job_id)[:3] == ("dead", 3, "WorkerCrashed")
    assert calls == [] and dead == [{"job_id": job_id}]


def test_outbox_row_of_a_kind_with_no_handler_is_left_alone(fresh_db, admin_conn):
    """A job queued before its handler exists waits; it doesn't burn attempts or die."""
    from app import worker

    admin_conn.execute(
        "insert into outbox (tenant_id, kind, idempotency_key, payload) values ('carbon_bank', 'handoff.send', 'k1', '{}')"
    )
    assert worker.run_once(handlers_for(lambda conn, payload: None)) == 0
    assert admin_conn.execute("select status, attempts from outbox where idempotency_key = 'k1'").fetchone() == ("pending", 0)


class RowHeldByARival:
    """A second connection that takes the row's lock now and lets go after `seconds` (its own transaction)."""

    def __init__(self, outbox_id, seconds):
        self.conn = psycopg.connect(admin_dsn())
        self.released = threading.Event()
        self.conn.execute("select 1 from outbox where id = %s for update", (outbox_id,))
        self.timer = threading.Timer(seconds, self._release)
        self.timer.start()

    def _release(self):
        self.conn.commit()
        self.released.set()

    def finish(self):
        self.timer.join()
        self.conn.close()


def test_outbox_lock_timeout_at_the_count_step_leaves_the_row_pending_and_uses_no_attempt(fresh_db, admin_conn, monkeypatch):
    """FIX-02 guard. The worker waits at most 2 s for the row. A rival holds it for 3 s: the worker gives up while the
    rival still has it, leaves the row pending (not a failure: no last_error), and attempts is unchanged. A later
    pass, once the rival has let go, runs the job once."""
    from app import worker
    from app.core import outbox

    job_id = enqueue_job(admin_conn)
    real, rival, ran = outbox.begin_attempt, [], []

    def held_by_a_rival(conn, outbox_id):
        if not rival:
            rival.append(RowHeldByARival(outbox_id, 3))
        return real(conn, outbox_id)

    monkeypatch.setattr(outbox, "begin_attempt", held_by_a_rival)
    handlers = handlers_for(lambda conn, payload: ran.append(payload["job_id"]))
    started = time.perf_counter()
    try:
        assert worker.run_once(handlers) == 1
        waited = time.perf_counter() - started
        gave_up_while_held = not rival[0].released.is_set()
        state = outbox_state(admin_conn, job_id)
    finally:
        rival[0].finish()

    assert gave_up_while_held and waited >= 1.9, "the worker should give up after about 2 s, not wait for the rival's 3 s"
    assert state[:3] == ("pending", 0, None), "pending, no attempt used, and no failure recorded"
    assert ran == []

    make_due()  # the 1 s lease has most likely passed already; this just makes sure
    assert run_worker(handlers) == 1
    assert ran == [job_id]
    assert outbox_state(admin_conn, job_id)[:3] == ("done", 1, None)


def test_outbox_lock_timeout_at_the_work_lock_gives_the_attempt_back(fresh_db, admin_conn, monkeypatch):
    """FIX-02 guard, second place: the count went through, then the work lock times out (a rival holds the row for 3 s).
    The handler never ran, so the attempt is given back: attempts is 0 again and the row is pending, not failed."""
    from app import worker
    from app.core import outbox

    job_id = enqueue_job(admin_conn)
    real, rival, ran = outbox.lock, [], []

    def held_by_a_rival(conn, outbox_id):
        if not rival:
            rival.append(RowHeldByARival(outbox_id, 3))
        return real(conn, outbox_id)

    monkeypatch.setattr(outbox, "lock", held_by_a_rival)
    handlers = handlers_for(lambda conn, payload: ran.append(payload["job_id"]))
    try:
        assert worker.run_once(handlers) == 1
        state = outbox_state(admin_conn, job_id)
    finally:
        rival[0].finish()

    assert ran == [], "the handler must not run while the rival holds the row"
    assert state[:3] == ("pending", 0, None)

    make_due()
    assert run_worker(handlers) == 1
    assert ran == [job_id]
    assert outbox_state(admin_conn, job_id)[:3] == ("done", 1, None)


def test_outbox_row_finished_by_someone_else_before_the_count_uses_no_attempt(fresh_db, admin_conn, monkeypatch):
    """FIX-02 guard: a claim that finds the row no longer pending when it comes to count the try does nothing."""
    from app import worker
    from app.core import outbox

    job_id = enqueue_job(admin_conn)
    real, ran = outbox.begin_attempt, []

    def finished_meanwhile(conn, outbox_id):
        admin_conn.execute("update outbox set status = 'done' where id = %s", (outbox_id,))
        return real(conn, outbox_id)

    monkeypatch.setattr(outbox, "begin_attempt", finished_meanwhile)
    assert worker.run_once(handlers_for(lambda conn, payload: ran.append(payload))) == 1
    assert ran == []
    assert outbox_state(admin_conn, job_id)[:2] == ("done", 0)


def test_outbox_row_whose_lock_a_rival_claim_holds_for_a_moment_is_still_handled(fresh_db, admin_conn, monkeypatch):
    """FIX-02. Another worker's claim query can look at a row that was just claimed, find it no longer due, and still
    keep a lock on it until its own transaction ends (a moment). The worker that claimed the row must wait that moment
    out and do the work; it must not mistake the lock for 'someone else is working it', burn an attempt and walk away.
    The rival is played by a second connection that locks the row for 0.3 s just before the work lock is taken."""
    from app.core import outbox

    job_id = enqueue_job(admin_conn)
    rival = psycopg.connect(admin_dsn())  # a transaction of its own: its row lock lasts until it commits
    release = []
    real_lock = outbox.lock

    def lock_with_a_rival_in_the_way(conn, outbox_id):
        rival.execute("select 1 from outbox where id = %s for update", (outbox_id,))
        release.append(threading.Timer(0.3, rival.commit))
        release[0].start()
        return real_lock(conn, outbox_id)

    monkeypatch.setattr(outbox, "lock", lock_with_a_rival_in_the_way)
    ran = []
    try:
        claimed = run_worker(handlers_for(lambda conn, payload: ran.append(payload["job_id"])))
    finally:
        for timer in release:
            timer.join()
        rival.close()

    assert claimed == 1
    assert ran == [job_id], "the claimed row was skipped: the job never ran"
    assert outbox_state(admin_conn, job_id)[:2] == ("done", 1)


def test_outbox_row_still_being_worked_after_its_backoff_is_not_claimed_by_another_worker(fresh_db, admin_conn):
    """FIX-02 guard: the lock now waits, but the claim must still pass over a row someone is working. A job that runs
    longer than the 1 s backoff becomes due again while it runs; a second worker polling then must leave it alone."""
    job_id = enqueue_job(admin_conn)
    ran = []

    def slow_job(conn, payload):
        ran.append(payload["job_id"])
        time.sleep(1.5)

    handlers = handlers_for(slow_job)

    def late_worker():
        time.sleep(1.2)  # the row has been due again for 0.2 s by now
        return run_worker(handlers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(run_worker, handlers), pool.submit(late_worker)
        assert (first.result(), second.result()) == (1, 0)
    assert ran == [job_id]
    assert outbox_state(admin_conn, job_id)[:2] == ("done", 1)


def test_outbox_enqueue_is_idempotent_and_takes_the_tenant_from_the_session(fresh_db, app_conn):
    from app.core import outbox

    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-a", "recruiter")
        first = outbox.enqueue(app_conn, "import.parse", "import:abc", {"job_id": "abc"})
        again = outbox.enqueue(app_conn, "import.parse", "import:abc", {"job_id": "abc"})
        assert first is not None and again is None, "a repeated key adds nothing"
        assert scalar(app_conn, "select tenant_id from outbox where id = %s", first) == "silico"
    with pytest.raises((psycopg.errors.InsufficientPrivilege, psycopg.errors.NotNullViolation)):  # no tenant: refused
        outbox.enqueue(app_conn, "import.parse", "import:xyz", {})
    app_conn.rollback()


def test_outbox_rows_of_one_tenant_are_never_handled_in_another(fresh_db, admin_conn):
    """The worker connects once per tenant: a Silico handler call sees Silico's row only."""
    silico_job, cb_job = enqueue_job(admin_conn, "silico"), enqueue_job(admin_conn, "carbon_bank")
    seen = []

    def record(conn, payload):
        seen.append((scalar(conn, "select current_setting('app.tenant_id')"), payload["job_id"],
                     scalar(conn, "select count(*) from outbox")))

    run_worker(handlers_for(record))
    assert sorted(seen) == sorted([("silico", silico_job, 1), ("carbon_bank", cb_job, 1)])


def _core_module_has_no_tenant_names(module):
    """AC-01-16: the new core files exist and the no-branching scan really covers them."""
    from test_no_core_branching import find_tenant_names

    path = CORE / f"{module}.py"
    assert path.is_file(), f"app/core/{module}.py is missing"
    assert find_tenant_names(CORE) == []


def test_outbox_core_module_exists_and_has_no_tenant_names():
    _core_module_has_no_tenant_names("outbox")


def test_import_api_core_module_exists_and_has_no_tenant_names():
    _core_module_has_no_tenant_names("imports")


def test_import_counts_core_pool_module_exists_and_has_no_tenant_names():
    _core_module_has_no_tenant_names("pool")


# ---------------------------------------------------------------------------------------------
# The database (C-01-003): AC-01-20, AC-01-22, and the migration itself
# ---------------------------------------------------------------------------------------------

NEW_TABLES = ["import_jobs", "import_rows", "outbox"]


@pytest.mark.parametrize("table", NEW_TABLES)
def test_migration_new_tables_have_forced_rls_and_the_right_grants(admin_conn, table):
    assert admin_conn.execute(
        "select relrowsecurity, relforcerowsecurity from pg_class where relname = %s and relnamespace = 'public'::regnamespace",
        (table,),
    ).fetchone() == (True, True)
    privileges = {
        role: [admin_conn.execute("select has_table_privilege(%s, %s, %s)", (role, table, p)).fetchone()[0]
               for p in ("select", "insert", "update", "delete")]
        for role in ("pragmati_app", "pragmati_worker", "sim_role")
    }
    # 018: only the eraser deletes import rows (SPEC-14 AC-14-06); 040 (FIX-13): nor their import job, which cascades to them
    crud = [True, True, True, table not in ("import_rows", "import_jobs")]
    assert privileges == {"pragmati_app": crud, "pragmati_worker": crud, "sim_role": [False] * 4}


def test_migration_adds_consent_and_contact_columns_with_indexes(admin_conn):
    columns = {
        (t, c) for t, c in admin_conn.execute(
            "select table_name, column_name from information_schema.columns where table_schema = 'public'"
        )
    }
    assert ("candidates", "consent_source") in columns
    for column in ("email", "phone", "email_norm", "phone_norm"):
        assert ("candidate_sources", column) in columns
    indexes = " ".join(d for (d,) in admin_conn.execute(
        "select indexdef from pg_indexes where tablename = 'candidate_sources'"
    ))
    assert "(tenant_id, email_norm)" in indexes and "(tenant_id, phone_norm)" in indexes


def test_migration_seed_sources_carry_the_contacts_of_their_candidate(fresh_db, admin_conn):
    mismatched = scalar(
        admin_conn,
        "select count(*) from candidate_sources s join candidates c on c.id = s.candidate_id "
        "where s.board in ('seed', 'bench_erp') and (s.email is distinct from c.email "
        "or s.phone is distinct from c.phone or s.email_norm is distinct from c.email_norm "
        "or s.phone_norm is distinct from c.phone_norm)",
    )
    assert mismatched == 0
    assert scalar(admin_conn, "select count(*) from candidate_sources where board = 'seed' and email_norm is not null") == 16
    # Every seeded candidate says where its consent came from.
    assert scalar(admin_conn, "select count(*) from candidates where consent_at is not null and consent_source is null") == 0


def test_sources_rls_recruiter_cannot_read_the_l9_candidates_sources(admin_conn, app_conn):
    """AC-01-20."""
    l9_id, _, _ = l9_record(admin_conn)
    assert scalar(admin_conn, "select count(*) from candidate_sources where candidate_id = %s", l9_id) >= 1
    counts = {}
    for role in ("recruiter", "hr_exec"):
        with app_conn.transaction():
            set_persona(app_conn, "carbon_bank", "cb-ta", role)
            counts[role] = scalar(app_conn, "select count(*) from candidate_sources where candidate_id = %s", l9_id)
    assert counts["recruiter"] == 0
    assert counts["hr_exec"] >= 1


def test_worker_role_is_not_super_cannot_bypass_rls_and_owns_nothing(admin_conn):
    """AC-01-22."""
    assert admin_conn.execute(
        "select rolsuper, rolbypassrls, rolcanlogin from pg_roles where rolname = 'pragmati_worker'"
    ).fetchone() == (False, False, True)
    assert admin_conn.execute(
        "select tablename from pg_tables where schemaname = 'public' and tableowner = 'pragmati_worker'"
    ).fetchall() == []


def test_worker_role_system_means_nothing_for_the_web_app_role(admin_conn, app_conn, worker_conn):
    """AC-01-22: only the worker's DB role honours app.role = 'system'."""
    l9_id, _, _ = l9_record(admin_conn)
    for conn, expected in ((app_conn, 0), (worker_conn, 1)):
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "system")
            assert scalar(conn, "select count(*) from candidates where id = %s", l9_id) == expected
    # ...and the web app role sees ordinary candidates as a recruiter would, not more.
    with app_conn.transaction():
        set_persona(app_conn, "carbon_bank", "cb-ta", "system")
        assert scalar(app_conn, "select count(*) from candidates where confidentiality_tier <> 'standard'") == 0


@pytest.mark.parametrize("tenant, pod, other", [("carbon_bank", "cb-ta", "silico"), ("silico", "pod-a", "carbon_bank")])
def test_worker_role_never_sees_another_tenant(worker_conn, tenant, pod, other):
    """AC-01-22: one tenant per worker connection, in every table that has a tenant_id."""
    tables = ["branches", "candidates", "candidate_sources", "pod_notes", "submittals", "hires", "events", *NEW_TABLES]
    with worker_conn.transaction():
        set_persona(worker_conn, tenant, pod, "system")
        assert scalar(worker_conn, "select count(*) from candidates") > 0
        for table in tables:
            assert scalar(worker_conn, f"select count(*) from {table} where tenant_id = %s", other) == 0, table


@pytest.mark.parametrize("table", ["candidates", "candidate_sources", "outbox", "import_jobs", "import_rows"])
def test_worker_role_without_a_tenant_sees_nothing(worker_conn, table):
    assert scalar(worker_conn, f"select count(*) from {table}") == 0


@pytest.mark.parametrize("table", ["sim_peoplecore_workers", "sim_bench_engineers", "sim_settings"])
def test_worker_role_cannot_touch_simulator_tables(worker_conn, table):
    with pytest.raises(errors.InsufficientPrivilege):
        worker_conn.execute(f"select * from {table}")


def test_worker_role_web_requests_run_as_pragmati_app_and_the_worker_as_itself(worker_conn):
    from app import settings
    from app.db.session import tenant_tx
    from app.web.auth import Persona

    with tenant_tx(Persona("cb_recruiter", "carbon_bank", "cb-ta", "recruiter")) as conn:
        assert scalar(conn, "select current_user") == "pragmati_app"
    assert scalar(worker_conn, "select current_user") == "pragmati_worker"
    assert "user=pragmati_worker" in settings.worker_dsn()


def forged_system_token():
    """Signed with the real secret, but a role no persona has: the picker whitelist must refuse it."""
    now = int(time.time())
    claims = {"tenant_id": "carbon_bank", "pod_id": "cb-ta", "role": "system", "persona": "cb_recruiter",
              "iat": now, "exp": now + 3600}
    return jwt.encode(claims, os.environ["DEV_JWT_SECRET"], algorithm="HS256")


def test_worker_role_a_jwt_with_role_system_is_401(client):
    client.cookies.clear()
    client.cookies.set(COOKIE, forged_system_token())
    assert client.get("/imports").status_code == 401
    assert client.get(f"/v1/imports/{uuid.uuid4()}").status_code == 401
    assert upload(client, "topdev", topdev_csv(make_people(1)), "a.csv").status_code == 401
    assert client.get(f"/candidates/{uuid.uuid4()}").status_code == 401
