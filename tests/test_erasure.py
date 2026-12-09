"""SPEC-14: erasing one candidate (AC-14-02, 03, 04, 05, 07, 14).

The contract these tests pin for C-14-003…006 (SPEC-14 API contract, FR-14-02…09; PLAN-14):
- `DELETE /v1/candidates/{id}` (persona cookie): 200 {"erased": true, "erasure_id", "rows": {table: count}};
  401 signed out; 403 {"error": "not_allowed"}; 404 {"error": "not_found"}; 409 {"error": code, "message": text}.
- Page: `GET /candidates/{id}/erase` → the confirm page (`data-erase-confirm`); `POST /candidates/{id}/erase` → 200 with
  `data-erased` and `data-erasure-id`, or 409 with `data-erase-refused="<code>"`; the candidate page shows
  `data-erase-button` only to an erasing role. Not allowed → 403, not visible → 404, as the API.
- Core: `app.core.erasure.erase(tenant_id, candidate_id, *, trigger, actor_pod, actor_role) -> dict`
  ({"erasure_id", "rows"}), raises `erasure.Refused` (`.code`), `erasure.NotFound` or `erasure.Busy` (→ 409 "busy", C-14-004); it calls `events.emit`
  through the module (`from app.core import events`), which the pause in the race tests relies on.
- `erasure.IMPORT_KEEP_KEYS` / `erasure.IMPORT_PERSONAL_KEYS`: {board: set of raw keys} (FR-14-04, T-3).
- Persona `silico_delivery_lead` (tenant silico, pod "", role delivery_lead).
"""

import html
import json
import threading
import time
import uuid

import psycopg
import pytest

import pii_scan
from conftest import (FIXTURES, PERSONAS, add_candidates, admin_dsn, guest_dsn, guest_settings, job_row, login, make_link,
                      make_people, make_shortlist, new_cccd, open_requisition, run_worker, search, set_persona,
                      topdev_csv, upload_ok, worker_dsn)

PERSONAS = {**PERSONAS, "silico_delivery_lead": ("silico", "", "delivery_lead")}  # local: conftest gains it with C-14-006
DEMO_CSV = FIXTURES / "silico_topdev_demo.csv"
RESERVED_ERP = ("ERP-ENG-111", "ERP-ENG-136", "ERP-ENG-137")
MESSAGES = {
    "hire_exists": "Has a hire: personal data stays while the hire is open or done.",
    "bench_managed": "Managed by Bench ERP; erase there.",
    "screening_in_progress": "Screening in progress: try again in a minute.",
}


# Helpers --------------------------------------------------------------------------------------------------------------


def import_csv(client, persona: str, content: bytes, name: str = "export.csv") -> tuple[str, list[str]]:
    """Upload a TopDev CSV as persona, run the worker; (job id, candidate ids of its rows in file order)."""
    login(client, persona)
    job = upload_ok(client, "topdev", content, name)
    run_worker()
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        ids = [str(c) for (c,) in admin.execute(
            "select candidate_id from import_rows where job_id = %s order by row_no", (job,))]
    return job, ids


def erase_api(client, persona: str | None, candidate_id: str):
    if persona:
        login(client, persona)
    else:
        client.cookies.clear()
    return client.delete(f"/v1/candidates/{candidate_id}")


def events_snapshot(admin) -> list[tuple]:
    """T-2: every event as (id, name, trigger, context, properties, ts)."""
    return admin.execute("select id, event_name, ui_trigger, tenant_context::text, properties::text, ts "
                         "from events order by id").fetchall()


def rows_of(admin, candidate_id: str) -> dict[str, list]:
    """Every row any table holds about the candidate, for a row-by-row compare."""
    queries = {
        "candidates": "select * from candidates where id = %(c)s",
        "candidate_sources": "select * from candidate_sources where candidate_id = %(c)s order by id",
        "import_rows": "select * from import_rows where candidate_id = %(c)s order by id",
        "hires": "select * from hires where candidate_id = %(c)s order by id",
        "pod_notes": "select * from pod_notes where candidate_id = %(c)s order by id",
        "submittals": "select * from submittals where candidate_id = %(c)s order by id",
        "shortlist_items": "select * from shortlist_items where candidate_id = %(c)s order by id",
        "screening_results": "select * from screening_results where candidate_id = %(c)s order by id",
    }
    return {t: admin.execute(q, {"c": candidate_id}).fetchall() for t, q in queries.items()}


def need_column(admin, table: str, column: str, card: str) -> None:
    if not admin.execute("select 1 from information_schema.columns where table_name = %s and column_name = %s",
                         (table, column)).fetchone():
        pytest.fail(f"{table}.{column} missing: {card}", pytrace=False)


def plant_hire(admin, candidate_id: str, status: str, tenant: str = "carbon_bank", pod: str = "cb-ta") -> str:
    return str(admin.execute(
        "insert into hires (tenant_id, candidate_id, pod_id, national_id, branch_code, start_date, status) "
        "values (%s, %s, %s, %s, %s, '2027-01-04', %s) returning id",
        (tenant, candidate_id, pod, new_cccd() if tenant == "carbon_bank" else None,
         "CB-HN-01" if tenant == "carbon_bank" else None, status)).fetchone()[0])


def plant_screening(admin, candidate_id: str, status: str, quote: str, tenant: str = "silico",
                    pod: str = "pod-a") -> tuple[str, str]:
    """A run over this candidate and one other, with a result in `status` quoting `quote`. (run id, result id)."""
    other = add_candidates(admin, tenant, 1, skill="Screenother14")[0]
    rid = open_requisition(admin, tenant, pod)
    run = str(admin.execute(
        "insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, "
        "model_code, prompt_version, candidates, started_by_role) "
        "values (%s, %s, %s, %s::uuid[], %s, 'x', 'standin-v1', 'v1', 2, 'recruiter') returning id",
        (tenant, pod, rid, [candidate_id, other], ["Go experience"])).fetchone()[0])
    scored = status == "scored"  # a scored result has a band and score (015's check)
    per = json.dumps([{"score": 80, "quotes": [quote]}]) if scored else None
    result = str(admin.execute(
        "insert into screening_results (run_id, tenant_id, pod_id, candidate_id, status, per_criterion, band, score) "
        "values (%s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (run, tenant, pod, candidate_id, status, per, "A" if scored else None, 80 if scored else None)).fetchone()[0])
    admin.execute("insert into screening_results (run_id, tenant_id, pod_id, candidate_id, status) "
                  "values (%s, %s, %s, %s, 'pending')", (run, tenant, pod, other))
    return run, result


def bench_candidate(admin) -> str:
    return str(admin.execute(
        "select candidate_id from candidate_sources where board = 'bench_erp' and external_ref <> all(%s) "
        "order by external_ref limit 1", (list(RESERVED_ERP),)).fetchone()[0])


def board_candidate(client, persona: str = "cb_recruiter") -> str:
    """A fresh candidate imported from a board by `persona` (unhired, erasable)."""
    return import_csv(client, persona, topdev_csv(make_people(1)))[1][0]


# AC-14-02, 03, 14: the planted Carbon Bank candidate (import + merge, review row, cancelled hire) ------------------------


def plant_carbon_bank(client, admin) -> dict:
    person = make_people(1)[0]
    job1, (cid,) = import_csv(client, "cb_recruiter", topdev_csv([person]), "first.csv")
    merged = {**person, "phone": make_people(1)[0]["phone"]}  # same email, new phone: merged, a second source
    job2, (cid2,) = import_csv(client, "cb_recruiter", topdev_csv([merged]), "second.csv")
    assert cid2 == cid, "the second export must merge into the first candidate"
    raw = {"topdev_id": "TD-R0001", "full_name": "", "email": person["email"].upper(), "phone": "",
           "skills": "Go", "years_experience": "2", "cv_text": ""}
    admin.execute("insert into import_rows (tenant_id, job_id, row_no, raw, status, reason) "
                  "values ('carbon_bank', %s, 90, %s, 'needs_review', 'missing_name')", (job2, json.dumps(raw)))
    stranger = make_people(1)[0]
    stranger_raw = {**raw, "topdev_id": "TD-R0002", "email": stranger["email"], "full_name": stranger["name"]}
    stranger_row = str(admin.execute(
        "insert into import_rows (tenant_id, job_id, row_no, raw, status, reason) "
        "values ('carbon_bank', %s, 91, %s, 'needs_review', 'missing_phone') returning id",
        (job2, json.dumps(stranger_raw))).fetchone()[0])
    hire = plant_hire(admin, cid, "cancelled")
    return {"cid": cid, "jobs": (job1, job2), "hire": hire, "stranger_row": stranger_row, "stranger_raw": stranger_raw}


def test_erase_carbon_bank_candidate_removes_every_personal_value(fresh_db, client, admin_conn):
    p = plant_carbon_bank(client, admin_conn)
    values = pii_scan.person_values(admin_conn, p["cid"])
    unlinked = admin_conn.execute("select raw from import_rows where row_no = 90 and job_id = %s",
                                  (p["jobs"][1],)).fetchone()[0]
    assert unlinked["email"] in values or unlinked["email"].lower() in values
    before = events_snapshot(admin_conn)
    counts_before = [job_row(admin_conn, j) for j in p["jobs"]]

    r = erase_api(client, "cb_hr_exec", p["cid"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["erased"] is True and uuid.UUID(body["erasure_id"])
    assert body["rows"]["candidate_sources"] == 2
    assert body["rows"]["import_rows"] == 3  # two linked, one unlinked review row matched by its email
    assert body["rows"]["hires"] == 1

    hits = pii_scan.find_everywhere(admin_conn, values)
    assert hits == [], f"personal data left after erasure: {hits[:5]}"
    after = events_snapshot(admin_conn)
    assert after[:len(before)] == before, "erasure changed an existing event"
    added = [row for row in after[len(before):] if row[1] == "candidate_erased"]
    assert len(added) == 1
    props = json.loads(added[0][4])
    assert props["candidate_id"] == p["cid"] and props["erasure_id"] == body["erasure_id"]
    assert props["rows"] == body["rows"] and added[0][2] == "erase_api"

    tomb = admin_conn.execute("select full_name, email, phone, email_norm, phone_norm, cv_text, skills, erased_at "
                              "from candidates where id = %s", (p["cid"],)).fetchone()
    assert tomb[:7] == ("", None, None, None, None, "", []) and tomb[7] is not None
    assert admin_conn.execute("select national_id, status from hires where id = %s", (p["hire"],)).fetchone() \
        == (None, "cancelled")
    for job, counts in zip(p["jobs"], counts_before):
        now = job_row(admin_conn, job)
        assert {k: now[k] for k in ("rows", "created", "merged", "needs_review")} == \
            {k: counts[k] for k in ("rows", "created", "merged", "needs_review")}
    kept = admin_conn.execute("select row_no, status, reason from import_rows where job_id = %s order by row_no",
                              (p["jobs"][1],)).fetchall()
    assert [r[0] for r in kept] == [1, 90, 91], "import rows are kept, only their personal fields cleared"
    assert admin_conn.execute("select raw from import_rows where id = %s", (p["stranger_row"],)).fetchone()[0] \
        == p["stranger_raw"], "a review row of someone else must not change"


def test_import_allowlist_keeps_only_non_personal_keys(fresh_db, client, admin_conn):
    p = plant_carbon_bank(client, admin_conn)
    assert erase_api(client, "cb_hr_exec", p["cid"]).status_code == 200
    for raw, edited in admin_conn.execute(
            "select raw, edited from import_rows where job_id = any(%s::uuid[]) and id <> %s",
            (list(p["jobs"]), p["stranger_row"])):
        assert {k for k, v in raw.items() if v is not None} <= {"skills", "years_experience"}, raw
        assert edited is None or all(v is None for k, v in edited.items() if k not in {"skills", "years_experience"})


def test_board_source_ids_are_gone_after_erasure(fresh_db, client, admin_conn):
    """FR-14-04 (Hoang, C-14-001): a board's own id re-identifies the person on that board, like erp_id, so erasure
    nulls it in the linked rows and in a matched review row; another person's id stays."""
    p = plant_silico(client, admin_conn)  # Alpha is TD-DEMO-0001, Beta TD-DEMO-0002
    assert pii_scan.find_everywhere(admin_conn, {"TD-DEMO-0001"}), "the planted id must be there before erasure"
    job, _ = import_csv(client, "silico_pod_a", DEMO_CSV.read_bytes(), "again.csv")  # Alpha merged a second time
    email = admin_conn.execute("select email from candidates where id = %s", (p["alpha"],)).fetchone()[0]
    admin_conn.execute(
        "insert into import_rows (tenant_id, job_id, row_no, raw, status, reason) "
        "values ('silico', %s, 90, %s, 'needs_review', 'missing_name')",
        (job, json.dumps({"topdev_id": "TD-REVIEW-0001", "full_name": "", "email": email, "phone": "",
                          "skills": "Go", "years_experience": "4", "cv_text": ""})))
    assert erase_api(client, "silico_delivery_lead", p["alpha"]).status_code == 200
    assert pii_scan.find_everywhere(admin_conn, {"TD-DEMO-0001", "TD-REVIEW-0001"}) == []
    assert pii_scan.find_everywhere(admin_conn, {"TD-DEMO-0002"}), "Beta's board id must stay"
    for (raw,) in admin_conn.execute("select raw from import_rows where candidate_id = %s or (job_id = %s and "
                                     "row_no = 90)", (p["alpha"], job)):
        assert raw.get("topdev_id") is None and raw.get("skills") is not None, raw


def test_import_keys_of_every_board_are_classified(seeded_db):
    """T-3: every key a fixture board row has is either kept (non-personal) or personal; a new field must be classified."""
    from app.core import erasure

    keep, personal = erasure.IMPORT_KEEP_KEYS, erasure.IMPORT_PERSONAL_KEYS
    assert keep == {"topdev": {"skills", "years_experience"},
                    "itviec": {"ky_nang", "kinh_nghiem_nam"},
                    "linkedin": {"Skills"}}
    assert {"topdev_id"} <= personal["topdev"] and {"itviec_id"} <= personal["itviec"]
    assert {"Profile URL"} <= personal["linkedin"]  # board source ids are personal (FR-14-04)
    seen = {
        "topdev": set((FIXTURES / "topdev_export.csv").read_text(encoding="utf-8").splitlines()[0].split(",")),
        "linkedin": set((FIXTURES / "linkedin_export.csv").read_text(encoding="utf-8").splitlines()[0].split(",")),
        "itviec": set(json.loads((FIXTURES / "itviec_export.json").read_text(encoding="utf-8"))["candidates"][0]),
    }
    for board, keys in seen.items():
        assert keys <= keep[board] | personal[board], f"{board}: unclassified keys {keys - keep[board] - personal[board]}"
        assert not keep[board] & personal[board]


# AC-14-02, 14: the planted Silico candidate (demo export, notes in 2 pods, guest comment, screening + cache, submittal)


def plant_silico(client, admin) -> dict:
    need_column(admin, "scoring_cache", "candidate_id", "migration 018 (C-14-003)")
    job, (alpha, beta) = import_csv(client, "silico_pod_a", DEMO_CSV.read_bytes(), DEMO_CSV.name)
    name, email = admin.execute("select full_name, email from candidates where id = %s", (alpha,)).fetchone()
    cv_line = admin.execute("select cv_text from candidates where id = %s", (alpha,)).fetchone()[0].splitlines()[0]
    for pod in ("pod-a", "pod-b"):
        admin.execute("insert into pod_notes (tenant_id, pod_id, candidate_id, body) values ('silico', %s, %s, %s)",
                      (pod, alpha, f"Called {name} on {email}: interested"))
    admin.execute("insert into submittals (tenant_id, candidate_id, pod_id, status, contacted_at) "
                  "values ('silico', %s, 'pod-a', 'active', now())", (alpha,))
    shortlist = make_link(admin, make_shortlist(admin, "silico", "pod-a", [alpha, beta]), mint=False)
    admin.execute("insert into shortlist_decisions (tenant_id, pod_id, link_id, item_id, decision, reason, comment) "
                  "values ('silico', 'pod-a', %s, %s, 'approve', 'strong_match', %s)",
                  (shortlist["link_id"], shortlist["item_ids"][0], f"{name} was great, write to {email}"))
    run, _ = plant_screening(admin, alpha, "scored", cv_line)
    admin.execute("insert into scoring_cache (tenant_id, candidate_id, cache_key, result, model_code, prompt_version) "
                  "values ('silico', %s, %s, %s, 'standin-v1', 'v1')",
                  (alpha, uuid.uuid4().hex, json.dumps({"criteria": [{"score": 80, "quotes": [cv_line]}]})))
    return {"alpha": alpha, "beta": beta, "job": job, "shortlist": shortlist, "run": run}


def test_delivery_lead_erases_a_demo_import_and_everything_goes(fresh_db, client, admin_conn):
    p = plant_silico(client, admin_conn)
    values = pii_scan.person_values(admin_conn, p["alpha"])
    beta_before = rows_of(admin_conn, p["beta"])
    before = events_snapshot(admin_conn)

    r = erase_api(client, "silico_delivery_lead", p["alpha"])
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    assert rows["pod_notes"] == 2 and rows["shortlist_decisions"] == 1 and rows["shortlist_items"] == 1
    assert rows["screening_results"] == 1 and rows["scoring_cache"] == 1

    assert pii_scan.find_everywhere(admin_conn, values) == []
    assert events_snapshot(admin_conn)[:len(before)] == before
    assert rows_of(admin_conn, p["beta"]) == beta_before, "the other demo candidate must not change"
    run = admin_conn.execute("select candidate_ids, candidates from screening_runs where id = %s",
                             (p["run"],)).fetchone()
    assert [str(c) for c in run[0]] and p["alpha"] not in [str(c) for c in run[0]] and run[1] == 1
    assert admin_conn.execute("select count(*) from submittals where candidate_id = %s",
                              (p["alpha"],)).fetchone()[0] == 1, "submittals stay (ids and codes only)"


# AC-14-03: after erasure the candidate is unknown everywhere --------------------------------------------------------


def test_after_erasure_the_candidate_is_not_found_anywhere(fresh_db, client, admin_conn):
    p = plant_silico(client, admin_conn)
    cid = p["alpha"]
    name = admin_conn.execute("select full_name from candidates where id = %s", (cid,)).fetchone()[0]
    login(client, "silico_pod_a")
    assert cid in search(client, q=name)
    assert erase_api(client, "silico_delivery_lead", cid).status_code == 200

    login(client, "silico_pod_a")
    assert client.get(f"/candidates/{cid}").status_code == 404
    assert client.get(f"/candidates/{cid}/blind").status_code == 404
    assert cid not in search(client, q=name) and cid not in search(client, skill="PostgreSQL")
    sl = client.get(f"/shortlists/{p['shortlist']['shortlist_id']}")
    assert sl.status_code == 200 and cid not in sl.text
    console = client.get("/events/recent", params={"all": "1"}).text
    assert cid not in console and "hidden" in console
    again = erase_api(client, "silico_delivery_lead", cid)
    assert again.status_code == 404 and again.json() == {"error": "not_found"}
    assert len([e for e in admin_conn.execute("select properties from events where event_name = 'candidate_erased'")
                if e[0]["candidate_id"] == cid]) == 1


def test_bad_id_is_404(seeded_db, client):
    for bad in ("not-a-uuid", "1", str(uuid.uuid4())):
        r = erase_api(client, "cb_hr_exec", bad)
        assert r.status_code == 404 and r.json() == {"error": "not_found"}


# AC-14-04: refusals change nothing ---------------------------------------------------------------------------------


def assert_refused(client, admin, persona: str, cid: str, code: str) -> None:
    before = rows_of(admin, cid)
    r = erase_api(client, persona, cid)
    assert r.status_code == 409, r.text
    assert r.json() == {"error": code, "message": MESSAGES[code]}
    assert rows_of(admin, cid) == before, "a refusal must change nothing"
    refused = [e for (e,) in admin.execute("select properties from events where event_name = 'candidate_erase_refused'")
               if e["candidate_id"] == cid]
    assert refused == [{"candidate_id": cid, "reason": code}]
    assert not [e for (e,) in admin.execute("select properties from events where event_name = 'candidate_erased'")
                if e["candidate_id"] == cid]


@pytest.mark.parametrize("status", ["accepted", "rejected", "queued", "held", "failed", "sent"])
def test_a_candidate_with_a_hire_is_refused(fresh_db, client, admin_conn, status):
    cid = board_candidate(client)
    plant_hire(admin_conn, cid, status)
    assert_refused(client, admin_conn, "cb_hr_exec", cid, "hire_exists")


def test_a_bench_erp_engineer_is_refused(fresh_db, client, admin_conn):
    assert_refused(client, admin_conn, "silico_delivery_lead", bench_candidate(admin_conn), "bench_managed")


@pytest.mark.parametrize("status", ["pending", "running"])
def test_a_candidate_in_a_running_screening_is_refused(fresh_db, client, admin_conn, status):
    cid = import_csv(client, "silico_pod_a", DEMO_CSV.read_bytes(), DEMO_CSV.name)[1][0]
    plant_screening(admin_conn, cid, status, "")
    assert_refused(client, admin_conn, "silico_delivery_lead", cid, "screening_in_progress")


# AC-14-05: who may erase -------------------------------------------------------------------------------------------


def test_permissions(fresh_db, client, admin_conn):
    cb = board_candidate(client)
    l9 = add_candidates(admin_conn, "carbon_bank", 1, tier="exec_band_L9", skill="Ltier14")[0]
    si = import_csv(client, "silico_pod_a", DEMO_CSV.read_bytes(), DEMO_CSV.name)[1][0]
    expect = [
        (None, cb, 401, None),
        ("cb_recruiter", cb, 403, {"error": "not_allowed"}),
        ("cb_recruiter", l9, 404, {"error": "not_found"}),
        ("cb_recruiter", si, 404, {"error": "not_found"}),
        ("silico_pod_a", si, 403, {"error": "not_allowed"}),
        ("silico_pod_a", cb, 404, {"error": "not_found"}),
        ("silico_delivery_lead", cb, 404, {"error": "not_found"}),
        ("cb_hr_exec", si, 404, {"error": "not_found"}),
    ]
    for persona, cid, code, body in expect:
        r = erase_api(client, persona, cid)
        assert r.status_code == code, (persona, cid, r.status_code, r.text)
        if body:
            assert r.json() == body, (persona, r.text)
    assert erase_api(client, "cb_hr_exec", l9).status_code == 200, "hr_exec can erase an L9 candidate"
    assert erase_api(client, "cb_hr_exec", cb).status_code == 200


def test_erase_page_flow(fresh_db, client, admin_conn):
    cid = board_candidate(client)
    login(client, "cb_recruiter")
    assert "data-erase-button" not in client.get(f"/candidates/{cid}").text
    assert client.get(f"/candidates/{cid}/erase").status_code == 403
    assert client.post(f"/candidates/{cid}/erase").status_code == 403

    login(client, "cb_hr_exec")
    assert "data-erase-button" in client.get(f"/candidates/{cid}").text
    confirm = client.get(f"/candidates/{cid}/erase")
    assert confirm.status_code == 200 and "data-erase-confirm" in confirm.text
    done = client.post(f"/candidates/{cid}/erase")
    assert done.status_code == 200 and "data-erased" in done.text
    erasure_id = done.text.split('data-erasure-id="', 1)[1].split('"', 1)[0]
    event = [e for (e,) in admin_conn.execute("select properties from events where event_name = 'candidate_erased'")
             if e["candidate_id"] == cid]
    assert event and event[0]["erasure_id"] == erasure_id
    assert admin_conn.execute("select ui_trigger from events where event_name = 'candidate_erased' "
                              "order by id desc limit 1").fetchone()[0] == "erase_button"
    assert client.get(f"/candidates/{cid}").status_code == 404


def test_erase_page_shows_a_refusal_in_place(fresh_db, client, admin_conn):
    cid = board_candidate(client)
    plant_hire(admin_conn, cid, "sent")
    login(client, "cb_hr_exec")
    r = client.post(f"/candidates/{cid}/erase")
    assert r.status_code == 409 and 'data-erase-refused="hire_exists"' in r.text
    assert MESSAGES["hire_exists"] in html.unescape(r.text)


# AC-14-07: two at once ---------------------------------------------------------------------------------------------

LOCK_TIMEOUT = "5s"


def erase_in_thread(monkeypatch, persona: str, candidate_id: str) -> tuple[threading.Thread, dict]:
    monkeypatch.setenv("PGOPTIONS", f"-c lock_timeout={LOCK_TIMEOUT}")
    out: dict = {}

    def run():
        from fastapi.testclient import TestClient

        from app.main import app

        try:
            with TestClient(app) as c:
                login(c, persona)
                out["response"] = c.delete(f"/v1/candidates/{candidate_id}")
        except Exception as exc:  # noqa: BLE001: the class name is what the test reports
            out["error"] = type(exc).__name__

    t = threading.Thread(target=run)
    t.start()
    return t, out


def waiting_on(admin, pid: int, within: float = 3.0) -> list:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        waiting = admin.execute(
            "select a.pid, a.usename from pg_stat_activity a where a.wait_event_type = 'Lock' "
            "and %s = any(pg_blocking_pids(a.pid))", (pid,)).fetchall()
        if waiting:
            return waiting
        time.sleep(0.05)
    return []


def erased_events(admin, cid: str) -> int:
    return len([e for (e,) in admin.execute("select properties from events where event_name = 'candidate_erased'")
                if e["candidate_id"] == cid])


def test_race_import_merge_first_then_erase_waits(fresh_db, client, admin_conn, monkeypatch):
    """The import's merge holds the candidate row (rank 5); the erasure waits for it, then erases the merged row."""
    from app.core import locks

    cid = board_candidate(client)
    holder = psycopg.connect(worker_dsn())
    tx = holder.transaction()
    tx.__enter__()
    set_persona(holder, "carbon_bank", "", "system")
    assert locks.lock_for_update(holder, candidate_id=cid) is not None
    holder.execute("update candidates set skills = skills || '{Merged14}'::text[] where id = %s", (cid,))
    t, out = erase_in_thread(monkeypatch, "cb_hr_exec", cid)
    try:
        assert [u for _, u in waiting_on(admin_conn, holder.info.backend_pid)] == ["pragmati_eraser"]
    finally:
        tx.__exit__(None, None, None)
        holder.close()
    t.join(timeout=10)
    assert "error" not in out and out["response"].status_code == 200, out
    assert admin_conn.execute("select skills, erased_at is not null from candidates where id = %s",
                              (cid,)).fetchone() == ([], True)
    assert erased_events(admin_conn, cid) == 1


def test_race_erase_first_then_import_waits_and_creates_a_new_candidate(fresh_db, client, admin_conn, monkeypatch):
    """The erasure holds the candidate row; an import of the same person waits, then finds no candidate and creates a
    new one (KL-14-01)."""
    from app.core import events

    person = make_people(1)[0]
    _, (cid,) = import_csv(client, "cb_recruiter", topdev_csv([person]))
    paused, release = threading.Event(), threading.Event()
    real_emit = events.emit

    def slow_emit(conn, name, *args, **kwargs):
        if name == "candidate_erased":
            paused.set()
            release.wait(10)
        return real_emit(conn, name, *args, **kwargs)

    monkeypatch.setattr(events, "emit", slow_emit)
    t, out = erase_in_thread(monkeypatch, "cb_hr_exec", cid)
    assert paused.wait(10), "the erasure never reached its event"
    eraser_pid = admin_conn.execute("select pid from pg_stat_activity where usename = 'pragmati_eraser' "
                                    "and state like 'idle in transaction%%'").fetchone()[0]
    login(client, "cb_recruiter")
    job = upload_ok(client, "topdev", topdev_csv([person]), "again.csv")
    importer = threading.Thread(target=run_worker)
    importer.start()
    try:
        assert waiting_on(admin_conn, eraser_pid), "the import did not wait for the erasure"
    finally:
        release.set()
    t.join(timeout=10)
    importer.join(timeout=20)
    assert out["response"].status_code == 200, out
    new = admin_conn.execute("select candidate_id, status from import_rows where job_id = %s", (job,)).fetchone()
    assert new[1] == "imported" and str(new[0]) != cid
    assert erased_events(admin_conn, cid) == 1


def test_race_guest_decision_first_then_erase_waits(fresh_db, client, admin_conn, monkeypatch):
    """A guest's decision holds its item (the FK check); the erasure waits, then deletes the item and the decision."""
    from app.core import shortlists

    cid = import_csv(client, "silico_pod_a", DEMO_CSV.read_bytes(), DEMO_CSV.name)[1][0]
    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", [cid]), mint=False)
    guest = psycopg.connect(guest_dsn())
    tx = guest.transaction()
    tx.__enter__()
    guest_settings(guest, "silico", link["link_id"], "pod-a")
    assert shortlists.record_decision(guest, link["shortlist_id"], link["item_ids"][0], decision="approve",
                                      reason="strong_match", comment="Looks good") is not None
    t, out = erase_in_thread(monkeypatch, "silico_delivery_lead", cid)
    try:
        assert [u for _, u in waiting_on(admin_conn, guest.info.backend_pid)] == ["pragmati_eraser"]
    finally:
        tx.__exit__(None, None, None)
        guest.close()
    t.join(timeout=10)
    assert "error" not in out and out["response"].status_code == 200, out
    assert admin_conn.execute("select count(*) from shortlist_items where candidate_id = %s", (cid,)).fetchone()[0] == 0
    assert admin_conn.execute("select count(*) from shortlist_decisions where item_id = %s",
                              (link["item_ids"][0],)).fetchone()[0] == 0
    assert erased_events(admin_conn, cid) == 1


def test_phone_normalisation_in_sql_matches_python(seeded_db, admin_conn):
    """FR-14-04 matches review rows by phone in SQL: erasure.PHONE_NORM_SQL must read a phone as identity does."""
    from app.core import erasure
    from app.core.identity import normalize_phone

    for raw in ("0901 234 567", "+84 901 234 567", "84901234567", "024 3826 1234", "+84 24 3826 1234",
                "+1 415 555 0100", "09012333210", "", "abc", "+0123456789", "(090) 123-4567"):
        got = admin_conn.execute(f"select {erasure.PHONE_NORM_SQL} from (select %(t)s as t, "
                                 "regexp_replace(%(t)s, '\\D', '', 'g') as d) x", {"t": raw}).fetchone()[0]
        assert got == normalize_phone(raw), raw


# C-14-004 (Hoang's STOP): the guest race the other way round, giving up as busy, fix_queued rows ---------------------


def erase_core(persona: str, candidate_id: str) -> dict:
    """erasure.erase() as the web layer calls it, for the tests that don't need the HTTP route."""
    from app.core import erasure

    tenant, pod, role = PERSONAS[persona]
    return erasure.erase(tenant, candidate_id, trigger="erase_api", actor_pod=pod, actor_role=role)


def test_race_erase_first_then_guest_decision_waits_and_finds_no_item(fresh_db, client, admin_conn, monkeypatch):
    """The erasure holds the shortlist's guest link (rank 2); a guest request locks that link first (check_link), waits,
    then finds no item: record_decision returns None (the route's 404), never a foreign-key error (a 500)."""
    from app.core import events, locks, shortlists

    cid = import_csv(client, "silico_pod_a", DEMO_CSV.read_bytes(), DEMO_CSV.name)[1][0]
    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", [cid]), mint=False)
    paused, release = threading.Event(), threading.Event()
    real_emit = events.emit

    def slow_emit(conn, name, *args, **kwargs):
        if name == "candidate_erased":
            paused.set()
            release.wait(10)
        return real_emit(conn, name, *args, **kwargs)

    monkeypatch.setattr(events, "emit", slow_emit)
    out: dict = {}
    eraser = threading.Thread(target=lambda: out.update(result=erase_core("silico_delivery_lead", cid)))
    eraser.start()
    assert paused.wait(10), "the erasure never reached its event"
    eraser_pid = admin_conn.execute("select pid from pg_stat_activity where usename = 'pragmati_eraser' "
                                    "and state like 'idle in transaction%%'").fetchone()[0]
    guest_out: dict = {}

    def guest_request():
        with psycopg.connect(guest_dsn()) as guest, guest.transaction():
            guest_settings(guest, "silico", link["link_id"], "pod-a")
            locks.lock_for_update(guest, link_id=link["link_id"])  # what check_link does first
            guest_out["decision"] = shortlists.record_decision(
                guest, link["shortlist_id"], link["item_ids"][0], decision="approve", reason="strong_match")

    g = threading.Thread(target=guest_request)
    g.start()
    try:
        assert waiting_on(admin_conn, eraser_pid), "the guest did not wait for the erasure"
    finally:
        release.set()
    eraser.join(timeout=10)
    g.join(timeout=10)
    assert out["result"]["rows"]["shortlist_items"] == 1
    assert guest_out == {"decision": None}, guest_out
    assert admin_conn.execute("select count(*) from shortlist_decisions where item_id = %s",
                              (link["item_ids"][0],)).fetchone()[0] == 0


def test_rows_that_keep_changing_give_up_as_busy_and_change_nothing(fresh_db, client, admin_conn, monkeypatch):
    """The one retry (rows changed while waiting for the candidate lock) is bounded: after MAX_TRIES, Busy, nothing written."""
    from app.core import erasure

    cid = board_candidate(client)
    before, events_before = rows_of(admin_conn, cid), events_snapshot(admin_conn)
    real_related = erasure._related
    monkeypatch.setattr(erasure, "_related",
                        lambda conn, c: (*real_related(conn, c)[:2], [str(uuid.uuid4())]))  # different every time
    with pytest.raises(erasure.Busy):
        erase_core("cb_hr_exec", cid)
    assert rows_of(admin_conn, cid) == before and events_snapshot(admin_conn) == events_before


def test_a_fix_queued_row_cleared_by_erasure_is_never_imported(fresh_db, client, admin_conn):
    """A review row fixed with the candidate's email, queued but not yet run: erasure clears it and sets it discarded, so
    the worker's fix job never turns it into a candidate; its poll status row goes."""
    cid = board_candidate(client)
    email = admin_conn.execute("select email from candidates where id = %s", (cid,)).fetchone()[0]
    job, _ = import_csv(client, "cb_recruiter", topdev_csv([{"name": "", "email": "", "phone": ""}]), "review.csv")
    row_id = str(admin_conn.execute("select id from import_rows where job_id = %s", (job,)).fetchone()[0])
    login(client, "cb_recruiter")
    fixed = client.post(f"/imports/{job}/rows/{row_id}/fix",
                        data={"full_name": "Fix Erased Person", "email": email, "phone": "", "skills": "Go"})
    assert fixed.status_code == 200, fixed.text
    assert admin_conn.execute("select status from import_rows where id = %s", (row_id,)).fetchone()[0] == "fix_queued"

    assert erase_core("cb_hr_exec", cid)["rows"]["import_rows"] == 2  # its own row and the queued fix
    run_worker()
    status, linked, edited = admin_conn.execute(
        "select status, candidate_id, edited from import_rows where id = %s", (row_id,)).fetchone()
    assert (status, linked) == ("discarded", None)
    assert all(v is None for k, v in edited.items() if k not in {"skills", "years_experience"}), edited
    assert admin_conn.execute("select count(*) from candidates where full_name = 'Fix Erased Person'").fetchone()[0] == 0
    assert admin_conn.execute("select count(*) from import_row_status where row_id = %s", (row_id,)).fetchone()[0] == 0
    assert client.get(f"/imports/{job}/rows/{row_id}/status").status_code == 404


def linkedin_csv(p: dict) -> bytes:
    first, last = p["name"].rsplit(" ", 1)
    return ("Profile URL,First Name,Last Name,Email Address,Phone Number,Headline,Skills,Summary\n"
            f"https://linkedin.example.vn/in/erase-{last},{first},{last},{p['email']},{p['phone']},"
            f"Backend engineer at Test Co,Go;SQL,Summary of {p['name']} (test data)\n").encode("utf-8")


def itviec_json(p: dict) -> bytes:
    return json.dumps({"export_id": "ITV-ERASE-1", "candidates": [{
        "itviec_id": "ITV-ERASE-0001", "ho_ten": p["name"], "email": p["email"], "so_dien_thoai": p["phone"],
        "ky_nang": ["Go", "SQL"], "kinh_nghiem_nam": 4, "cv_text": f"CV of {p['name']} (test data)"}]}).encode("utf-8")


@pytest.mark.parametrize("board, build, name, nulled, kept", [
    ("linkedin", linkedin_csv, "linkedin.csv",
     {"Profile URL", "First Name", "Last Name", "Email Address", "Phone Number", "Headline", "Summary"}, {"Skills"}),
    ("itviec", itviec_json, "itviec.json",
     {"itviec_id", "ho_ten", "email", "so_dien_thoai", "cv_text"}, {"ky_nang", "kinh_nghiem_nam"}),
])
def test_each_board_keeps_only_its_own_non_personal_keys(fresh_db, client, admin_conn, board, build, name, nulled, kept):
    """FR-14-04 per board (Hoang, C-14-004 STOP): the row's own board decides what stays (import_jobs.board)."""
    login(client, "cb_recruiter")
    job = upload_ok(client, board, build(make_people(1)[0]), name)
    run_worker()
    cid, before = admin_conn.execute("select candidate_id::text, raw from import_rows where job_id = %s", (job,)).fetchone()
    assert cid and set(before) == nulled | kept, before
    erase_core("cb_hr_exec", cid)
    after = admin_conn.execute("select raw from import_rows where job_id = %s", (job,)).fetchone()[0]
    assert {k: after[k] for k in nulled} == dict.fromkeys(nulled), after
    assert {k: after[k] for k in kept} == {k: before[k] for k in kept} and all(before[k] for k in kept), after
