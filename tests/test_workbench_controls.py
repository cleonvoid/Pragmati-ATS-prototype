"""C-21-001: acceptance tests for row 21 — Workbench controls (SPEC-21).

AC-21-01 … AC-21-08 (including AC-21-06b stored band= filter) written before any product code,
so every later card has an executable target.

Name keywords for `pytest -k`:
  spend            — AC-21-01, AC-21-02 (top-bar AI spend pill visibility + real ledger numbers + #inspector-spend)
  guardrails       — AC-21-03, AC-21-04 (top-bar Guardrails switch w/ confirm, read-only chip, safe next, 403)
  pool_chips       — AC-21-05 (Pool filter chips htmx partial, HX-Push-Url, OOB chips, URL reload)
  screening_chips  — AC-21-06, AC-21-06b (Screening chips + band=A|B|C|D|held stored filter, 0 model calls, URL sync)
  panel            — AC-21-07, AC-21-08 (Evidence side panel route, RLS/L9 404, FinOps, row links & no-JS fallback)
"""

import re

import psycopg
import pytest

from conftest import (
    add_candidates,
    admin_dsn,
    ai_enabled,
    events_named,
    guest_client,
    l9_record,
    login,
    make_link,
    make_shortlist,
    new_requisition,
    page_results,
    run_page,
    run_worker,
    SCREEN_SKILL,
    standard_candidates,
    start_run,
)

CVS_BY_BAND = {
    "A": ["React production experience", "Leads code reviews", "Vietnamese and English"],  # 100 -> A
    "B": ["React production experience", "Vietnamese and English"],  # 67 -> B
    "C": ["React production experience", "Leads code"],  # ~56 -> C (or set explicitly if stand-in differs)
    "D": ["Leads code"],  # 22 -> D
    "none": ["Hobbies: football"],  # insufficient_evidence
}


def _screening_run(client, persona="cb_recruiter", tenant="carbon_bank"):
    """Create an open requisition with criteria, seed A/B/D/insufficient_evidence + a held CV, and score."""
    rid = new_requisition(client, persona=persona)
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        ids = {
            k: add_candidates(admin, tenant, 1, lines=lines)[0]
            for k, lines in {
                "A": CVS_BY_BAND["A"],
                "B": CVS_BY_BAND["B"],
                "D": CVS_BY_BAND["D"],
                "none": CVS_BY_BAND["none"],
            }.items()
        }
        # Disguised email left after masking -> not_screened (held)
        ids["held"] = add_candidates(
            admin,
            tenant,
            1,
            lines=["React production experience", "Contact me at hidden at example.vn"],
        )[0]
    run_id = start_run(client, rid)
    run_worker()
    return rid, run_id, ids


# AC-21-01 & AC-21-02: Top-bar AI spend pill & FDE Inspector cost view ---------------------------------------------


def test_spend_pill_visibility_matrix_inspector_off(fresh_db, client, admin_conn, monkeypatch):
    """AC-21-01 (DEMO_INSPECTOR=0): the ledger is platform-wide (all clients), so NO persona sees the top-bar pill."""
    monkeypatch.delenv("DEMO_INSPECTOR", raising=False)
    admin_conn.execute("update scoring_ledger set spent_usd = 1.250000, reserved_usd = 0.250000 where id = 1")

    for persona, path in (
        ("cb_hr_exec", "/pool"),
        ("silico_delivery_lead", "/pool"),
        ("cb_recruiter", "/pool"),
        ("silico_pod_a", "/pool"),
        ("silico_pod_b", "/pool"),
        ("cb_branch_manager", "/requisitions"),
        ("cb_panelist_1", "/interviews"),
    ):
        login(client, persona)
        page = client.get(path).text
        assert "data-spend-pill" not in page, f"{persona} must NOT see spend pill when DEMO_INSPECTOR=0"

    # Guests NEVER see spend pill
    sl = make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1))
    link = make_link(admin_conn, sl, hours=72)
    with guest_client(link["token"]) as gc:
        assert "data-spend-pill" not in gc.get("/guest").text


def test_spend_pill_visibility_and_inspector_cost_view_when_inspector_on(fresh_db, client, admin_conn, inspector):
    """AC-21-01 & AC-21-02 (DEMO_INSPECTOR=1): cb_recruiter sees top-bar pill; Silico recruiters STILL NEVER see top-bar pill;
    Inspector drawer renders #inspector-spend with real ledger breakdown."""
    admin_conn.execute("update scoring_ledger set spent_usd = 2.500000, reserved_usd = 0.500000 where id = 1")

    # Carbon Bank recruiter + HR exec + Silico delivery lead see top-bar spend pill AND #inspector-spend
    for persona in ("cb_recruiter", "cb_hr_exec", "silico_delivery_lead"):
        login(client, persona)
        page = client.get("/pool").text
        assert "data-spend-pill" in page, f"{persona} must see spend pill in FDE mode"
        assert "Platform AI spend (all clients)" in page and "Platform cap" in page  # label fixed by Hoang, Dec 13
        assert 'data-spent-usd="2.50"' in page
        assert "data-spend-ledger" in page
        assert 'id="inspector-spend"' in page
        assert "$2.50" in page and "$0.50" in page and "$5.00" in page

    # Silico recruiters NEVER see the top-bar spend pill, and (row 22, Hoang Dec 13) not the Inspector's spend box either:
    # the platform total includes Carbon Bank's spend, so the box follows the same rule as the pill.
    for persona in ("silico_pod_a", "silico_pod_b"):
        login(client, persona)
        page = client.get("/pool").text
        assert "data-spend-pill" not in page, f"{persona} must NEVER see top-bar spend pill"
        assert "data-spend-ledger" not in page and 'id="inspector-spend"' not in page, f"{persona}: no spend box in the drawer"
        assert "$2.50" not in page and "Platform cap" not in page, f"{persona}: no platform dollars anywhere"
        assert "data-inspector" in page, "the drawer itself (switch, scorer, faults) stays"


# AC-21-03 & AC-21-04: Top-bar Guardrails switch & read-only status chip -------------------------------------------


def test_guardrails_switch_roles_vs_readonly_chip(fresh_db, client, admin_conn):
    """AC-21-03: switch roles see interactive [data-guardrails-switch] with confirm step; recruiters see read-only chip;
    approvers, panelists, and guests see neither."""
    # Switch roles see interactive control + confirm popover + form targeting existing /settings/ai-screening
    for persona in ("cb_hr_exec", "silico_delivery_lead"):
        login(client, persona)
        page = client.get("/pool").text
        assert "data-guardrails-switch" in page, f"{persona} must see interactive guardrails switch"
        assert "data-ai-confirm" in page, f"{persona} guardrails switch must have confirm step"
        assert 'action="/settings/ai-screening"' in page
        assert "data-guardrails-status" not in page

    # Recruiters see read-only status chip with ZERO switch form
    for persona in ("cb_recruiter", "silico_pod_a"):
        login(client, persona)
        page = client.get("/pool").text
        assert "data-guardrails-status" in page, f"{persona} must see read-only AI status chip"
        assert 'data-ai-screening="on"' in page
        assert "data-guardrails-switch" not in page
        assert 'action="/settings/ai-screening"' not in page

    # Approvers, panelists, guests see neither
    for persona, path in (("cb_branch_manager", "/requisitions"), ("cb_panelist_1", "/interviews")):
        login(client, persona)
        page = client.get(path).text
        assert "data-guardrails-switch" not in page and "data-guardrails-status" not in page

    sl = make_shortlist(admin_conn, "carbon_bank", "cb-ta", standard_candidates(admin_conn, "carbon_bank", 1))
    link = make_link(admin_conn, sl, hours=72)
    with guest_client(link["token"]) as gc:
        gpage = gc.get("/guest").text
        assert "data-guardrails-switch" not in gpage and "data-guardrails-status" not in gpage


def test_guardrails_switch_confirm_flips_tenant_emits_same_event_and_safe_next(fresh_db, client, admin_conn):
    """AC-21-04: confirming top-bar switch flips caller's tenant only, emits ai_screening_switched, redirects to safe next,
    shows row 19 paused banner, rejects external next, and refuses recruiters with 403."""
    # Direct POST by recruiter -> 403, nothing changed
    login(client, "cb_recruiter")
    r403 = client.post("/settings/ai-screening", data={"enabled": "0", "next": "/pool"}, follow_redirects=False)
    assert r403.status_code == 403
    assert ai_enabled("carbon_bank") is True

    # HR exec confirms pause with next=/pool -> 303 /pool, same ai_screening_switched event, paused banner on CB only
    login(client, "cb_hr_exec")
    r_pause = client.post("/settings/ai-screening", data={"enabled": "0", "next": "/pool"}, follow_redirects=False)
    assert r_pause.status_code == 303
    assert r_pause.headers["location"] == "/pool"
    assert ai_enabled("carbon_bank") is False
    assert ai_enabled("silico") is True

    evts = events_named(admin_conn, "ai_screening_switched")
    assert evts[-1] == {"enabled": False}

    cb_page = client.get("/pool").text
    assert 'data-banner="ai-paused"' in cb_page
    assert 'data-ai-screening="paused"' in cb_page

    # Recruiter's read-only chip also reflects paused state
    login(client, "cb_recruiter")
    rec_page = client.get("/pool").text
    assert "data-guardrails-status" in rec_page and 'data-ai-screening="paused"' in rec_page
    assert 'data-banner="ai-paused"' in rec_page

    # Unsafe / external next values must fall back to /requisitions (no open redirect)
    login(client, "cb_hr_exec")
    for bad_next in ("https://evil.example/steal", "//evil.example/steal", "/pool?q=Name", "javascript:alert(1)"):
        r_bad = client.post("/settings/ai-screening", data={"enabled": "1", "next": bad_next}, follow_redirects=False)
        assert r_bad.status_code == 303
        assert r_bad.headers["location"] == "/requisitions", f"unsafe next {bad_next!r} must fall back to /requisitions"
    assert ai_enabled("carbon_bank") is True


# AC-21-05: Pool filter chips (htmx partial + URL sync) -----------------------------------------------------------


def test_pool_chips_partial_reload_push_url_and_reload_persistence(fresh_db, client):
    """AC-21-05: /pool has filter chips; HX-Request returns fragment + HX-Push-Url=/pool?... + OOB chips;
    reloading /pool?availability=available preserves the active chip and filtered load URL."""
    login(client, "silico_pod_a")
    page = client.get("/pool").text
    assert 'data-filter-chips="pool"' in page
    for label in ("All", "Available", "Assigned", "Senior", "Mid", "Junior"):
        assert label in page

    # Clicking Available chip via htmx -> partial fragment (no <html), HX-Push-Url=/pool?availability=available, OOB chips
    frag = client.get(
        "/pool/results?availability=available",
        headers={"HX-Request": "true"},
    )
    assert frag.status_code == 200
    assert "<html" not in frag.text
    assert frag.headers.get("hx-push-url") == "/pool?availability=available"
    assert "hx-swap-oob" in frag.text
    assert 'data-availability="assigned"' not in frag.text

    # Reloading /pool?availability=available keeps the filter active and passes it to #pool-results initial load
    reloaded = client.get("/pool?availability=available").text
    assert 'data-filter-chip="availability:available"' in reloaded
    assert "availability=available" in reloaded
    # Zero candidate UUIDs leaked on /pool itself (row 06 invariant preserved)
    assert "data-candidate-id=" not in reloaded

    # Plain non-HX GET /pool/results stays clean (no OOB chips wrapper, no HX-Push-Url)
    plain = client.get("/pool/results?availability=available")
    assert plain.status_code == 200
    assert "hx-swap-oob" not in plain.text


# AC-21-06 & AC-21-06b: Screening filter chips & stored band= filter ----------------------------------------------


def test_screening_chips_band_filter_locked_labels_and_zero_model_calls(fresh_db, client, admin_conn, live):
    """AC-21-06 & AC-21-06b: band=A|B|C|D|held filters stored rows with locked band chip labels, URL sync,
    poll_url preservation, 0 model calls, and clean handling of unknown band values."""
    rid, run_id, ids = _screening_run(client, "cb_recruiter", "carbon_bank")
    # Also plant one Band C scored row so all bands A, B, C, D, held are exercised
    cid_c = add_candidates(admin_conn, "carbon_bank", 1, lines=["React production experience"])[0]
    admin_conn.execute(
        """
        insert into screening_results
            (run_id, tenant_id, pod_id, candidate_id, status, band, score, per_criterion, model_code, chunks, flagged_lines)
        values (%s, 'carbon_bank', 'cb-ta', %s, 'scored', 'C', 52, '[]'::jsonb, 'standin', 1, 0)
        """,
        (run_id, cid_c),
    )

    calls_before = live.count()

    full = run_page(client, rid, run_id).text
    assert 'data-filter-chips="screening"' in full
    # Locked band labels on chips
    assert "Strong Criteria Match" in full
    assert "Partial Match — Verify Gaps" in full
    assert "Low Alignment — Hold" in full
    assert "Manual Review Required" in full
    assert 'data-filter-chip="band:held"' in full
    assert 'hx-push-url="true"' in full

    # Filter by each stored band (HTMX partial -> no <html, exact result IDs, no needs_criterion)
    for band_param, expected_ids in (
        ("A", [ids["A"]]),
        ("B", [ids["B"]]),
        ("C", [cid_c]),
        ("D", [ids["D"], ids["none"]]),  # D includes insufficient_evidence (Manual Review Required)
        ("held", [ids["held"]]),
    ):
        r = client.get(
            f"/requisitions/{rid}/screenings/{run_id}",
            params={"band": band_param},
            headers={"HX-Request": "true"},
        )
        assert r.status_code == 200, band_param
        assert "<html" not in r.text, band_param
        assert "data-needs-criterion" not in r.text, band_param
        assert set(page_results(r.text)) == set(expected_ids), (band_param, page_results(r.text), expected_ids)

    # Reloading full page with ?band=A restores identical filtered view
    reloaded = run_page(client, rid, run_id, band="A").text
    assert "<html" in reloaded and page_results(reloaded) == [ids["A"]]

    # Unknown band value is ignored cleanly (200, no 500)
    bad = run_page(client, rid, run_id, band="Z;drop table candidates")
    assert bad.status_code == 200
    assert len(page_results(bad.text)) == 6

    # Criterion chip with HX-Request returns partial fragment and filters/sorts stored rows
    crit_frag = client.get(
        f"/requisitions/{rid}/screenings/{run_id}",
        params={"criterion": 2, "min": 50, "sort": "criterion"},
        headers={"HX-Request": "true"},
    )
    assert crit_frag.status_code == 200 and "<html" not in crit_frag.text
    assert page_results(crit_frag.text) == [ids["A"], ids["D"]]

    # Zero model calls across every filter chip and reload
    assert live.count() == calls_before


# AC-21-07 & AC-21-08: Evidence side panel (htmx partial + RLS/L9 + FinOps + no-JS fallback) ----------------------


def test_panel_route_renders_evidence_card_and_enforces_rls_l9_and_finops(fresh_db, client, admin_conn, live):
    """AC-21-07 & AC-21-08: row links carry href=#ev-<cid> + hx-get to /results/{cid}; side panel returns same
    AI-EvidenceCard content with 0 model calls, 0 data-cost for Silico recruiters, and 404 for other pod / L9 / erased."""
    # Carbon Bank run (as HR exec so L9 candidate is also scored in this run)
    cb_rid = new_requisition(client, persona="cb_hr_exec")
    l9_cid = str(l9_record(admin_conn)[0])
    admin_conn.execute(
        "update candidates set skills = array[%s], cv_text = %s where id = %s",
        (SCREEN_SKILL, "React production experience\nLeads code reviews\nVietnamese and English", l9_cid),
    )
    std_cid = add_candidates(admin_conn, "carbon_bank", 1, lines=CVS_BY_BAND["B"])[0]
    cb_run = start_run(client, cb_rid)
    run_worker()
    admin_conn.execute("update screening_results set cost_usd = 0.0025 where run_id = %s", (cb_run,))

    calls_before = live.count()

    # Run page rows have data-row-candidate, no-JS href="#ev-<cid>", and hx-get to the panel route
    run_html = run_page(client, cb_rid, cb_run).text
    assert f'data-row-candidate="{std_cid}"' in run_html
    assert f'href="#ev-{std_cid}"' in run_html
    assert f'hx-get="/requisitions/{cb_rid}/screenings/{cb_run}/results/{std_cid}"' in run_html
    assert f'data-open-evidence="{std_cid}"' in run_html
    assert 'id="evidence-panel-slot"' in run_html

    # HR exec can open standard and L9 panels (with cost shown for Carbon Bank)
    p_std = client.get(f"/requisitions/{cb_rid}/screenings/{cb_run}/results/{std_cid}")
    assert p_std.status_code == 200
    assert "<html" not in p_std.text
    assert "data-evidence-panel" in p_std.text
    assert f'data-selected-candidate="{std_cid}"' in p_std.text
    assert "data-evidence-close" in p_std.text
    assert "Partial Match — Verify Gaps" in p_std.text
    assert "data-missing-signals" in p_std.text
    assert "data-cv-ingest-badge" in p_std.text
    assert "data-cost" in p_std.text

    p_l9_hr = client.get(f"/requisitions/{cb_rid}/screenings/{cb_run}/results/{l9_cid}")
    assert p_l9_hr.status_code == 200 and "data-evidence-panel" in p_l9_hr.text
    assert "Not screened: confidential candidate" in p_l9_hr.text

    # Carbon Bank recruiter CANNOT open L9 candidate's panel -> 404
    login(client, "cb_recruiter")
    assert client.get(f"/requisitions/{cb_rid}/screenings/{cb_run}/results/{l9_cid}").status_code == 404

    # Other tenant (Silico) gets 404
    login(client, "silico_pod_a")
    assert client.get(f"/requisitions/{cb_rid}/screenings/{cb_run}/results/{std_cid}").status_code == 404
    assert live.count() == calls_before  # zero model calls for Carbon Bank panel requests

    # Silico run: Pod A opens panel with 0 data-cost (FinOps silence); Pod B gets 404
    si_rid, si_run, si_ids = _screening_run(client, "silico_pod_a", "silico")
    admin_conn.execute("update screening_results set cost_usd = 0.0025 where run_id = %s", (si_run,))
    calls_before_si = live.count()
    p_si = client.get(f"/requisitions/{si_rid}/screenings/{si_run}/results/{si_ids['A']}")
    assert p_si.status_code == 200
    assert "data-evidence-panel" in p_si.text
    assert "data-cost" not in p_si.text, "Silico recruiter evidence panel must NEVER show data-cost"

    login(client, "silico_pod_b")
    assert client.get(f"/requisitions/{si_rid}/screenings/{si_run}/results/{si_ids['A']}").status_code == 404

    # Bad UUID -> 404 (never 500)
    login(client, "silico_pod_a")
    assert client.get(f"/requisitions/{si_rid}/screenings/{si_run}/results/not-a-uuid").status_code == 404

    # Zero model calls across all Silico panel requests
    assert live.count() == calls_before_si


# Review fixes (C-21-007) ---------------------------------------------------------------------------------------------

URL_ATTRS = re.compile(r'(?:href|src|action|hx-get|hx-post|hx-push-url|poll_url)="([^"]*)"')


def test_pool_chips_no_candidate_name_in_any_url(fresh_db, client, admin_conn):
    """CLAUDE.md: no personal data in URLs. A name search (q) never reaches a server-built URL: not HX-Push-Url,
    not chip links, not the page's initial results URL; no seeded candidate name appears in any URL on the pages."""
    names = [n for (n,) in admin_conn.execute("select full_name from candidates where tenant_id = 'silico'")]
    term = names[0].split()[-1]
    login(client, "silico_pod_a")
    frag = client.get("/pool/results", params={"q": term, "availability": "available"}, headers={"HX-Request": "true"})
    assert frag.status_code == 200
    assert frag.headers.get("hx-push-url") == "/pool?availability=available"
    page = client.get("/pool", params={"q": term, "seniority": "senior"}).text
    assert 'data-filter-chip="seniority:senior"' in page
    for body in (frag.text, page, client.get("/pool/results", params={"q": term}).text):
        urls = URL_ATTRS.findall(body)
        assert urls, "the page has links to check"
        for url in urls:
            assert "q=" not in url, url
            assert not any(n in url or n.replace(" ", "+") in url or n.replace(" ", "%20") in url for n in names), url
    # the chips still send the typed name with the request (from the form at click time), never in their URLs
    assert 'hx-include="#pool-search [name=q]"' in page


def test_panel_evidence_slot_survives_running_poll(fresh_db, client):
    """Review fix: an open evidence panel survives the 2 s poll of a running screening (and chip swaps): every
    #screening-results render carries the slot with hx-preserve, which the vendored htmx 4.0.2 honours by id."""
    rid = new_requisition(client, persona="cb_recruiter")
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        add_candidates(admin, "carbon_bank", 2, lines=CVS_BY_BAND["A"])
    run_id = start_run(client, rid)  # no worker: the run stays in progress, so the fragment keeps polling
    full = run_page(client, rid, run_id).text
    poll = client.get(f"/requisitions/{rid}/screenings/{run_id}", headers={"HX-Request": "true"}).text
    assert 'hx-trigger="every 2s"' in poll, "the run must still be polling for this test to mean anything"
    for body in (full, poll):
        assert re.search(r'<div id="evidence-panel-slot"[^>]*\bhx-preserve\b', body), "slot must carry hx-preserve"
    with open("app/web/static/htmx-4.0.2.min.js", encoding="utf-8") as f:
        assert "[hx-preserve]" in f.read(), "vendored htmx must implement hx-preserve"
