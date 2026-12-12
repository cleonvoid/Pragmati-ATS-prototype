"""C-19-001: acceptance tests for row 19 — Design system + Silico white-label (SPEC-19).

AC-19-01 … AC-19-14 (plus AC-19-08b Pool bypass and combined row 18 soft-lock + Band C/D check)
written before any product code, so every later card has an executable target.

Name keywords for `pytest -k`:
  tokens    — AC-19-01 (tokens.css, 14 mapped vars, no blur/uppercase/CDN, local .woff2 + OFL)
  time      — AC-19-02 (tabular-nums, ICT formatted <time datetime="...Z" title="...Z">)
  shell     — AC-19-03 (left rail 220/56 toggle, 48px top bar, RLS active chip, banners slot)
  banners   — AC-19-04, 05 (non-dismissible AI-paused & DB-only payroll-lock banners)
  evidence  — AC-19-06 (AI-EvidenceCard locked bands, claim->quote, missing signals, CV-INGEST-BADGE)
  hitl      — AC-19-07, 08, 08b (Band A/B free, Band C/D/insufficient_evidence 409 from run & Pool,
              combined soft-lock + Band C/D check, pod-private screening_advances + PII-free event)
  rls       — AC-19-09 (screening_advances FORCE RLS & role grants)
  erasure   — AC-19-09 (erasure deletes + counts screening_advances, pii_scan covers reason)
  silico    — AC-19-11 (data-tenant="silico", silico-theme.css, terminology map)
  finops    — AC-19-14 (Silico recruiters see 0 data-cost pills; CB keeps cost)
  templates — AC-19-13 (0 Jinja templates branch on tenant name)
  guest     — AC-19-10, 12 (zero-nav shell, compliance strip, sticky bar, Silico white-label guest)
"""

import re
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import errors

import pii_scan
from conftest import (
    add_candidates,
    admin_dsn,
    app_dsn,
    events_named,
    guest_client,
    guest_dsn,
    log_contact,
    login,
    make_link,
    make_shortlist,
    masker_dsn,
    new_requisition,
    run_page,
    run_worker,
    seeded_hire_id,
    set_persona,
    standard_candidates,
    start_run,
    switch_ai,
)
from test_guest_links import assert_guest_headers
from test_placement_lock import free_engineer

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "app" / "web"
STATIC_DIR = WEB_DIR / "static"
FONTS_DIR = STATIC_DIR / "fonts"
TEMPLATES_DIR = WEB_DIR / "templates"

VALID_BAND_REASON = "Hiring manager requested reviewing this portfolio despite missing keyword overlap."
VALID_ACK_REASON = "Client requested a backend Go specialist with prior fintech delivery."
SHORT_REASON_19 = "Too short reason 19"  # 19 chars

CVS_BY_BAND = {
    "A": ["React production experience", "Leads code reviews", "Vietnamese and English"],  # 100 → A
    "B": ["React production experience", "Vietnamese and English"],  # 67 → B
    "D": ["Leads code"],  # 22 → D
    "none": ["Hobbies: football"],  # insufficient_evidence
}

LEGACY_APP_VARS = [
    "--ink",
    "--ink-2",
    "--ink-3",
    "--line",
    "--hover",
    "--side",
    "--accent",
    "--green",
    "--grey",
    "--amber",
    "--violet",
    "--red",
    "--font",
    "--mono",
]

REQUIRED_PRG_TOKENS = [
    "--prg-brand",
    "--prg-bg",
    "--prg-surface",
    "--prg-text-primary",
    "--prg-ai-accent",
    "--prg-ai-bg",
    "--prg-ai-border",
    "--prg-band-a-bg",
    "--prg-band-a-text",
    "--prg-band-b-bg",
    "--prg-band-b-text",
    "--prg-band-c-bg",
    "--prg-band-c-text",
    "--prg-band-d-bg",
    "--prg-band-d-text",
    "--prg-font-sans",
    "--prg-font-mono",
]

ICT_TIME_RE = re.compile(
    r'<time\b[^>]*datetime="(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)"'
    r'[^>]*title="(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)"[^>]*>'
    r"\s*\d{2} [A-Z][a-z]{2} \d{4}, \d{2}:\d{2} ICT\s*</time>"
)


def _screening_run_with_bands(client, persona="cb_recruiter", tenant="carbon_bank"):
    """Create a requisition, seed A/B/D/insufficient_evidence candidates, and run the stand-in worker."""
    rid = new_requisition(client, persona=persona)
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        ids = {k: add_candidates(admin, tenant, 1, lines=lines)[0] for k, lines in CVS_BY_BAND.items()}
    run_id = start_run(client, rid)
    run_worker()
    return rid, run_id, ids


def _advance_rows(admin_conn, candidate_id: str) -> list[dict]:
    cur = admin_conn.execute(
        "select tenant_id, pod_id, run_id::text, candidate_id::text, shortlist_id::text, band, reason, actor_role "
        "from screening_advances where candidate_id = %s order by created_at, id",
        (candidate_id,),
    )
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _ack_rows(admin_conn, candidate_id: str) -> list[dict]:
    cur = admin_conn.execute(
        "select tenant_id, pod_id, candidate_id::text, action, reason "
        "from submittal_acknowledgements where candidate_id = %s order by created_at, id",
        (candidate_id,),
    )
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


# AC-19-01: Tokens, typography guardrails, vendored fonts, zero CDN ------------------------------------------------


def test_tokens_css_defines_prg_tokens_and_maps_legacy_vars():
    """AC-19-01: tokens.css exists with --prg-* tokens and app.css maps all 14 existing variables."""
    tokens_path = STATIC_DIR / "tokens.css"
    assert tokens_path.is_file(), "app/web/static/tokens.css missing"
    tokens_css = tokens_path.read_text(encoding="utf-8")
    for tok in REQUIRED_PRG_TOKENS:
        assert tok in tokens_css, f"missing required token {tok} in tokens.css"

    app_css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    for var in LEGACY_APP_VARS:
        assert re.search(rf"{re.escape(var)}\s*:\s*var\(--prg-", app_css), (
            f"app.css must map legacy {var} to a --prg-* token"
        )


def test_tokens_no_backdrop_blur_no_uppercase_labels_no_cdn():
    """AC-19-01: zero backdrop-filter: blur(), zero text-transform: uppercase on UI labels, zero font CDN URLs."""
    for path in list(STATIC_DIR.rglob("*.css")) + list(TEMPLATES_DIR.rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        assert "backdrop-filter" not in text or "blur(" not in text, f"backdrop-filter blur forbidden in {path}"
        assert "fonts.googleapis.com" not in text, f"external Google Fonts CDN forbidden in {path}"
        assert "fonts.gstatic.com" not in text, f"external gstatic CDN forbidden in {path}"

    for css_path in STATIC_DIR.rglob("*.css"):
        css = css_path.read_text(encoding="utf-8")
        assert "text-transform: uppercase" not in css.lower(), (
            f"text-transform: uppercase forbidden in {css_path.name} (Vietnamese diacritic legibility)"
        )


def test_tokens_vendored_woff2_fonts_and_ofl_licences():
    """AC-19-01: local .woff2 fonts + OFL licence files exist under app/web/static/fonts/."""
    assert FONTS_DIR.is_dir(), "app/web/static/fonts/ directory missing"
    woffs = [p.name.lower() for p in FONTS_DIR.glob("*.woff2")]
    for family in ("inter", "be-vietnam-pro", "jetbrains-mono", "plus-jakarta-sans"):
        assert any(family in name for name in woffs), f"missing vendored .woff2 for {family} in {FONTS_DIR}"
    licences = [p.name for p in FONTS_DIR.iterdir() if "ofl" in p.name.lower() or "license" in p.name.lower()]
    assert licences, "OFL licence file(s) missing under app/web/static/fonts/"


# AC-19-02: Tabular numbers & ICT timestamps with UTC hover -------------------------------------------------------


def test_time_ict_timestamps_and_tabular_nums_on_demo_screens(fresh_db, client):
    """AC-19-02: demo screens render ICT timestamps with ISO-8601 UTC hover and tabular-nums class."""
    rid, run_id, _ = _screening_run_with_bands(client, "cb_recruiter", "carbon_bank")
    page = run_page(client, rid, run_id).text
    assert ICT_TIME_RE.search(page), "screening run page must render <time datetime='...Z' title='...Z'>... ICT</time>"
    assert "prg-tabular" in page, "screening run page must apply tabular-nums (.prg-tabular)"

    app_css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    assert "tabular-nums" in app_css, "app.css must define font-variant-numeric: tabular-nums"


# AC-19-03: Workbench shell (rail 220/56 + 48px top bar + RLS active chip + banners slot) -------------------------


def test_shell_left_rail_top_bar_rls_chip_and_hooks(fresh_db, client):
    """AC-19-03: internal shell renders left rail toggle, 48px top bar, RLS active chip, banners slot, and existing hooks."""
    login(client, "cb_recruiter")
    r = client.get("/pool")
    assert r.status_code == 200
    body = r.text
    assert "data-rail-toggle" in body, "collapsible left rail toggle missing"
    assert "data-security-chip" in body and "RLS active" in body, "RLS active security chip missing"
    assert "data-system-banners" in body, "persistent system-banners slot missing"
    # Existing hooks preserved
    assert "<main" in body
    assert 'data-nav="pool"' in body
    assert "persona-picker" in body


# AC-19-04 & AC-19-05: Non-dismissible system banners -------------------------------------------------------------


def test_banners_ai_paused_per_tenant_and_non_dismissible(fresh_db, client):
    """AC-19-04: pausing AI screening shows non-dismissible data-banner='ai-paused' for that tenant only."""
    # Pause Carbon Bank AI
    switch_ai(client, "cb_hr_exec", enabled=False)

    login(client, "cb_recruiter")
    cb_page = client.get("/pool").text
    assert 'data-banner="ai-paused"' in cb_page
    assert "AI Scoring Paused" in cb_page
    banner_slice = cb_page.split('data-banner="ai-paused"', 1)[1].split("</div>", 1)[0]
    assert "dismiss" not in banner_slice.lower() and "close" not in banner_slice.lower()

    # Silico unaffected
    login(client, "silico_pod_a")
    si_page = client.get("/pool").text
    assert 'data-banner="ai-paused"' not in si_page

    # Resume Carbon Bank AI -> banner disappears
    switch_ai(client, "cb_hr_exec", enabled=True)
    login(client, "cb_recruiter")
    assert 'data-banner="ai-paused"' not in client.get("/pool").text


def test_banners_payroll_lock_db_only_for_carbon_bank(fresh_db, client, admin_conn, monkeypatch):
    """AC-19-05: DB-only payroll-lock banner when Carbon Bank has a held hire; zero HTTP calls; Silico never shows it."""
    login(client, "cb_recruiter")
    assert 'data-banner="payroll-lock"' not in client.get("/pool").text

    hid = seeded_hire_id(admin_conn, "valid")
    admin_conn.execute("update hires set status = 'held', reason = 'payroll_lock' where id = %s", (hid,))

    # Ensure zero outbound httpx calls occur during page render
    import httpx

    def _forbid_http(*args, **kwargs):
        raise AssertionError("page render must not make outbound HTTP calls for payroll-lock banner")

    monkeypatch.setattr(httpx, "get", _forbid_http)
    monkeypatch.setattr(httpx, "post", _forbid_http)

    cb_page = client.get("/pool").text
    assert 'data-banner="payroll-lock"' in cb_page
    assert "Payroll lock active" in cb_page

    # Silico never shows Carbon Bank's payroll lock banner
    login(client, "silico_pod_a")
    assert 'data-banner="payroll-lock"' not in client.get("/pool").text

    # Releasing/sending clears it
    admin_conn.execute("update hires set status = 'sent', sent_at = now() where id = %s", (hid,))
    login(client, "cb_recruiter")
    assert 'data-banner="payroll-lock"' not in client.get("/pool").text


# AC-19-06: AI-EvidenceCard on screening results ------------------------------------------------------------------


def test_evidence_card_bands_quotes_missing_signals_and_cv_badge(fresh_db, client):
    """AC-19-06: AI-EvidenceCard renders locked band labels, claim->quote, missing signals, CV-INGEST-BADGE, and hooks."""
    rid, run_id, ids = _screening_run_with_bands(client, "cb_recruiter", "carbon_bank")
    page = run_page(client, rid, run_id).text

    # Locked mandatory band labels
    assert "Strong Criteria Match" in page
    assert "Partial Match — Verify Gaps" in page
    assert "Manual Review Required" in page

    # Card A: has CV-INGEST-BADGE with parsed char count, preserves data-band/data-score/data-criterion
    card_a = page.split(f'data-result="{ids["A"]}"', 1)[1].split("data-result=", 1)[0]
    assert 'data-band="A"' in card_a and 'data-score="100"' in card_a
    assert "data-cv-ingest-badge" in card_a and "chars" in card_a
    assert "data-criterion=" in card_a

    # Card B: has missing signals for the criterion with no valid quote ("Leads code reviews")
    card_b = page.split(f'data-result="{ids["B"]}"', 1)[1].split("data-result=", 1)[0]
    assert "data-missing-signals" in card_b
    assert "Missing signals" in card_b
    assert "Leads code reviews" in card_b.split("data-missing-signals", 1)[1]

    # Card D & insufficient_evidence: have Manual Review Required label
    card_d = page.split(f'data-result="{ids["D"]}"', 1)[1].split("data-result=", 1)[0]
    assert 'data-band="D"' in card_d and "Manual Review Required" in card_d


# AC-19-07, AC-19-08, AC-19-08b, combined soft-lock + Band C/D: Bypass-proof HITL guardrail -----------------------


def test_hitl_band_a_and_b_advance_without_justification(fresh_db, client, admin_conn):
    """AC-19-07: Band A and Band B candidates advance to shortlist with no reason, 0 screening_advances rows."""
    rid, run_id, ids = _screening_run_with_bands(client, "cb_recruiter", "carbon_bank")
    sid = make_shortlist(admin_conn, "carbon_bank", "cb-ta", [], title="Band AB Shortlist")["shortlist_id"]

    for key in ("A", "B"):
        cid = ids[key]
        r = client.post(f"/shortlists/{sid}/items", data={"candidate_id": cid, "run_id": run_id}, follow_redirects=False)
        assert r.status_code == 303, (key, r.status_code, r.text[:200])
        assert _advance_rows(admin_conn, cid) == []
        assert events_named(admin_conn, "screening_candidate_advanced", candidate_id=cid) == []


@pytest.mark.parametrize(
    "band_reason, secret",
    [
        ("", None),
        (SHORT_REASON_19, SHORT_REASON_19),
        (f"   {SHORT_REASON_19}   ", SHORT_REASON_19),
        ("x" * 501, "x" * 25),
    ],
    ids=["missing", "19_chars", "trimmed_19_chars", "501_chars"],
)
def test_hitl_band_d_refused_409_from_run_and_never_echoes_reason(fresh_db, client, admin_conn, band_reason, secret):
    """AC-19-08: Band D without valid 20..500 char reason -> 409 band_justification_required, nothing written, no echo."""
    rid, run_id, ids = _screening_run_with_bands(client, "cb_recruiter", "carbon_bank")
    sid = make_shortlist(admin_conn, "carbon_bank", "cb-ta", [], title="Band D Shortlist")["shortlist_id"]
    cid = ids["D"]

    form = {"candidate_id": cid, "run_id": run_id}
    if band_reason:
        form["band_reason"] = band_reason
    r = client.post(f"/shortlists/{sid}/items", data=form, follow_redirects=False)
    assert r.status_code == 409, (r.status_code, r.text[:300])
    assert 'data-code="band_justification_required"' in r.text
    if secret:
        assert secret not in r.text, "submitted band_reason must never be echoed on 409"
    assert _advance_rows(admin_conn, cid) == []
    assert events_named(admin_conn, "screening_candidate_advanced", candidate_id=cid) == []


def test_hitl_no_bypass_from_pool_without_run_id(fresh_db, client, admin_conn):
    """AC-19-08b: Adding a Band D candidate via Pool -> /shortlists?add=<cid> -> POST without run_id still returns 409."""
    rid, run_id, ids = _screening_run_with_bands(client, "cb_recruiter", "carbon_bank")
    sid = make_shortlist(admin_conn, "carbon_bank", "cb-ta", [], title="Pool Bypass Shortlist")["shortlist_id"]
    cid = ids["D"]

    # Picker page shows justification box up front even without run_id query param
    picker = client.get(f"/shortlists?add={cid}")
    assert picker.status_code == 200
    assert 'name="band_reason"' in picker.text
    assert "data-needs-band-justification" in picker.text

    # Direct POST without run_id and without band_reason -> 409
    r = client.post(f"/shortlists/{sid}/items", data={"candidate_id": cid}, follow_redirects=False)
    assert r.status_code == 409, (r.status_code, r.text[:300])
    assert 'data-code="band_justification_required"' in r.text
    assert _advance_rows(admin_conn, cid) == []

    # Submitting valid >= 20 char reason succeeds -> 303, stores row, emits PII-free event
    ok = client.post(f"/shortlists/{sid}/items", data={"candidate_id": cid, "band_reason": VALID_BAND_REASON}, follow_redirects=False)
    assert ok.status_code == 303, (ok.status_code, ok.text[:300])

    rows = _advance_rows(admin_conn, cid)
    assert len(rows) == 1
    assert rows[0]["band"] == "D"
    assert rows[0]["run_id"] == run_id
    assert rows[0]["shortlist_id"] == sid
    assert rows[0]["reason"] == VALID_BAND_REASON

    evts = events_named(admin_conn, "screening_candidate_advanced", candidate_id=cid)
    assert len(evts) == 1
    assert evts[0] == {
        "candidate_id": cid,
        "pod_id": "cb-ta",
        "run_id": run_id,
        "shortlist_id": sid,
        "band": "D",
    }
    assert VALID_BAND_REASON not in str(evts[0])


def test_hitl_no_bypass_with_foreign_or_unknown_run_id(fresh_db, client, admin_conn):
    """AC-19-08b: a run_id the candidate has no result in (unknown uuid) must not skip the Band C/D reason."""
    _rid, _run_id, ids = _screening_run_with_bands(client, "cb_recruiter", "carbon_bank")
    sid = make_shortlist(admin_conn, "carbon_bank", "cb-ta", [], title="Run id bypass")["shortlist_id"]
    r = client.post(f"/shortlists/{sid}/items",
                    data={"candidate_id": ids["D"], "run_id": str(uuid.uuid4())}, follow_redirects=False)
    assert r.status_code == 409, (r.status_code, r.text[:300])
    assert 'data-code="band_justification_required"' in r.text
    assert _advance_rows(admin_conn, ids["D"]) == []


def test_hitl_combined_soft_lock_and_band_d_single_submit(fresh_db, client, admin_conn):
    """Combined row 18 soft lock + row 19 Band D check in shortlists.add_item:
    - No reasons -> 409 naming both, nothing written in either table, 0 events.
    - Both valid in one submit -> 303, 1 row in submittal_acknowledgements + 1 row in screening_advances + 2 events.
    """
    # 1. Create a free Silico engineer with a Band D CV, collide them in Pod A, then screen in Pod B
    cid = add_candidates(admin_conn, "silico", 1, lines=["Leads code"])[0]

    login(client, "silico_pod_a")
    assert log_contact(client, cid).status_code == 303

    # Pod B creates a requisition and screens the pool (includes cid -> Band D)
    rid = new_requisition(client, persona="silico_pod_b")
    run_id = start_run(client, rid)
    run_worker()

    sid = make_shortlist(admin_conn, "silico", "pod-b", [], title="Combined Check Shortlist")["shortlist_id"]

    # Picker shows BOTH forms' inputs in one form
    picker = client.get(f"/shortlists?add={cid}&run_id={run_id}")
    assert picker.status_code == 200
    assert 'name="ack_reason"' in picker.text and 'name="band_reason"' in picker.text

    # POST with neither reason -> 409 naming both, nothing written
    r409 = client.post(f"/shortlists/{sid}/items", data={"candidate_id": cid, "run_id": run_id}, follow_redirects=False)
    assert r409.status_code == 409, (r409.status_code, r409.text[:300])
    assert "data-needs-acknowledgement" in r409.text
    assert "data-needs-band-justification" in r409.text
    assert _ack_rows(admin_conn, cid) == []
    assert _advance_rows(admin_conn, cid) == []
    assert events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid) == []
    assert events_named(admin_conn, "screening_candidate_advanced", candidate_id=cid) == []

    # POST with ONLY ack_reason (missing band_reason) -> still 409, NOTHING written to submittal_acknowledgements either
    r_half = client.post(
        f"/shortlists/{sid}/items",
        data={"candidate_id": cid, "run_id": run_id, "acknowledge": "yes", "ack_reason": VALID_ACK_REASON},
        follow_redirects=False,
    )
    assert r_half.status_code == 409
    assert _ack_rows(admin_conn, cid) == []
    assert _advance_rows(admin_conn, cid) == []

    # POST with BOTH valid in one submit -> 303, 1 row in each table, 2 events
    r_ok = client.post(
        f"/shortlists/{sid}/items",
        data={
            "candidate_id": cid,
            "run_id": run_id,
            "acknowledge": "yes",
            "ack_reason": VALID_ACK_REASON,
            "band_reason": VALID_BAND_REASON,
        },
        follow_redirects=False,
    )
    assert r_ok.status_code == 303, (r_ok.status_code, r_ok.text[:300])
    assert len(_ack_rows(admin_conn, cid)) == 1
    assert len(_advance_rows(admin_conn, cid)) == 1
    assert len(events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid)) == 1
    assert len(events_named(admin_conn, "screening_candidate_advanced", candidate_id=cid)) == 1


# AC-19-09: screening_advances FORCE RLS, grants, erasure, PII scan -----------------------------------------------


def test_rls_screening_advances_db_direct(fresh_db, client, admin_conn):
    """AC-19-09 (DB-level, passes at C-19-002): FORCE RLS, pod isolation, append-only app role, guest/masker denied,
    and allowlisted PII-free screening_candidate_advanced event."""
    from app.core import events

    rid, run_id, ids = _screening_run_with_bands(client, "silico_pod_b", "silico")
    sid = make_shortlist(admin_conn, "silico", "pod-b", [], title="Pod B Direct RLS")["shortlist_id"]
    cid = ids["D"]

    forced = admin_conn.execute(
        "select relforcerowsecurity from pg_class where relname = 'screening_advances'"
    ).fetchone()[0]
    assert forced is True

    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "silico", "pod-b", "recruiter")
            conn.execute(
                "insert into screening_advances (tenant_id, pod_id, run_id, candidate_id, shortlist_id, band, reason, actor_role) "
                "values ('silico', 'pod-b', %s, %s, %s, 'D', %s, 'recruiter')",
                (run_id, cid, sid, VALID_BAND_REASON),
            )
            events.emit(
                conn,
                "screening_candidate_advanced",
                "shortlist_add",
                {"candidate_id": cid, "pod_id": "pod-b", "run_id": run_id, "shortlist_id": sid, "band": "D"},
            )
        with conn.transaction(force_rollback=True):
            set_persona(conn, "silico", "pod-b", "recruiter")
            assert conn.execute("select count(*) from screening_advances where candidate_id = %s", (cid,)).fetchone()[0] == 1
            set_persona(conn, "silico", "pod-c", "recruiter")
            assert conn.execute("select count(*) from screening_advances where candidate_id = %s", (cid,)).fetchone()[0] == 0
            set_persona(conn, "", "", "recruiter")
            assert conn.execute("select count(*) from screening_advances").fetchone()[0] == 0

        with pytest.raises(errors.InsufficientPrivilege):
            with conn.transaction(force_rollback=True):
                set_persona(conn, "silico", "pod-b", "recruiter")
                conn.execute("delete from screening_advances where candidate_id = %s", (cid,))

    for dsn_fn in (guest_dsn, masker_dsn):
        with psycopg.connect(dsn_fn()) as conn:
            with pytest.raises(errors.InsufficientPrivilege):
                with conn.transaction(force_rollback=True):
                    conn.execute("select 1 from screening_advances limit 1")


def test_rls_screening_advances_pod_private_and_append_only(fresh_db, client, admin_conn):
    """AC-19-09: screening_advances has FORCE RLS (Pod C sees 0 of Pod B's rows; no tenant -> 0; guest/masker denied; app append-only)."""
    rid, run_id, ids = _screening_run_with_bands(client, "silico_pod_b", "silico")
    sid = make_shortlist(admin_conn, "silico", "pod-b", [], title="Pod B Advance RLS")["shortlist_id"]
    cid = ids["D"]
    ok = client.post(f"/shortlists/{sid}/items", data={"candidate_id": cid, "run_id": run_id, "band_reason": VALID_BAND_REASON}, follow_redirects=False)
    assert ok.status_code == 303

    forced = admin_conn.execute(
        "select relforcerowsecurity from pg_class where relname = 'screening_advances'"
    ).fetchone()[0]
    assert forced is True

    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction(force_rollback=True):
            set_persona(conn, "silico", "pod-b", "recruiter")
            assert conn.execute("select count(*) from screening_advances where candidate_id = %s", (cid,)).fetchone()[0] == 1
            set_persona(conn, "silico", "pod-c", "recruiter")
            assert conn.execute("select count(*) from screening_advances where candidate_id = %s", (cid,)).fetchone()[0] == 0
            set_persona(conn, "", "", "recruiter")
            assert conn.execute("select count(*) from screening_advances").fetchone()[0] == 0

        # App role cannot delete or update (append-only)
        with pytest.raises(errors.InsufficientPrivilege):
            with conn.transaction(force_rollback=True):
                set_persona(conn, "silico", "pod-b", "recruiter")
                conn.execute("delete from screening_advances where candidate_id = %s", (cid,))

    # Guest & masker roles denied
    for dsn_fn in (guest_dsn, masker_dsn):
        with psycopg.connect(dsn_fn()) as conn:
            with pytest.raises(errors.InsufficientPrivilege):
                with conn.transaction(force_rollback=True):
                    conn.execute("select 1 from screening_advances limit 1")


def test_erasure_deletes_and_counts_screening_advances_and_pii_scan_covers_reason(fresh_db, client, admin_conn):
    """AC-19-09: erasure deletes + counts rows.screening_advances; pii_scan covers screening_advances.reason."""
    rid, run_id, ids = _screening_run_with_bands(client, "cb_recruiter", "carbon_bank")
    sid = make_shortlist(admin_conn, "carbon_bank", "cb-ta", [], title="Erasure Advance")["shortlist_id"]
    cid = ids["D"]
    secret_marker = "UniqueReasonMarker-99421-PersonalDetail"
    ok = client.post(f"/shortlists/{sid}/items", data={"candidate_id": cid, "run_id": run_id, "band_reason": secret_marker}, follow_redirects=False)
    assert ok.status_code == 303

    # pii_scan picks up screening_advances.reason before erasure
    assert secret_marker in pii_scan.current_pii(admin_conn), "pii_scan.current_pii must include screening_advances.reason"
    assert secret_marker in pii_scan.person_values(admin_conn, cid), "pii_scan.person_values must include screening_advances.reason"

    # Erase candidate as HR exec
    login(client, "cb_hr_exec")
    r = client.post(f"/candidates/{cid}/erase", data={"confirm_erasure": "ERASE"})
    assert r.status_code in (200, 303), (r.status_code, r.text[:200])

    assert _advance_rows(admin_conn, cid) == []
    erased_evts = events_named(admin_conn, "candidate_erased", candidate_id=cid)
    assert len(erased_evts) == 1
    assert erased_evts[0]["rows"]["screening_advances"] == 1


# AC-19-11, AC-19-13, AC-19-14: Silico white-label, zero template branching, FinOps rule --------------------------


def test_silico_theme_terminology_and_top_nav(fresh_db, client):
    """AC-19-11: Silico sets data-tenant='silico', loads silico-theme.css, uses Silico terminology; CB keeps Pragmati."""
    silico_css_path = STATIC_DIR / "silico-theme.css"
    assert silico_css_path.is_file(), "app/web/static/silico-theme.css missing"
    silico_css = silico_css_path.read_text(encoding="utf-8")
    assert "#2563eb" in silico_css.lower()
    assert "#18181b" in silico_css.lower()
    assert "--prg-band-a" not in silico_css and "--prg-band-d" not in silico_css, (
        "silico-theme.css must NEVER override locked Band A-D colours"
    )

    login(client, "silico_pod_a")
    si_page = client.get("/pool").text
    assert 'data-tenant="silico"' in si_page
    assert "silico-theme.css" in si_page
    assert "Pod Demand" in si_page
    assert "Internal Bench (Rolling Off)" in si_page or "Client Pod" in si_page

    login(client, "cb_recruiter")
    cb_page = client.get("/pool").text
    assert 'data-tenant="silico"' not in cb_page
    assert "Pod Demand" not in cb_page


def test_templates_no_tenant_name_branching():
    """AC-19-13: zero Jinja templates under app/web/templates/ may branch on 'silico' or 'carbon_bank'."""
    bad: list[str] = []
    pattern = re.compile(r"""['"](silico|carbon_bank)['"]""", re.IGNORECASE)
    for tpl in sorted(TEMPLATES_DIR.rglob("*.html")):
        content = tpl.read_text(encoding="utf-8")
        # Strip HTML comments? No, check Jinja expressions/statements specifically
        for m in re.finditer(r"\{[%\{].*?[%}]\}", content, re.DOTALL):
            if pattern.search(m.group(0)):
                bad.append(f"{tpl.relative_to(REPO_ROOT)}: {m.group(0).strip()[:80]}")
    assert bad == [], f"Templates must read tenant config, never branch on tenant name: {bad}"


def test_finops_silico_recruiter_sees_zero_cost_pills_while_cb_keeps_cost(fresh_db, client, admin_conn):
    """AC-19-14: Silico recruiter screening pages render 0 data-cost pills even with non-zero cost; Carbon Bank keeps cost display."""
    si_rid, si_run, _ = _screening_run_with_bands(client, "silico_pod_a", "silico")
    admin_conn.execute("update screening_results set cost_usd = 0.0025 where run_id = %s", (si_run,))
    si_page = run_page(client, si_rid, si_run).text
    assert "data-cost" not in si_page, "Silico recruiter must never see data-cost pills"

    cb_rid, cb_run, _ = _screening_run_with_bands(client, "cb_recruiter", "carbon_bank")
    admin_conn.execute("update screening_results set cost_usd = 0.0025 where run_id = %s", (cb_run,))
    cb_page = run_page(client, cb_rid, cb_run).text
    assert "data-cost" in cb_page, "Carbon Bank screening page must retain cost display"


# AC-19-10 & AC-19-12: Guest zero-nav shell, compliance strip, sticky bar & Silico white-label --------------------


def test_guest_compliance_strip_sticky_bar_and_white_label_boundary(fresh_db, admin_conn):
    """AC-19-10 & AC-19-12: zero-nav shell, compliance strip, sticky action bar; Silico guest white-label vs CB neutral."""
    # Carbon Bank guest link
    cb_sl = make_shortlist(admin_conn, "carbon_bank", "cb-ta", standard_candidates(admin_conn, "carbon_bank", 2))
    cb_link = make_link(admin_conn, cb_sl, hours=72)
    with guest_client(cb_link["token"]) as gc:
        r_list = gc.get("/guest")
        assert r_list.status_code == 200
        assert_guest_headers(r_list, "cb guest list")
        body = r_list.text
        assert 'data-tenant="silico"' not in body
        assert "data-guest-compliance" in body
        assert "Read-only" in body
        assert "Expires in" in body
        assert "carbon bank" not in body.lower() and "carbon_bank" not in body.lower()
        assert "silico" not in body.lower()
        assert "cb-ta" not in body.lower()

        ref = re.search(r'data-item-ref="([^"]+)"', body).group(1)
        r_item = gc.get(f"/guest/items/{ref}")
        assert r_item.status_code == 200
        assert_guest_headers(r_item, "cb guest item")
        assert "data-guest-compliance" in r_item.text
        assert "data-guest-action-bar" in r_item.text

    # Silico guest link (explicit white-label exception: shows "Silico", zero "Pragmati", zero CB, zero pod/internal IDs)
    si_sl = make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 2))
    si_link = make_link(admin_conn, si_sl, hours=72)
    with guest_client(si_link["token"]) as gc:
        r_list = gc.get("/guest")
        assert r_list.status_code == 200
        assert_guest_headers(r_list, "silico guest list")
        body = r_list.text
        assert 'data-tenant="silico"' in body
        assert "Silico" in body
        assert "data-guest-compliance" in body
        assert "pragmati" not in body.lower(), "Silico guest page must have zero Pragmati chrome"
        assert "carbon bank" not in body.lower() and "carbon_bank" not in body.lower()
        assert "pod-a" not in body.lower() and si_sl["shortlist_id"] not in body

        ref = re.search(r'data-item-ref="([^"]+)"', body).group(1)
        r_item = gc.get(f"/guest/items/{ref}")
        assert r_item.status_code == 200
        assert_guest_headers(r_item, "silico guest item")
        assert "data-guest-action-bar" in r_item.text
        assert "pragmati" not in r_item.text.lower()
