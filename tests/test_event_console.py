"""C-04-001: the event console (ROADMAP-01 row 04).

Events are emitted straight through emit() here: no flow emits events until row 01.
Marker values (900000+, 777777, 666666) make this test's events easy to find among
events other tests have written.
"""

import html
import re

import psycopg

from conftest import admin_dsn, login, set_persona


def emit_search(app_conn, tenant, pod, results):
    from app.core.events import emit

    with app_conn.transaction():
        set_persona(app_conn, tenant, pod, "recruiter")
        emit(app_conn, "pool_search", "search_button", {"latency_ms": 12, "pods_covered": 3, "results": results})


def test_console_shows_an_emitted_event(client, app_conn):
    emit_search(app_conn, "silico", "pod-a", 123456)
    login(client, "silico_pod_a")
    r = client.get("/events/recent")
    assert r.status_code == 200
    text = html.unescape(r.text)  # Jinja escapes quotes as &#34;; the browser shows them as "
    assert "pool_search" in text and "search_button" in text
    assert '"results": 123456' in text
    assert '"tenant_id": "silico"' in text and '"pod_id": "pod-a"' in text
    assert "<html" not in text.lower(), "a fragment, not a page"


def test_console_newest_twenty_first(client, app_conn):
    for i in range(25):
        emit_search(app_conn, "silico", "pod-b", 900_000 + i)
    login(client, "silico_pod_a")
    text = html.unescape(client.get("/events/recent").text)
    shown = [int(n) for n in re.findall(r'"results": (9000\d\d)', text)]
    assert shown == list(range(900_024, 900_004, -1)), "the 20 newest, newest first"
    assert text.count("pool_search") == 20


def test_console_is_tenant_scoped(client, app_conn):
    emit_search(app_conn, "silico", "pod-c", 777777)
    emit_search(app_conn, "carbon_bank", "cb-ta", 666666)
    login(client, "silico_pod_b")
    silico = client.get("/events/recent").text
    login(client, "cb_recruiter")
    carbon = client.get("/events/recent").text
    assert "777777" in silico and "666666" not in silico
    assert "666666" in carbon and "777777" not in carbon


def test_console_signed_out_is_a_small_401_fragment(client):
    client.cookies.clear()
    r = client.get("/events/recent")
    assert r.status_code == 401
    assert "Signed out" in r.text
    assert 'name="persona"' not in r.text and "pool_search" not in r.text
    assert "<html" not in r.text.lower()


def test_console_panel_on_signed_in_pages_only(client):
    client.cookies.clear()
    login_page = client.get("/login").text
    assert 'hx-get="/events/recent"' not in login_page
    login(client, "silico_pod_a")
    home = client.get("/").text
    assert 'hx-get="/events/recent"' in home
    assert 'hx-trigger="load, every 2s"' in home


def test_console_escapes_html(client):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        event_id = conn.execute(
            "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) "
            "values ('silico', 'planted', 'pytest', '{}', '{\"x\": \"<script>alert(1)</script>\"}') returning id"
        ).fetchone()[0]
        try:
            login(client, "silico_pod_a")
            text = client.get("/events/recent").text
            assert "<script>alert(1)</script>" not in text
            assert "&lt;script&gt;" in text
        finally:
            conn.execute("delete from events where id = %s", (event_id,))


# SPEC-01 FR-01-11 / AC-01-24: the console redacts at read time -------------------------------
# Other pods' ids show as "another-pod". A candidate_id the viewer can't see (exec_band_L9, another
# tenant, or no such candidate) shows as "hidden", so the console can't confirm a hidden candidate exists.
# The stored events are never changed.

import json
import uuid

from psycopg.types.json import Jsonb

from conftest import engineer_id, l9_record


def plant(conn, tenant, name, pod, role, props):
    """Insert an event as if emit() had, with a given pod and role in its context. Returns its id."""
    context = {"tenant_id": tenant, "pod_id": pod, "role": role}
    return conn.execute(
        "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) "
        "values (%s, %s, 'pytest', %s, %s) returning id",
        (tenant, name, Jsonb(context), Jsonb(props)),
    ).fetchone()[0]


def console(client):
    """(page text, the events shown as parsed JSON, newest first)."""
    page = html.unescape(client.get("/events/recent").text)
    return page, [json.loads(block) for block in re.findall(r"<pre>(.*?)</pre>", page, re.DOTALL)]


def test_console_shows_other_pods_as_another_pod_and_keeps_stored_events(client):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        cid = engineer_id(conn, "ERP-ENG-136")
        ids = [
            plant(conn, "silico", "contact_logged", "pod-a", "recruiter", {"candidate_id": cid, "pod_id": "pod-a"}),
            plant(conn, "silico", "pod_note_added", "pod-b", "recruiter", {"candidate_id": cid}),
            plant(conn, "silico", "submittal_withdrawn", "pod-c", "recruiter",
                  {"submittal_id": str(uuid.uuid4()), "candidate_id": cid, "pod_id": "pod-c"}),
        ]
        try:
            login(client, "silico_pod_b")
            page, shown = console(client)
            withdrawn, note, contact = shown[:3]  # newest first
            assert contact["tenant_context"]["pod_id"] == "another-pod" and contact["properties"]["pod_id"] == "another-pod"
            assert note["tenant_context"]["pod_id"] == "pod-b", "Pod B's own events keep its id"
            assert withdrawn["tenant_context"]["pod_id"] == "another-pod" and withdrawn["properties"]["pod_id"] == "another-pod"
            assert contact["properties"]["candidate_id"] == cid, "a candidate Pod B can see is shown as it is"
            assert "pod-a" not in page and "pod-c" not in page, "no other pod's id anywhere in the console"

            login(client, "silico_pod_a")
            _, shown = console(client)
            assert shown[2]["tenant_context"]["pod_id"] == "pod-a" and shown[2]["properties"]["pod_id"] == "pod-a"
            assert shown[1]["tenant_context"]["pod_id"] == "another-pod"

            stored = conn.execute(
                "select tenant_context->>'pod_id', properties->>'pod_id' from events where id = any(%s) order by id", (ids,)
            ).fetchall()
            assert stored == [("pod-a", "pod-a"), ("pod-b", None), ("pod-c", "pod-c")], "redaction never touches stored events"
        finally:
            conn.execute("delete from events where id = any(%s)", (ids,))


def test_console_hides_candidate_ids_the_viewer_cannot_see(client):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        l9_id = str(l9_record(conn)[0])
        visible = str(conn.execute(
            "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' limit 1"
        ).fetchone()[0])
        nobody = str(uuid.uuid4())  # no such candidate
        ids = [
            plant(conn, "carbon_bank", "contact_logged", "cb-ta", "hr_exec", {"candidate_id": l9_id, "pod_id": "cb-ta"}),
            plant(conn, "carbon_bank", "pod_note_added", "cb-ta", "recruiter", {"candidate_id": visible}),
            plant(conn, "carbon_bank", "pod_note_added", "cb-ta", "recruiter", {"candidate_id": nobody}),
        ]
        try:
            login(client, "cb_recruiter")
            page, shown = console(client)
            missing, ordinary, hr_contact = shown[:3]
            assert hr_contact["properties"]["candidate_id"] == "hidden"
            assert missing["properties"]["candidate_id"] == "hidden", "an unknown id looks exactly like a hidden one"
            assert ordinary["properties"]["candidate_id"] == visible
            assert l9_id not in page and nobody not in page
            assert hr_contact["properties"]["pod_id"] == "cb-ta", "same pod as the viewer: not redacted"

            login(client, "cb_hr_exec")
            _, shown = console(client)
            assert shown[2]["properties"]["candidate_id"] == l9_id, "the HR exec may see the L9 candidate"
            assert shown[0]["properties"]["candidate_id"] == "hidden", "but a candidate that does not exist stays hidden"

            stored = conn.execute("select properties->>'candidate_id' from events where id = any(%s) order by id", (ids,)).fetchall()
            assert stored == [(l9_id,), (visible,), (nobody,)]
        finally:
            conn.execute("delete from events where id = any(%s)", (ids,))


def test_console_hides_review_row_ids_from_pods_that_did_not_upload_the_job(fresh_db, client):
    """SPEC-05 FR-05-15 / AC-05-15: a row id is shown only to the pod that uploaded its job; anyone else sees "hidden"."""
    from conftest import make_people, run_worker, topdev_csv, upload_ok

    login(client, "silico_pod_a")
    job_id = upload_ok(client, "topdev", topdev_csv([{"name": "", "email": "", "phone": ""}, *make_people(1)]), "rows.csv")
    run_worker()
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        row_id = str(conn.execute("select id from import_rows where job_id = %s and row_no = 1", (job_id,)).fetchone()[0])
        plant(conn, "silico", "import_row_discarded", "pod-a", "recruiter", {"job_id": job_id, "row_id": row_id})
        plant(conn, "silico", "import_row_fixed", "", "system", {"job_id": job_id, "row_id": row_id, "outcome": "created"})

    page, shown = console(client)
    fixed, discarded = shown[:2]
    assert fixed["properties"]["row_id"] == row_id and discarded["properties"]["row_id"] == row_id, "Pod A uploaded it"

    login(client, "silico_pod_b")
    page, shown = console(client)
    fixed, discarded = shown[:2]
    assert fixed["properties"]["row_id"] == "hidden" and discarded["properties"]["row_id"] == "hidden"
    assert row_id not in page


# AC-02-32: the console starts at the latest demo_reset; "show all" lifts that; nothing is deleted ---------

def seen_results(page: str) -> set[int]:
    return {int(n) for n in re.findall(r'"results": (5551\d\d)', page)}


def test_console_starts_at_the_latest_demo_reset_and_show_all_lifts_it(fresh_db, client):
    counts = {"hires": 1, "outbox_rows": 1, "workers": 1}
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        search = lambda n: plant(conn, "carbon_bank", "pool_search", "cb-ta", "recruiter",
                                 {"latency_ms": 5, "pods_covered": 1, "results": n})
        search(555101)
        first_reset = plant(conn, "carbon_bank", "demo_reset", "", "admin", counts)
        search(555102)
        second_reset = plant(conn, "carbon_bank", "demo_reset", "", "admin", counts)
        search(555103)
        silico_only = plant(conn, "silico", "pool_search", "pod-a", "recruiter",
                            {"latency_ms": 5, "pods_covered": 1, "results": 555104})
        total = conn.execute("select count(*) from events").fetchone()[0]

        login(client, "cb_recruiter")
        page = html.unescape(client.get("/events/recent").text)
        assert seen_results(page) == {555103}, "only what came after the latest reset"
        assert f"#{second_reset}" in page and f"#{first_reset}" not in page, "the latest reset is shown, as the first line"
        assert 'id="console-all"' in page and "checked" not in page.split('id="console-all"')[1].split(">")[0]

        everything = html.unescape(client.get("/events/recent?all=1").text)
        assert seen_results(everything) == {555101, 555102, 555103}
        assert f"#{first_reset}" in everything and f"#{second_reset}" in everything
        assert re.search(r'id="console-all"[^>]*\bchecked\b', everything), "the box stays checked through the polls"

        assert conn.execute("select count(*) from events").fetchone()[0] == total, "nothing was deleted"

        login(client, "silico_pod_a")  # Silico has no reset of its own: all its events, and no toggle
        silico = html.unescape(client.get("/events/recent").text)
        assert 555104 in seen_results(silico) and "console-all" not in silico
        assert silico_only


def test_console_without_a_reset_shows_everything_and_no_toggle(fresh_db, client, admin_conn):
    plant(admin_conn, "carbon_bank", "pool_search", "cb-ta", "recruiter", {"latency_ms": 5, "pods_covered": 1, "results": 555105})
    login(client, "cb_recruiter")
    page = html.unescape(client.get("/events/recent").text)
    assert 555105 in seen_results(page) and "console-all" not in page


def test_console_panel_sends_the_toggle_with_every_poll(client):
    login(client, "cb_recruiter")
    home = client.get("/").text
    assert 'hx-include="#console-all"' in home and 'hx-trigger="load, every 2s"' in home
