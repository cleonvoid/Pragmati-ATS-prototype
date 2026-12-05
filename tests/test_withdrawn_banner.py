"""C-06-001: acceptance tests for row 06, show a pod its withdrawn submittals (SPEC-06).

AC-06-01 to 08 (with 05b, 05c and 06b), AC-06-11 (the 200-row cap) and AC-06-12 (window and order on the raw
timestamptz). AC-06-09 (full suite and proof scripts) and AC-06-10 (browser) are checked at PROOF.

Two kinds of test:
- **flow** tests (`bench`): Pod A really places the collision engineer ERP-ENG-136 (seeded active in Pod A and Pod B),
  and the pages are read through the web client;
- **core** tests (`fresh_db`): withdrawals are planted as admin (a `withdrawn` submittal plus its `submittal_withdrawn`
  event), then `placements.withdrawn_for_my_pod` is called as the app role, the way `tenant_tx` sets it up.

`withdrawn_for_my_pod` and the config helpers are imported inside each test, so this file is collected before they exist
and each test fails on its own.

Name keywords for `pytest -k`: banner, list, scope, window, order, cap, cancel, restore, empty.
"""

import html
import inspect
import logging
import re
import uuid
from pathlib import Path

from conftest import (engineer_id, events_named, hire, login, place, roll_off, run_worker, set_fail_next, set_persona,
                      submittals_of)

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "app" / "web" / "templates"
BANNER_TEMPLATE = TEMPLATES / "pool.html"
LIST_TEMPLATE = TEMPLATES / "pool_withdrawn.html"
ROW_TEXT = "Withdrawn when another pod placed this candidate"
CAPPED_TEXT = "Showing latest 200"
EMPTY_TEXT = "No withdrawn submittals."
VN_TIME = "to_char(%s at time zone 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD HH24:MI')"
POD_IDS = re.compile(r"\bpod-[abc]\b")
POD_WORDS = re.compile(r"\bpod [abc]\b", re.IGNORECASE)
PAYLOAD_KEYS = ("submittal_id", "pod_id", "hire_id", "candidate_id", "tenant_context", "ui_trigger")


# Helpers --------------------------------------------------------------------------------------------------------


def main_of(page: str) -> str:
    """The page inside <main>: no header (its persona picker lists every pod) and no event console."""
    match = re.search(r"<main>(.*?)</main>", page, re.DOTALL)
    assert match, "page has no <main>"
    return html.unescape(match.group(1))


def banner(client, persona: str) -> dict | None:
    """The withdrawn banner on `GET /pool` as `persona`: {count, text, tag, html}, or None when it isn't rendered."""
    login(client, persona)
    r = client.get("/pool")
    assert r.status_code == 200, r.status_code
    page = main_of(r.text)
    match = re.search(r"<(\w+)([^>]*\bdata-withdrawn-banner\b[^>]*)>(.*?)</\1>", page, re.DOTALL)
    if not match:
        return None
    count = re.search(r'data-count="(\d+)"', match.group(2))
    assert count, "the banner has no data-count"
    text = " ".join(re.sub(r"<[^>]+>", " ", match.group(3)).split())
    return {"count": int(count.group(1)), "text": text, "tag": match.group(2), "html": match.group(0)}


def banner_count(client, persona: str) -> int:
    b = banner(client, persona)
    return 0 if b is None else b["count"]


def withdrawn_page(client, persona: str) -> str:
    """`GET /pool/withdrawn` as `persona`, the <main> part."""
    login(client, persona)
    r = client.get("/pool/withdrawn")
    assert r.status_code == 200, f"/pool/withdrawn answered {r.status_code}"
    page = main_of(r.text)
    assert "data-withdrawn-list" in page, "the list page has no data-withdrawn-list"
    return page


def list_rows(page: str) -> list[str]:
    """Each `data-withdrawn-row` element's HTML, in page order."""
    return [m.group(0) for m in re.finditer(r"<(\w+)[^>]*\bdata-withdrawn-row\b[^>]*>.*?</\1>", page, re.DOTALL)]


def text_of(fragment: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", fragment).split())


def mine(app_conn, pod: str, days: int = 14, tenant: str = "silico"):
    """`withdrawn_for_my_pod` as the app role with this tenant and pod set (as tenant_tx sets them)."""
    from app.core.placements import withdrawn_for_my_pod

    with app_conn.transaction():
        set_persona(app_conn, tenant, pod, "recruiter")
        return withdrawn_for_my_pod(app_conn, days)


def silico_candidates(admin_conn, n: int) -> list[str]:
    rows = admin_conn.execute(
        "select id::text from candidates where tenant_id = 'silico' order by full_name, id limit %s", (n,)).fetchall()
    assert len(rows) == n
    return [r[0] for r in rows]


def plant_withdrawal(admin_conn, candidate_id: str, pod: str, ago: str = "0 seconds", submittal_id: str | None = None,
                     event_pod: str | None = None, at: str | None = None) -> str:
    """As admin: a `withdrawn` submittal of `pod` and its `submittal_withdrawn` event, dated `now() - ago` (or the SQL
    expression `at`). `event_pod` puts another pod in the event's properties and tenant_context. Returns the submittal id."""
    sid = submittal_id or str(uuid.uuid4())
    admin_conn.execute(
        "insert into submittals (id, tenant_id, candidate_id, pod_id, status) values (%s, 'silico', %s, %s, 'withdrawn')",
        (sid, candidate_id, pod))
    plant_event(admin_conn, sid, candidate_id, event_pod or pod, ago=ago, at=at)
    return sid


def plant_event(admin_conn, submittal_id: str, candidate_id: str, pod: str, ago: str = "0 seconds",
                at: str | None = None) -> None:
    ts = at or "now() - %(ago)s::interval"
    admin_conn.execute(
        f"""
        insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties, ts)
        values ('silico', 'submittal_withdrawn', 'planted',
                jsonb_build_object('tenant_id', 'silico', 'pod_id', %(pod)s::text, 'role', 'recruiter'),
                jsonb_build_object('submittal_id', %(sid)s::text, 'candidate_id', %(cid)s::text, 'pod_id', %(pod)s::text),
                {ts})
        """,
        {"pod": pod, "sid": submittal_id, "cid": candidate_id, "ago": ago})


def event_time(admin_conn, event_id: int) -> str:
    return admin_conn.execute(f"select {VN_TIME % 'ts'} from events where id = %s", (event_id,)).fetchone()[0]


def withdrawal_event_ids(admin_conn, submittal_id: str) -> list[int]:
    rows = admin_conn.execute(
        "select id from events where event_name = 'submittal_withdrawn' and properties->>'submittal_id' = %s order by id",
        (submittal_id,)).fetchall()
    return [r[0] for r in rows]


def submittal_id_of(admin_conn, candidate_id: str, pod: str) -> str:
    return str(admin_conn.execute(
        "select id from submittals where candidate_id = %s and pod_id = %s order by created_at desc limit 1",
        (candidate_id, pod)).fetchone()[0])


def place_136(client, admin_conn) -> tuple[str, str]:
    """Pod A records a placement of ERP-ENG-136, which withdraws Pod B's active submittal. Returns (candidate, hire)."""
    cid = engineer_id(admin_conn, "ERP-ENG-136")
    login(client, "silico_pod_a")
    r = place(client, cid)
    assert r.status_code == 303, r.text
    hid = str(admin_conn.execute(
        "select id from hires where candidate_id = %s order by created_at desc limit 1", (cid,)).fetchone()[0])
    return cid, hid


def event_count(admin_conn) -> int:
    return admin_conn.execute("select count(*) from events").fetchone()[0]


# AC-06-01, 02: the real flow ------------------------------------------------------------------------------------


def test_withdrawn_banner_pod_b_sees_one_after_pod_a_places_the_collision_engineer(bench, client, admin_conn):
    place_136(client, admin_conn)
    b = banner(client, "silico_pod_b")
    assert b is not None, "Pod B's Pool has no data-withdrawn-banner"
    assert b["count"] == 1
    assert "1 of your pod's submittals were withdrawn in the last 14 days" in b["text"], b["text"]
    assert 'href="/pool/withdrawn"' in b["html"], "the banner links to /pool/withdrawn"
    assert "hx-" not in b["html"], "the banner is rendered on page load: no hx-* attributes, no polling"


def test_withdrawn_list_pod_b_sees_the_engineer_with_the_event_time_and_no_pod(bench, client, admin_conn):
    cid, _ = place_136(client, admin_conn)
    sid = submittal_id_of(admin_conn, cid, "pod-b")
    [event_id] = withdrawal_event_ids(admin_conn, sid)

    page = withdrawn_page(client, "silico_pod_b")
    rows = list_rows(page)
    assert len(rows) == 1, f"{len(rows)} data-withdrawn-row"
    assert f'href="/candidates/{cid}"' in rows[0], "the row links to the candidate"
    assert event_time(admin_conn, event_id) in text_of(rows[0]), "the row shows the event's time in Vietnam time"
    assert not POD_IDS.search(page.replace("pod-b", "")), "the list names another pod's id"
    assert "pod-a" not in page and "pod-c" not in page


# AC-06-03: nobody else -------------------------------------------------------------------------------------------


def test_withdrawn_scope_no_other_pod_or_tenant_sees_the_banner_or_rows(bench, client, admin_conn):
    place_136(client, admin_conn)
    assert banner_count(client, "silico_pod_b") == 1, "Pod B must see it (else the negatives below prove nothing)"
    assert len(list_rows(withdrawn_page(client, "silico_pod_b"))) == 1
    for persona in ("silico_pod_a", "silico_pod_c", "cb_recruiter", "cb_hr_exec"):
        assert banner(client, persona) is None, f"{persona} sees a withdrawn banner"
        page = withdrawn_page(client, persona)
        assert list_rows(page) == [], f"{persona} sees withdrawn rows"
        assert EMPTY_TEXT in page, f"{persona}'s empty list doesn't say '{EMPTY_TEXT}'"


# AC-06-04: the window comes from config ---------------------------------------------------------------------------


def test_withdrawn_window_15_days_listed_not_counted_13_days_counted(fresh_db, admin_conn, app_conn):
    old, recent = silico_candidates(admin_conn, 2)
    plant_withdrawal(admin_conn, old, "pod-b", ago="15 days")
    plant_withdrawal(admin_conn, recent, "pod-b", ago="13 days")
    count, rows, capped = mine(app_conn, "pod-b", 14)
    assert count == 1
    assert [r.candidate_id for r in rows] == [recent, old], "both listed, newest first"
    assert capped is False
    assert mine(app_conn, "pod-b", 30)[0] == 2
    assert mine(app_conn, "pod-b", 10)[0] == 0


def test_withdrawn_window_changing_the_config_changes_the_count_and_the_text(fresh_db, client, admin_conn, monkeypatch):
    from app.config import tenants

    old, recent = silico_candidates(admin_conn, 2)
    plant_withdrawal(admin_conn, old, "pod-b", ago="15 days")
    plant_withdrawal(admin_conn, recent, "pod-b", ago="13 days")
    assert tenants.withdrawn_banner_days("silico") == 14
    b = banner(client, "silico_pod_b")
    assert b and b["count"] == 1 and "in the last 14 days" in b["text"]

    monkeypatch.setitem(tenants.TENANTS["silico"], "withdrawn_banner_days", 30)
    b = banner(client, "silico_pod_b")
    assert b and b["count"] == 2 and "2 of your pod's submittals were withdrawn in the last 30 days" in b["text"], b

    monkeypatch.setitem(tenants.TENANTS["silico"], "withdrawn_banner_days", 10)
    assert banner(client, "silico_pod_b") is None, "nothing within 10 days: no banner"
    assert len(list_rows(withdrawn_page(client, "silico_pod_b"))) == 2, "the list keeps everything"


def test_withdrawn_window_no_14_hard_coded_in_the_templates_or_the_core():
    from app.core import placements

    assert LIST_TEMPLATE.exists(), f"{LIST_TEMPLATE.name} doesn't exist yet"
    for path in (BANNER_TEMPLATE, LIST_TEMPLATE):
        assert not re.search(r"\b14\b", path.read_text(encoding="utf-8")), f"14 is hard-coded in {path.name}"
    assert not re.search(r"\b14\b", inspect.getsource(placements.withdrawn_for_my_pod)), "14 is hard-coded in the core"


# AC-06-05: an own Cancel doesn't count ----------------------------------------------------------------------------


def test_withdrawn_cancel_pod_a_cancelling_its_own_placement_counts_nothing_for_pod_a(bench, client, admin_conn, app_conn):
    set_fail_next("on")
    cid, hid = place_136(client, admin_conn)
    run_worker(skip_backoff=True)
    assert hire(admin_conn, hid)["status"] == "failed"
    login(client, "silico_pod_a")
    assert client.post(f"/hires/{hid}/cancel", follow_redirects=False).status_code == 200
    assert submittals_of(admin_conn, cid) == {"pod-a": "withdrawn", "pod-b": "withdrawn"}

    assert mine(app_conn, "pod-a")[0] == 0, "Pod A's own Cancel counted as a withdrawal"
    assert banner(client, "silico_pod_a") is None
    assert list_rows(withdrawn_page(client, "silico_pod_a")) == []
    # KL-06-04: another pod's Cancel restores nothing, so Pod B's withdrawal stays counted.
    assert mine(app_conn, "pod-b")[0] == 1


# AC-06-05b: the future restore ------------------------------------------------------------------------------------


def test_withdrawn_restore_drops_out_and_a_second_withdrawal_shows_once_at_its_own_time(bench, client, admin_conn,
                                                                                        app_conn):
    cid, _ = place_136(client, admin_conn)
    run_worker()  # the hire is sent, so it no longer blocks a second placement
    sid = submittal_id_of(admin_conn, cid, "pod-b")
    [first] = withdrawal_event_ids(admin_conn, sid)
    admin_conn.execute("update events set ts = now() - interval '3 days' where id = %s", (first,))
    assert mine(app_conn, "pod-b")[0] == 1

    # (a) The restore no app path does yet (CL-10, parked): the engineer rolls off (Pod A's submittal ends, the
    # candidate is available), then Pod B's submittal is put back to active as admin.
    assert roll_off("ERP-ENG-136").status_code in (200, 303)
    run_worker()
    admin_conn.execute("update submittals set status = 'active' where id = %s", (sid,))
    assert mine(app_conn, "pod-b") == (0, [], False)
    assert banner(client, "silico_pod_b") is None
    assert list_rows(withdrawn_page(client, "silico_pod_b")) == []

    # (b) Pod A places again: the same submittal is withdrawn a second time.
    place_136(client, admin_conn)
    ids = withdrawal_event_ids(admin_conn, sid)
    assert len(ids) == 2 and ids[0] == first
    count, rows, _ = mine(app_conn, "pod-b")
    assert count == 1 and len(rows) == 1
    assert rows[0].withdrawn_at == event_time(admin_conn, ids[1]), "the latest event's time"
    assert rows[0].withdrawn_at != event_time(admin_conn, first)
    page_rows = list_rows(withdrawn_page(client, "silico_pod_b"))
    assert len(page_rows) == 1 and event_time(admin_conn, ids[1]) in text_of(page_rows[0])


# AC-06-05c: scope on the submittal, never the event ---------------------------------------------------------------


def test_withdrawn_scope_comes_from_the_submittal_not_the_event(fresh_db, admin_conn, app_conn):
    [cid] = silico_candidates(admin_conn, 1)
    plant_withdrawal(admin_conn, cid, "pod-a", event_pod="pod-b")  # Pod A's submittal; the event says pod-b
    assert mine(app_conn, "pod-b")[:2] == (0, []), "Pod B counted an event that names it but isn't its submittal"
    count, rows, _ = mine(app_conn, "pod-a")
    assert count == 1 and [r.candidate_id for r in rows] == [cid]


# AC-06-06, 06b: fail closed, and no pod from the request ----------------------------------------------------------


def test_withdrawn_empty_tenant_or_pod_setting_returns_nothing(fresh_db, admin_conn, app_conn):
    [cid] = silico_candidates(admin_conn, 1)
    plant_withdrawal(admin_conn, cid, "pod-b")
    assert mine(app_conn, "pod-b")[0] == 1, "the planted withdrawal is visible with a full context"
    assert mine(app_conn, "pod-b", tenant="") == (0, [], False)
    assert mine(app_conn, "") == (0, [], False)


def test_withdrawn_scope_a_pod_in_the_query_or_a_header_is_ignored(fresh_db, client, admin_conn):
    b_cand, a_cand = silico_candidates(admin_conn, 2)
    plant_withdrawal(admin_conn, b_cand, "pod-b")
    plant_withdrawal(admin_conn, a_cand, "pod-a")
    login(client, "silico_pod_b")
    headers = {"X-Pod-Id": "pod-a"}
    r = client.get("/pool", params={"pod_id": "pod-a", "pod": "pod-a"}, headers=headers)
    assert r.status_code == 200
    assert re.search(r'data-withdrawn-banner[^>]*data-count="1"|data-count="1"[^>]*data-withdrawn-banner', r.text)
    r = client.get("/pool/withdrawn", params={"pod_id": "pod-a"}, headers=headers)
    assert r.status_code == 200
    rows = list_rows(main_of(r.text))
    assert len(rows) == 1 and f"/candidates/{b_cand}" in rows[0]
    assert f"/candidates/{a_cand}" not in r.text, "Pod A's withdrawal reached Pod B"


# AC-06-07: the time is the event's, not updated_at ----------------------------------------------------------------


def test_withdrawn_order_updated_at_is_not_the_withdrawal_time(fresh_db, admin_conn, app_conn):
    [cid] = silico_candidates(admin_conn, 1)
    sid = plant_withdrawal(admin_conn, cid, "pod-b", ago="2 days")
    before = mine(app_conn, "pod-b")
    admin_conn.execute("update submittals set updated_at = now() - interval '30 days' where id = %s", (sid,))
    assert mine(app_conn, "pod-b") == before
    assert before[0] == 1


# AC-06-08: no cookie, no writes, logs, wording, nothing leaked ---------------------------------------------------


def test_withdrawn_list_no_cookie_is_401_on_both_pages(client):
    assert client.get("/pool").status_code == 401
    assert client.get("/pool/withdrawn").status_code == 401


def test_withdrawn_list_pages_write_no_event_and_log_their_route_templates(bench, client, admin_conn, caplog):
    place_136(client, admin_conn)
    login(client, "silico_pod_b")
    caplog.set_level(logging.INFO, logger="app.access")
    caplog.clear()
    before = event_count(admin_conn)
    assert client.get("/pool").status_code == 200
    assert client.get("/pool/withdrawn").status_code == 200
    assert client.get("/pool/withdrawn", params={"pod_id": "pod-a", "days": "1"}).status_code == 200
    assert event_count(admin_conn) == before, "opening the pages wrote an event"
    lines = [r.getMessage() for r in caplog.records if r.name == "app.access"]
    assert any("route=/pool " in line for line in lines), lines
    assert len([line for line in lines if "route=/pool/withdrawn " in line]) == 2, lines
    logged = "\n".join(lines)
    assert "?" not in logged and "pod-a" not in logged and "days=" not in logged, "a query string reached the log"


def test_withdrawn_list_why_is_the_tenant_config_text_and_pages_hold_no_ids(bench, client, admin_conn):
    from app.config.tenants import withdrawn_row_text

    assert withdrawn_row_text("silico") == ROW_TEXT
    for path in TEMPLATES.glob("*.html"):
        assert ROW_TEXT not in path.read_text(encoding="utf-8"), f"the row text is a literal in {path.name}"

    cid, hid = place_136(client, admin_conn)
    sid = submittal_id_of(admin_conn, cid, "pod-b")
    [event] = events_named(admin_conn, "submittal_withdrawn", submittal_id=sid)
    page = withdrawn_page(client, "silico_pod_b")
    [row] = list_rows(page)
    assert ROW_TEXT in text_of(row)

    login(client, "silico_pod_b")
    pool_page = main_of(client.get("/pool").text)
    for name, text in (("/pool", pool_page), ("/pool/withdrawn", page)):
        assert not POD_IDS.search(text), f"{name} holds a pod id"
        assert not POD_WORDS.search(text), f"{name} names a pod"
        assert hid not in text and sid not in text, f"{name} holds the hire id or the submittal id"
        for key in (*PAYLOAD_KEYS, *event.keys()):
            assert key not in text, f"{name} holds the event key {key!r}"


# AC-06-11: the cap -------------------------------------------------------------------------------------------------


def plant_many(admin_conn, candidate_id: str, pod: str, minutes: range) -> None:
    """One withdrawn submittal per minute in `minutes`, dated `now() - m minutes`, each with its event."""
    for m in minutes:
        plant_withdrawal(admin_conn, candidate_id, pod, ago=f"{m} minutes")


def test_withdrawn_cap_200_rows_newest_first_with_an_exact_count(fresh_db, client, admin_conn, app_conn):
    from app.core.placements import WITHDRAWN_LIST_LIMIT

    assert WITHDRAWN_LIST_LIMIT == 200
    [cid] = silico_candidates(admin_conn, 1)
    plant_many(admin_conn, cid, "pod-b", range(1, 201))
    count, rows, capped = mine(app_conn, "pod-b")
    assert (count, len(rows), capped) == (200, 200, False)
    assert CAPPED_TEXT not in withdrawn_page(client, "silico_pod_b")

    plant_many(admin_conn, cid, "pod-b", range(201, 202))  # the oldest one, 201 minutes ago
    count, rows, capped = mine(app_conn, "pod-b")
    assert (count, len(rows), capped) == (201, 200, True)
    planted = [r[0] for r in admin_conn.execute(
        f"select {VN_TIME % 'ts'} from events where event_name = 'submittal_withdrawn' order by ts desc").fetchall()]
    assert len(planted) == 201 and len(set(planted)) == 201, "one planted time per minute"
    assert [r.withdrawn_at for r in rows] == planted[:200], "the newest 200, newest first; the oldest is left out"

    assert banner_count(client, "silico_pod_b") == 201, "the banner count is exact past the cap"
    page = withdrawn_page(client, "silico_pod_b")
    assert len(list_rows(page)) == 200
    capped_note = re.search(r"<(\w+)[^>]*\bdata-withdrawn-capped\b[^>]*>(.*?)</\1>", page, re.DOTALL)
    assert capped_note and CAPPED_TEXT in text_of(capped_note.group(2))


# AC-06-12: the raw timestamptz, never the display string ----------------------------------------------------------


def test_withdrawn_order_different_months_newest_first(fresh_db, admin_conn, app_conn):
    older, newer = silico_candidates(admin_conn, 2)
    plant_withdrawal(admin_conn, older, "pod-b", ago="40 days")
    plant_withdrawal(admin_conn, newer, "pod-b", ago="5 days")
    count, rows, _ = mine(app_conn, "pod-b")
    assert [r.candidate_id for r in rows] == [newer, older]
    assert count == 1


def test_withdrawn_order_same_minute_uses_the_timestamp_not_the_string(fresh_db, admin_conn, app_conn):
    """Equal display strings: a sort on the string falls to `s.id` ascending and lists the older first. The newer
    withdrawal is given the submittal id that sorts last, so only a sort on the timestamp gets it right."""
    older, newer = silico_candidates(admin_conn, 2)
    minute = "date_trunc('minute', now()) - interval '1 hour'"
    plant_withdrawal(admin_conn, older, "pod-b", submittal_id="00000000-0000-4000-8000-000000000001",
                     at=f"{minute} + interval '10 seconds'")
    plant_withdrawal(admin_conn, newer, "pod-b", submittal_id="ffffffff-ffff-4fff-bfff-ffffffffffff",
                     at=f"{minute} + interval '40 seconds'")
    _, rows, _ = mine(app_conn, "pod-b")
    assert rows[0].withdrawn_at == rows[1].withdrawn_at, "the two display strings are equal (else this proves nothing)"
    assert [r.candidate_id for r in rows] == [newer, older], "the newer withdrawal first, by its timestamp"


def test_withdrawn_window_edge_one_minute_inside_counts_one_minute_outside_doesnt(fresh_db, admin_conn, app_conn):
    inside, outside = silico_candidates(admin_conn, 2)
    plant_withdrawal(admin_conn, inside, "pod-b", at="now() - interval '14 days' + interval '1 minute'")
    plant_withdrawal(admin_conn, outside, "pod-b", at="now() - interval '14 days' - interval '1 minute'")
    count, rows, _ = mine(app_conn, "pod-b")
    assert count == 1
    assert [r.candidate_id for r in rows] == [inside, outside], "both listed"


# The whole document, not just the text: no id in any attribute or URL (Hoang, Dec 6) ---------------------------------

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
PERSONA_PICKER = re.compile(r'<select id="persona-picker".*?</select>', re.DOTALL)


def whole_document_problems(page: str, allowed_candidate_id: str | None) -> list[str]:
    """Everything wrong with a full HTML page (header and all). The dev persona picker (a select that lists every
    persona on every page, since row 00) is cut out first; nothing else is skipped. Any UUID other than the one
    candidate's id, any pod id, and any hx-*, data-* or hidden-input value that isn't plain is a problem."""
    page = PERSONA_PICKER.sub("", page)
    problems = [f"id {u} in the page" for u in set(UUID.findall(page)) if u != allowed_candidate_id]
    problems += [f"pod id {m}" for m in POD_IDS.findall(page)]
    problems += [f"pod name {m}" for m in POD_WORDS.findall(page)]
    for name, value in re.findall(r'\b(hx-[\w:-]+|data-[\w-]+)="([^"]*)"', page):
        if name == "data-count":
            assert value.isdigit(), f"data-count is not a number: {value!r}"
        elif UUID.search(value) or POD_IDS.search(value):
            problems.append(f"{name}={value!r}")
    problems += [f"hidden input {m}" for m in re.findall(r"<input[^>]*type=\"hidden\"[^>]*>", page)]
    for href in re.findall(r'(?:href|src|action)="([^"]*)"', page):
        if UUID.search(href) and href != f"/candidates/{allowed_candidate_id}":
            problems.append(f"url {href}")
    return problems


def test_withdrawn_html_whole_document_holds_no_ids_in_attributes_or_urls(bench, client, admin_conn):
    cid, hid = place_136(client, admin_conn)
    sid = submittal_id_of(admin_conn, cid, "pod-b")
    for path in ("/pool", "/pool/withdrawn"):
        login(client, "silico_pod_b")
        raw = client.get(path).text
        assert whole_document_problems(raw, cid) == [], path
        assert hid not in raw and sid not in raw, f"{path} holds the hire id or the submittal id"
    # The banner itself: no hx-* at all, and the only link is /pool/withdrawn; the list's only ids are candidate links.
    b = banner(client, "silico_pod_b")
    assert b and re.findall(r'href="([^"]*)"', b["html"]) == ["/pool/withdrawn"]


def test_withdrawn_html_the_whole_document_check_can_fail():
    """Planted violations: the check above would catch a submittal id, a pod id in a data-* value, a hidden input and
    an id in a URL, so a pass means something."""
    cid = str(uuid.uuid4())
    clean = f'<main><a href="/candidates/{cid}">x</a><p data-count="1">1</p></main>'
    assert whole_document_problems(clean, cid) == []
    for bad in (f'<p data-x="{uuid.uuid4()}">', '<p data-x="pod-a">', '<input type="hidden" name="a" value="b">',
                f'<a href="/hires/{uuid.uuid4()}">', f"<p>{uuid.uuid4()}</p>", '<td hx-get="/x" data-y="pod-b">'):
        assert whole_document_problems(clean + bad, cid), f"not caught: {bad}"


# The window is config only (Hoang, Dec 6) -------------------------------------------------------------------------


def test_withdrawn_window_no_query_parameter_can_change_it(fresh_db, client, admin_conn):
    old, recent = silico_candidates(admin_conn, 2)
    plant_withdrawal(admin_conn, old, "pod-b", ago="15 days")
    plant_withdrawal(admin_conn, recent, "pod-b", ago="13 days")
    login(client, "silico_pod_b")
    for params in ({}, {"days": "1"}, {"since_days": "1"}, {"since": "1"}, {"window": "1"}, {"days": "365", "since_days": "365"}):
        page = client.get("/pool", params=params).text
        assert 'data-count="1"' in page and "in the last 14 days" in page, params


# The plan's shape, not its speed (Hoang, Dec 6) ----------------------------------------------------------------------


def plan_nodes(node: dict):
    yield node
    for child in node.get("Plans", []):
        yield from plan_nodes(child)


def test_withdrawn_plan_events_is_not_scanned_once_per_submittal(fresh_db, admin_conn, app_conn):
    """EXPLAIN (ANALYZE) of the real statement on a loaded fixture: every plan node that reads `events` runs once. The
    first version of the query asked for each submittal's latest event in a lateral subquery, so `events` was scanned
    once per withdrawn submittal (285 ms at 201 submittals and 50,205 events, PLAN-06 PROOF notes). No timing is
    asserted: a slow machine can't fail this, and a per-submittal scan can't pass it."""
    from app.core.placements import WITHDRAWN_SQL

    [cid] = silico_candidates(admin_conn, 1)
    plant_many(admin_conn, cid, "pod-b", range(1, 61))  # 60 withdrawn submittals, each with its event
    admin_conn.execute(
        """insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties)
           select 'silico', 'pool_search', 'noise', '{"tenant_id":"silico","pod_id":"pod-a","role":"recruiter"}', '{"results": 3}'
             from generate_series(1, 20000)""")
    admin_conn.execute("analyze events")
    admin_conn.execute("analyze submittals")

    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-b", "recruiter")
        (reports,) = app_conn.execute("explain (analyze, format json) " + WITHDRAWN_SQL, {"since": 14, "limit": 200}).fetchone()
    report = reports[0]
    nodes = [n for n in plan_nodes(report["Plan"]) if n.get("Relation Name") == "events"]
    assert nodes, "the plan never reads `events`: this check would prove nothing"
    per_submittal = [(n["Node Type"], n["Actual Loops"]) for n in nodes if n["Actual Loops"] != 1]
    assert per_submittal == [], f"`events` is read more than once (once per submittal?): {per_submittal}"
