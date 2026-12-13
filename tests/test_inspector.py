"""C-16-001 (built by C-16-006): the FDE Inspector drawer and its server-side fault calls (SPEC-16 FR-16-11, 12;
AC-16-10, 11).

Off (DEMO_INSPECTOR unset, the default under pytest): every /inspector/* and /imports/sample/* is 404 and the page chrome
is exactly today's. On: a drawer (data-inspector) on every internal page, never on a guest page; approvers get the console
only. Fault controls call the sims from the server (SIMS_URL); the browser never sees a sims URL.
Name keywords for `pytest -k`: inspector.
"""

import re
from pathlib import Path

import psycopg
import pytest

from conftest import (SIMS_BASE, admin_dsn, events_named, fault_state, guest_client, login, make_link, make_shortlist,
                      standard_candidates, switch_ai, ai_enabled)

PAGES = ["/", "/pool", "/imports", "/requisitions", "/shortlists"]
CADDYFILE = Path(__file__).resolve().parent.parent / "Caddyfile"


def chrome(page: str) -> str:
    """Everything outside <main>…</main>: the sidebar and the console."""
    head, rest = page.split("<main>", 1)
    return head + rest.split("</main>", 1)[1]


# AC-16-10: off --------------------------------------------------------------------------------------------------------


def test_inspector_off_routes_are_404(seeded_db, client, monkeypatch):
    monkeypatch.delenv("DEMO_INSPECTOR", raising=False)
    login(client, "silico_pod_a")
    assert client.get("/inspector/faults").status_code == 404
    assert client.post("/inspector/faults", data={"kind": "timeout", "count": "3"}).status_code == 404
    assert client.post("/imports/sample/tricky").status_code == 404
    assert 'data-form="load-tricky"' not in client.get("/imports").text


@pytest.mark.parametrize("persona", ["silico_pod_a", "cb_hr_exec"])
def test_inspector_off_page_chrome_unchanged(seeded_db, client, monkeypatch, persona):
    monkeypatch.delenv("DEMO_INSPECTOR", raising=False)
    login(client, persona)
    for path in PAGES:
        outside = chrome(client.get(path).text)
        # Row 19 + Row 21 add the workbench shell, spend pill & guardrails attributes to base.html;
        # inspector attributes (data-inspector, data-spend-ledger, data-open-inspector-spend) stay absent when off.
        allowed_chrome = {
            "data-nav", "data-tenant", "data-topbar", "data-rail-toggle",
            "data-security-chip", "data-system-banners", "data-banner",
            "data-spend-pill", "data-spent-usd", "data-reserved-usd", "data-cap-usd",
            "data-guardrails-switch", "data-guardrails-status", "data-ai-screening",
            "data-ai-confirm", "data-action", "data-close-popover", "data-nav-more",
        }
        assert set(re.findall(r"\b(data-[a-z-]+)", outside)) <= allowed_chrome, (path, "a data-* the chrome didn't have")
        assert '<details class="console" open>' in outside, path
        assert '<div id="event-console" hx-get="/events/recent" hx-trigger="load, every 2s" hx-include="#console-all">' in outside


# AC-16-10: on ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("persona", ["silico_pod_a", "cb_recruiter", "cb_hr_exec"])
def test_inspector_drawer_on_every_internal_page(seeded_db, client, inspector, persona):
    login(client, persona)
    for path in PAGES:
        page = client.get(path).text
        assert "data-inspector" in page and 'id="event-console"' in page, path


def test_inspector_never_on_guest_pages(fresh_db, admin_conn, inspector):
    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 2)))
    guest = guest_client(link["token"])
    try:
        page = guest.get("/guest").text
        assert "data-inspector" not in page and "event-console" not in page
    finally:
        guest.__exit__(None, None, None)


def test_inspector_approvers_get_the_console_only(seeded_db, client, inspector):
    login(client, "cb_branch_manager")
    page = client.get("/requisitions").text
    assert 'id="event-console"' in page and "data-inspector" not in page
    assert client.post("/inspector/faults", data={"kind": "timeout", "count": "3"}).status_code == 403


def test_inspector_shows_switch_state_control_and_scorer(fresh_db, client, inspector, monkeypatch):
    login(client, "cb_hr_exec")
    page = client.get("/").text
    assert 'data-ai-screening="on"' in page and 'data-form="ai-switch"' in page
    assert 'data-scorer="stand-in"' in page and "Faults need AI_SCORING=sim or live; now: stand-in" in page
    login(client, "cb_recruiter")
    page = client.get("/").text
    assert 'data-ai-screening="on"' in page and 'data-form="ai-switch"' not in page
    monkeypatch.setenv("AI_SCORING", "sim")
    page = client.get("/").text
    assert 'data-scorer="sim"' in page and 'data-form="faults"' in page and "Faults need" not in page
    assert "affects both demo tenants" in page


def test_inspector_switch_from_the_drawer(fresh_db, client, inspector):
    r = switch_ai(client, "silico_delivery_lead", False, hx=True)
    assert r.status_code == 200 and 'data-ai-screening="paused"' in r.text and "<html" not in r.text
    assert ai_enabled("silico") is False and ai_enabled("carbon_bank") is True


# AC-16-11 -------------------------------------------------------------------------------------------------------------


def test_inspector_sets_and_clears_a_fault_server_side(client, sim, inspector, monkeypatch):
    monkeypatch.setenv("AI_SCORING", "sim")
    login(client, "silico_pod_a")
    r = client.post("/inspector/faults", data={"kind": "timeout", "count": "3"})
    assert r.status_code == 200, r.text[:200]
    assert 'data-fault-kind="timeout"' in r.text and 'data-fault-remaining="3"' in r.text
    assert fault_state() == {"kind": "timeout", "remaining": 3}, "read back from the sims"
    status = client.get("/inspector/faults").text
    assert "next 3 calls: timeout" in status
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        assert events_named(a, "sim_fault_set") == [{"kind": "timeout", "count": 3}]
    assert client.post("/inspector/faults", data={"kind": "none"}).status_code == 200
    assert fault_state() == {"kind": "none", "remaining": 0}


@pytest.mark.parametrize("kind, count", [("meteor", "3"), ("timeout", "0"), ("timeout", "31"), ("timeout", "x")])
def test_inspector_bad_fault_is_422(client, sim, inspector, monkeypatch, kind, count):
    monkeypatch.setenv("AI_SCORING", "sim")
    login(client, "silico_pod_a")
    assert client.post("/inspector/faults", data={"kind": kind, "count": count}).status_code == 422
    assert fault_state() == {"kind": "none", "remaining": 0}


def test_inspector_sims_down_is_a_503_fragment(fresh_db, client, inspector, monkeypatch):
    monkeypatch.setenv("AI_SCORING", "sim")
    monkeypatch.setenv("SIMS_URL", "http://127.0.0.1:8199")  # nothing listens here
    login(client, "silico_pod_a")
    r = client.post("/inspector/faults", data={"kind": "timeout", "count": "3"})
    assert r.status_code == 503 and "Simulator unreachable: fault not set" in r.text and "<html" not in r.text
    with psycopg.connect(admin_dsn(), autocommit=True) as a:
        assert events_named(a, "sim_fault_set") == []


def test_inspector_page_holds_no_sims_url(seeded_db, client, inspector, monkeypatch):
    monkeypatch.setenv("AI_SCORING", "sim")
    login(client, "silico_pod_a")
    for path in ("/", "/inspector/faults"):
        text = client.get(path).text
        for leak in (SIMS_BASE, "sims:8001", "/sim/openrouter", ":8101"):
            assert leak not in text, (path, leak)


def test_inspector_caddy_blocks_the_fault_endpoint():
    text = CADDYFILE.read_text(encoding="utf-8")
    sims_block = text.split("{$SIMS_HOST}", 1)[1]
    assert re.search(r"/sim/openrouter/faults\*?[^\n]*\n?(?:[^\n]*\n){0,3}[^\n]*\b404\b", sims_block), \
        "the sims host answers 404 to /sim/openrouter/faults* from outside"
