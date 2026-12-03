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
