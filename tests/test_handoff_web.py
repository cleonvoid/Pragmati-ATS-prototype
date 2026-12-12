"""Acceptance tests for SPEC-02, pages and access: the Hires page, the offer form, /v1/hires, the console (row 02).

AC-02-01 (page), 11, 13, 15, 20, 24 and 25 (buttons, access). The hand-off logic is in test_handoff_core.py.

Markup these tests pin (decided here, so a card may propose a change):
- every hire on /hires starts with the attribute data-hire-id="<uuid>"; the text up to the next such attribute belongs to it;
- the status reads "validated · queued", "held", "sent", "rejected", "failed", "accepted" or "cancelled";
- a national ID on /hires is masked as nine "•" plus its last 3 digits;
- a row polls with hx-trigger="every 2s" while queued or held, and not otherwise;
- a failed row has forms posting to /hires/{id}/retry and /hires/{id}/cancel; other rows don't;
- a rejected form shows its message in <p class="error">…</p> and re-shows the field filled in (value="…");
- the header has a link href="/hires" only for a tenant with hire_handoff.

Written before any row 02 code (C-02-001). Name keywords for `pytest -k`: hires_page, offer_form, hires_access,
hires_api, clinic_flow.
"""

import html as html_lib
import logging
import re

import psycopg

import pii_scan
from conftest import (
    CLOSED_URL,
    app_dsn,
    attempt,
    clinic_sheet_rows,
    confirm,
    hire,
    hire_events,
    hire_fields,
    import_fixtures,
    l9_record,
    login,
    make_due,
    new_cccd,
    offer,
    run_worker,
    seeded_hire_id,
    set_lock,
    set_persona,
)

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
MASK = "•" * 9


def text_of(response) -> str:
    return html_lib.unescape(response.text)


def hire_rows(page: str) -> dict[str, str]:
    """hire id → the page text that belongs to that hire."""
    parts = re.split(rf'(?=data-hire-id="{UUID}")', page)
    rows = {}
    for part in parts:
        m = re.match(rf'data-hire-id="({UUID})"', part)
        if m:
            rows[m.group(1)] = part
    return rows


def error_text(response) -> str:
    found = re.findall(r'<p class="error"[^>]*>(.*?)</p>', response.text, flags=re.S)
    assert found, 'a rejected form shows its message in <p class="error">'
    return html_lib.unescape(" ".join(found))


# AC-02-01 (page): status, polling, masking ------------------------------------------------------------


def test_hires_page_lists_masked_and_polls_while_waiting(unlocked, client, admin_conn):
    """AC-02-01: the row reads "validated · queued" and polls every 2 s; once sent it stops polling. IDs are masked."""
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    nid = hire(admin_conn, hid)["national_id"]

    confirm(client, hid, **hire_fields(admin_conn, hid))
    page = text_of(client.get("/hires"))
    row = hire_rows(page)[hid]
    assert "validated · queued" in row
    assert 'hx-trigger="every 2s"' in row
    assert nid not in page and MASK + nid[-3:] in row

    run_worker()
    fragment = text_of(client.get(f"/hires/{hid}/status"))
    assert "sent" in fragment and 'hx-trigger="every 2s"' not in fragment
    assert 'hx-trigger="every 2s"' not in hire_rows(text_of(client.get("/hires")))[hid]


def test_hires_page_failed_row_has_retry_and_cancel(unlocked, client, admin_conn, monkeypatch):
    """AC-02-24, AC-02-25: only a failed row shows Retry and Cancel."""
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    other = seeded_hire_id(admin_conn, "payroll_lock_demo")
    confirm(client, hid, **hire_fields(admin_conn, hid))
    monkeypatch.setenv("PEOPLECORE_URL", CLOSED_URL)
    run_worker(skip_backoff=True)
    rows = hire_rows(text_of(client.get("/hires")))
    assert "failed" in rows[hid]
    assert f'action="/hires/{hid}/retry"' in rows[hid] and f'action="/hires/{hid}/cancel"' in rows[hid]
    assert "/retry" not in rows[other], "Retry only on a failed row"
    assert f'action="/hires/{other}/cancel"' in rows[other], "an accepted row can be cancelled"


def test_hires_page_queued_and_held_say_contact_hr(unlocked, client, admin_conn):
    """AC-02-27: queued and held rows say "Sent to PeopleCore, contact HR to reverse" and have no Cancel form;
    accepted and rejected rows have one."""
    login(client, "cb_recruiter")
    rejected = seeded_hire_id(admin_conn, "bad_cccd_11_digits")
    confirm(client, rejected, **hire_fields(admin_conn, rejected))
    set_lock("on")
    held = seeded_hire_id(admin_conn, "payroll_lock_demo")
    confirm(client, held, **hire_fields(admin_conn, held))
    run_worker()
    queued = seeded_hire_id(admin_conn, "valid")
    confirm(client, queued, **hire_fields(admin_conn, queued))
    rows = hire_rows(text_of(client.get("/hires")))
    assert hire(admin_conn, held)["status"] == "held" and hire(admin_conn, queued)["status"] == "queued"
    for hid in (queued, held):
        assert "Sent to PeopleCore, contact HR to reverse" in rows[hid]
        assert "/cancel" not in rows[hid]
    assert f'action="/hires/{rejected}/cancel"' in rows[rejected]
    assert "Sent to PeopleCore" not in rows[rejected]


# AC-02-15: the Record accepted offer form ----------------------------------------------------------------


def test_offer_form_valid_redirects_without_the_id(unlocked, client, admin_conn):
    """AC-02-15: a valid offer → 303 to /hires, and the Location holds no ID."""
    login(client, "cb_recruiter")
    cand = admin_conn.execute(
        "select id from candidates c where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' "
        "and not exists (select 1 from hires h where h.candidate_id = c.id) limit 1").fetchone()[0]
    nid = new_cccd()
    r = offer(client, str(cand), nid)
    assert r.status_code == 303
    assert r.headers["location"] == "/hires"


def test_offer_form_rejected_is_reshown_filled_in(unlocked, client, admin_conn):
    """AC-02-15: an 11-digit ID → 200, the form re-shown with the field filled in, a message without the ID;
    an ID on a held hire → the duplicate-pending message."""
    login(client, "cb_recruiter")
    a, b = [str(r[0]) for r in admin_conn.execute(
        "select id from candidates c where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' "
        "and not exists (select 1 from hires h where h.candidate_id = c.id) order by full_name limit 2")]
    typo = new_cccd()[:11]
    r = offer(client, a, typo)
    assert r.status_code == 200
    assert f'value="{typo}"' in r.text, "the field comes back filled in"
    assert error_text(r) == "National ID must be 12 digits"
    assert typo not in error_text(r)

    x = new_cccd()
    set_lock("on")
    offer(client, b, x)
    run_worker()
    r2 = offer(client, a, x)
    assert "This ID is already on a hire that is queued or held" in error_text(r2)
    assert x not in error_text(r2)


def test_offer_form_ids_never_reach_the_access_log(unlocked, client, admin_conn, caplog):
    """AC-02-15 / AC-02-10: posting the offer and confirm forms logs route templates only, never an ID."""
    caplog.set_level(logging.INFO, logger="app.access")
    login(client, "cb_recruiter")
    cand = str(admin_conn.execute(
        "select id from candidates c where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' "
        "and not exists (select 1 from hires h where h.candidate_id = c.id) limit 1").fetchone()[0])
    typo, good = new_cccd()[:11], new_cccd()
    offer(client, cand, typo)
    offer(client, cand, good)
    hid = seeded_hire_id(admin_conn, "bad_cccd_11_digits")
    confirm(client, hid, **hire_fields(admin_conn, hid))
    logged = "\n".join(r.getMessage() for r in caplog.records if r.name == "app.access")
    assert "/candidates/{candidate_id}/hires" in logged
    for value in (typo, good, hire(admin_conn, hid)["national_id"]):
        assert value not in logged
    assert [v for v in pii_scan.current_pii(admin_conn) if v in logged] == []


def test_offer_form_is_on_the_profile_for_carbon_bank(unlocked, client, admin_conn):
    """FR-02-07, amended by FIX-10 (Hoang, Dec 12): a Carbon Bank profile points to the offer flow instead of the direct
    Record accepted offer form (its offers need approval). The route itself stays (KL-F10-01, B-61).
    Silico's profile had no form in row 02; SPEC-03 FR-03-05 gives it "Record placement (client confirmed)", tested in
    test_placement_lock.py::test_elsewhere_placements_nav_and_form_for_silico."""
    cand = str(admin_conn.execute(
        "select id from candidates c where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' "
        "and not exists (select 1 from hires h where h.candidate_id = c.id) limit 1").fetchone()[0])
    login(client, "cb_recruiter")
    page = client.get(f"/candidates/{cand}").text
    assert "data-hire-via-offer" in page and f'action="/candidates/{cand}/hires"' not in page
    assert f'href="/offers?candidate_id={cand}"' in page


def test_offer_form_from_htmx_redirects_with_a_header_not_a_303(unlocked, client, admin_conn):
    """htmx 4 follows a 303 with fetch() and would swap the whole /hires page into the form: an htmx request gets HX-Redirect."""
    login(client, "cb_recruiter")
    cand = str(admin_conn.execute(
        "select id from candidates c where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' "
        "and not exists (select 1 from hires h where h.candidate_id = c.id) limit 1").fetchone()[0])
    r = client.post(f"/candidates/{cand}/hires", data={"national_id": new_cccd(), "branch_code": "CB-HN-01", "start_date": "2027-01-04"},
                    headers={"HX-Request": "true"}, follow_redirects=False)
    assert (r.status_code, r.headers["hx-redirect"]) == (200, "/hires")


def test_offer_form_error_statuses(unlocked, client, admin_conn, monkeypatch):
    """The contract's error answers are fragments with the right status: 422 bad date, 409 queued, 404 unknown, 503 down."""
    login(client, "cb_recruiter")
    a, b = [str(r[0]) for r in admin_conn.execute(
        "select id from candidates c where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' "
        "and not exists (select 1 from hires h where h.candidate_id = c.id) order by full_name limit 2")]
    bad = client.post(f"/candidates/{a}/hires", data={"national_id": new_cccd(), "branch_code": "CB-HN-01", "start_date": "soon"})
    assert bad.status_code == 422 and "Start date must be a date" in bad.text
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (a,)).fetchone()[0] == 0
    assert offer(client, a, new_cccd()).status_code == 303
    second = offer(client, a, new_cccd())
    assert second.status_code == 409 and "already has a hire that is queued or held" in second.text
    assert offer(client, "00000000-0000-4000-8000-000000000000", new_cccd()).status_code == 404
    monkeypatch.setenv("PEOPLECORE_URL", CLOSED_URL)
    down = offer(client, b, new_cccd())
    assert down.status_code == 503 and "right now" in down.text
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (b,)).fetchone()[0] == 0, "nothing created"


def test_hires_confirm_error_statuses(unlocked, client, admin_conn, monkeypatch):
    """Confirm: 422 bad date (nothing saved), 409 second confirm, 404 unknown, 503 when PeopleCore can't be asked (hire untouched)."""
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    before = hire(admin_conn, hid)
    assert confirm(client, hid, **hire_fields(admin_conn, hid, start_date="31/12/2026")).status_code == 422
    assert hire(admin_conn, hid) == before
    monkeypatch.setenv("PEOPLECORE_URL", CLOSED_URL)
    down = confirm(client, hid, **hire_fields(admin_conn, hid, national_id=new_cccd()))
    assert down.status_code == 503 and "right now" in down.text
    assert hire(admin_conn, hid) == before, "the typed ID was not saved"
    monkeypatch.undo()
    assert confirm(client, hid, **hire_fields(admin_conn, hid)).status_code == 200
    again = confirm(client, hid, **hire_fields(admin_conn, hid))
    assert again.status_code == 409 and "already been confirmed" in again.text
    assert confirm(client, "00000000-0000-4000-8000-000000000000", national_id="1", branch_code="x", start_date="2027-01-04").status_code == 404


# AC-02-11: access --------------------------------------------------------------------------------------


def test_hires_access_no_cookie_is_401(unlocked, client, admin_conn):
    """AC-02-11, AC-02-24: no persona → 401 on every row-02 route."""
    hid = seeded_hire_id(admin_conn, "valid")
    cand = str(hire(admin_conn, hid)["candidate_id"])
    client.cookies.clear()
    calls = [
        client.get("/hires"),
        client.get(f"/hires/{hid}/status"),
        client.post(f"/hires/{hid}/confirm", data=hire_fields(admin_conn, hid)),
        client.post(f"/hires/{hid}/retry"),
        client.post(f"/hires/{hid}/cancel"),
        client.post(f"/candidates/{cand}/hires", data={"national_id": new_cccd(), "branch_code": "CB-HN-01", "start_date": "2027-01-04"}),
        client.get(f"/v1/hires/{hid}"),
    ]
    assert [c.status_code for c in calls] == [401] * len(calls)


def test_hires_access_silico_sees_no_carbon_bank_hire(unlocked, client, admin_conn):
    """AC-02-11: Silico sees no Carbon Bank hire: not on its /hires, and a CB hire's URLs are 404.
    (Row 02 had no Silico hires page at all; SPEC-03 FR-03-05 turns Silico's on, so its /hires answers 200 now.)"""
    login(client, "silico_pod_a")
    hid = seeded_hire_id(admin_conn, "valid")
    page = client.get("/hires")
    assert page.status_code == 200 and hid not in page.text
    assert client.get(f"/hires/{hid}/status").status_code == 404
    assert client.get(f"/v1/hires/{hid}").status_code == 404
    assert client.post(f"/hires/{hid}/retry").status_code == 404
    assert client.post(f"/hires/{hid}/cancel").status_code == 404
    login(client, "cb_recruiter")
    assert 'href="/hires"' in client.get("/").text


def test_hires_access_l9_hire_hidden_from_recruiter(unlocked, client, admin_conn):
    """AC-02-11: the HR exec's hire for the exec_band_L9 candidate is invisible to the CB recruiter, by RLS and in
    the console; the HR exec sees it."""
    l9_id = str(l9_record(admin_conn)[0])
    login(client, "cb_hr_exec")
    assert offer(client, l9_id, new_cccd()).status_code == 303
    hid = str(admin_conn.execute("select id from hires where candidate_id = %s", (l9_id,)).fetchone()[0])
    assert hid in client.get("/hires").text
    assert hid in client.get("/events/recent").text

    login(client, "cb_recruiter")
    assert hid not in client.get("/hires").text
    assert client.get(f"/hires/{hid}/status").status_code == 404
    assert client.get(f"/v1/hires/{hid}").status_code == 404
    console = text_of(client.get("/events/recent"))  # the JSON sits in a <pre>, HTML-escaped: read it as text
    assert hid not in console and '"hire_id": "hidden"' in console
    with psycopg.connect(app_dsn()) as conn, conn.transaction():
        set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
        assert conn.execute("select count(*) from hires where candidate_id = %s", (l9_id,)).fetchone()[0] == 0


# AC-02-13: /v1/hires ---------------------------------------------------------------------------------------


def test_hires_api_five_fields_no_national_id(unlocked, client, admin_conn):
    """AC-02-13: GET /v1/hires/{id} returns exactly the five fields and no national ID."""
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    confirm(client, hid, **hire_fields(admin_conn, hid))
    r = client.get(f"/v1/hires/{hid}")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"hire_id", "status", "reason", "outbox_status", "attempts"}
    assert body["hire_id"] == hid and body["status"] == "queued" and body["outbox_status"] == "pending"
    assert hire(admin_conn, hid)["national_id"] not in r.text


# AC-02-20: the clinic task 2 flow keeps one row ---------------------------------------------------------------


def test_clinic_flow_typo_fix_held_sent_is_one_hire(unlocked, client, admin_conn):
    """AC-02-20: sheet row 1 in the decided order (typo → lock on → fix → held → lock off → sent) leaves one hire,
    one row on /hires ending sent, and the five events in order on one hire_id."""
    login(client, "cb_recruiter")
    import_fixtures(client)
    row = clinic_sheet_rows()[0]
    (cand,) = [str(r[0]) for r in admin_conn.execute(
        "select id from candidates where tenant_id = 'carbon_bank' and full_name = %s", (row["name"],))]

    r = offer(client, cand, row["typo"])
    assert r.status_code == 200 and error_text(r) == "National ID must be 12 digits"
    (hid,) = [str(x[0]) for x in admin_conn.execute("select id from hires where candidate_id = %s", (cand,))]

    set_lock("on")
    assert offer(client, cand, row["valid"]).status_code == 303
    run_worker()
    assert hire(admin_conn, hid)["status"] == "held"
    assert offer(client, cand, new_cccd()).status_code == 409, "a second offer while one is in progress"
    with psycopg.connect(app_dsn()) as conn, conn.transaction():
        set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
        result = attempt(conn, lambda: conn.execute(
            "insert into hires (tenant_id, candidate_id, national_id, branch_code, start_date) "
            "values ('carbon_bank', %s, null, null, current_date)", (cand,)))
    assert result == "refused", "hires_one_open_per_candidate"

    set_lock("off")
    make_due(include_held=True)
    run_worker()
    assert hire(admin_conn, hid)["status"] == "sent"
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (cand,)).fetchone()[0] == 1
    rows = [text for text in hire_rows(text_of(client.get("/hires"))).values() if row["name"] in text]
    assert len(rows) == 1 and "sent" in rows[0]
    flow = [n for n in hire_events(admin_conn, hid)
            if n in {"hire_rejected", "hire_validated", "handoff_held", "handoff_released", "handoff_sent"}]
    assert flow == ["hire_rejected", "hire_validated", "handoff_held", "handoff_released", "handoff_sent"]
