"""C-18-001: acceptance tests for row 18, cross-pod soft lock (double-pitch warning; SPEC-18).

AC-18-01 … AC-18-13 written before any product code, so every later card has an executable target.

Name keywords for `pytest -k`:
  action  — AC-18-01..05, 11, 13 (server-side soft lock on Log contact & shortlist add)
  rls     — AC-18-07 (submittal_acknowledgements RLS and role grants)
  erasure — AC-18-10 (erasure deletes + counts acknowledgements; PII scan covers reason)
  page    — AC-18-06, 08, 13 (anonymity, submitted_elsewhere status, warning ask/info UI)
  impact  — AC-18-09 (/impact pitch tile for Silico only, since demo_reset)
  race    — AC-18-12 (plain POST after collision + concurrent wait via pg_blocking_pids)
"""

import html
import re

import psycopg
import pytest
from psycopg import errors

import pii_scan
from conftest import (
    add_candidates,
    app_dsn,
    events_named,
    free_cb_candidates,
    guest_dsn,
    log_contact,
    login,
    make_shortlist,
    masker_dsn,
    place,
    set_persona,
    submittals_of,
)
from test_placement_lock import Holding, assert_waits_on, finish, free_engineer, main_of, web_in_thread

VALID_REASON = "Client requested a backend Go specialist with prior fintech delivery."
SHORT_REASON_19 = "Too short reason 19"  # exactly 19 chars
POD_A_LEAK = re.compile(r"\bpod[\s_-]?a\b", re.IGNORECASE)


def _collided_engineer(client, admin_conn) -> str:
    """A free Silico engineer on whom Pod A has just logged contact (one active Pod A submittal)."""
    cid = free_engineer(admin_conn)
    login(client, "silico_pod_a")
    r = log_contact(client, cid)
    assert r.status_code == 303, r.text
    assert submittals_of(admin_conn, cid) == {"pod-a": "active"}
    return cid


def _ack_rows(admin_conn, candidate_id: str) -> list[dict]:
    cur = admin_conn.execute(
        "select tenant_id, pod_id, candidate_id::text, action, reason, other_pods "
        "from submittal_acknowledgements where candidate_id = %s order by created_at, id",
        (candidate_id,),
    )
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _pool_row(page: str, candidate_id: str) -> str:
    marker = f'data-candidate-id="{candidate_id}"'
    assert marker in page, f"candidate {candidate_id} not found in pool results"
    start = page.index(marker)
    nxt = page.find("data-candidate-id=", start + 1)
    return page[start : nxt if nxt != -1 else len(page)]


def _impact_values(client, persona: str) -> tuple[str, dict[str, bool], dict[str, str | None]]:
    login(client, persona)
    r = client.get("/impact")
    assert r.status_code == 200, r.text
    main = main_of(r.text)
    tiles = {
        m.group(1): "data-empty" in m.group(0)
        for m in re.finditer(r'<section\b[^>]*\bdata-tile="([^"]+)"[^>]*>', main)
    }
    values: dict[str, str | None] = {}
    for m in re.finditer(r'<\w+\b([^>]*\bdata-value="([^"]+)"[^>]*)>', main):
        attrs, key = m.group(1), m.group(2)
        raw = re.search(r'data-raw="([^"]*)"', attrs)
        values[key] = None if "data-empty" in attrs else html.unescape(raw.group(1)) if raw else "MISSING"
    return main, tiles, values


# AC-18-01, AC-18-02, AC-18-03: Log contact soft lock -------------------------------------------------------------


def test_action_log_contact_without_acknowledgement_is_409(fresh_db, client, admin_conn):
    """AC-18-01: Pod B Log contact without acknowledgement -> 409 needs_acknowledgement, nothing written."""
    cid = _collided_engineer(client, admin_conn)
    login(client, "silico_pod_b")
    r = log_contact(client, cid)
    assert r.status_code == 409, (r.status_code, r.text[:200])
    assert "data-needs-acknowledgement" in r.text
    assert 'data-code="needs_acknowledgement"' in r.text
    assert submittals_of(admin_conn, cid) == {"pod-a": "active"}
    assert [e for e in events_named(admin_conn, "contact_logged", candidate_id=cid) if e.get("pod_id") == "pod-b"] == []
    assert events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid) == []
    assert _ack_rows(admin_conn, cid) == []


@pytest.mark.parametrize(
    "form, expected_problem, secret_reason",
    [
        ({"acknowledge": "yes", "ack_reason": SHORT_REASON_19}, "at least 20", SHORT_REASON_19),
        ({"acknowledge": "yes", "ack_reason": f"   {SHORT_REASON_19}   "}, "at least 20", SHORT_REASON_19),
        ({"acknowledge": "yes", "ack_reason": "   "}, "at least 20", None),
        ({"acknowledge": "yes", "ack_reason": "x" * 501}, "at most 500", "x" * 20),
        ({"ack_reason": VALID_REASON}, "Tick the box", VALID_REASON),
        ({"acknowledge": "no", "ack_reason": VALID_REASON}, "Tick the box", VALID_REASON),
    ],
    ids=["19_chars", "trimmed_19_chars", "whitespace_only", "501_chars", "missing_checkbox", "wrong_checkbox"],
)
def test_action_log_contact_bad_acknowledgement_is_409_and_never_echoes_reason(
    fresh_db, client, admin_conn, form, expected_problem, secret_reason
):
    """AC-18-02: invalid reason or unchecked box -> 409 needs_acknowledgement, nothing written, reason absent from body."""
    cid = _collided_engineer(client, admin_conn)
    login(client, "silico_pod_b")
    r = client.post(f"/candidates/{cid}/contact", data=form, follow_redirects=False)
    assert r.status_code == 409, (r.status_code, r.text[:200])
    body = html.unescape(r.text)
    assert "data-needs-acknowledgement" in body
    assert 'data-code="needs_acknowledgement"' in body
    assert expected_problem.lower() in body.lower()
    if secret_reason:
        assert secret_reason not in body, "the submitted reason must never be echoed in the 409 response"
    assert submittals_of(admin_conn, cid) == {"pod-a": "active"}
    assert [e for e in events_named(admin_conn, "contact_logged", candidate_id=cid) if e.get("pod_id") == "pod-b"] == []
    assert events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid) == []
    assert _ack_rows(admin_conn, cid) == []


def test_action_log_contact_valid_acknowledgement_commits_submittal_row_and_event(fresh_db, client, admin_conn):
    """AC-18-03: valid acknowledgement -> 303, active submittal, one ack row, one allowlisted event (no reason)."""
    cid = _collided_engineer(client, admin_conn)
    login(client, "silico_pod_b")
    r = client.post(
        f"/candidates/{cid}/contact",
        data={"acknowledge": "yes", "ack_reason": VALID_REASON},
        follow_redirects=False,
    )
    assert r.status_code == 303, (r.status_code, r.text[:200])
    assert r.headers["location"].endswith(f"/candidates/{cid}")
    assert submittals_of(admin_conn, cid) == {"pod-a": "active", "pod-b": "active"}

    acks = _ack_rows(admin_conn, cid)
    assert acks == [
        {
            "tenant_id": "silico",
            "pod_id": "pod-b",
            "candidate_id": cid,
            "action": "log_contact",
            "reason": VALID_REASON,
            "other_pods": 1,
        }
    ]

    (ev,) = events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid)
    assert set(ev.keys()) == {"candidate_id", "pod_id", "action", "other_pods"}
    assert ev == {"candidate_id": cid, "pod_id": "pod-b", "action": "log_contact", "other_pods": 1}
    assert VALID_REASON not in repr(ev)
    assert [e for e in events_named(admin_conn, "contact_logged", candidate_id=cid) if e.get("pod_id") == "pod-b"] != []


# AC-18-04: Add to shortlist soft lock ----------------------------------------------------------------------------


def test_action_shortlist_add_soft_lock_refuses_and_accepts(fresh_db, client, admin_conn):
    """AC-18-04: same soft-lock checks on POST /shortlists/{sid}/items; existing refusals still come first."""
    cid = _collided_engineer(client, admin_conn)
    sl = make_shortlist(admin_conn, "silico", "pod-b", [], title="Pod B shortlist")
    sid = sl["shortlist_id"]

    login(client, "silico_pod_b")
    # 1. No acknowledgement -> 409 needs_acknowledgement
    r1 = client.post(f"/shortlists/{sid}/items", data={"candidate_id": cid}, follow_redirects=False)
    assert r1.status_code == 409, (r1.status_code, r1.text[:200])
    assert "data-needs-acknowledgement" in r1.text
    assert 'data-code="needs_acknowledgement"' in r1.text
    assert admin_conn.execute("select count(*) from shortlist_items where shortlist_id = %s", (sid,)).fetchone()[0] == 0
    assert events_named(admin_conn, "shortlist_item_added", shortlist_id=sid) == []

    # 2. 19-char reason / missing checkbox -> 409, reason not echoed, nothing written
    for form, secret in (
        ({"candidate_id": cid, "acknowledge": "yes", "ack_reason": SHORT_REASON_19}, SHORT_REASON_19),
        ({"candidate_id": cid, "ack_reason": VALID_REASON}, VALID_REASON),
    ):
        rb = client.post(f"/shortlists/{sid}/items", data=form, follow_redirects=False)
        assert rb.status_code == 409
        assert 'data-code="needs_acknowledgement"' in rb.text
        assert secret not in html.unescape(rb.text)
    assert admin_conn.execute("select count(*) from shortlist_items where shortlist_id = %s", (sid,)).fetchone()[0] == 0
    assert _ack_rows(admin_conn, cid) == []

    # 3. Valid acknowledgement -> 303, item added, 1 ack row, 1 allowlisted event
    r_ok = client.post(
        f"/shortlists/{sid}/items",
        data={"candidate_id": cid, "acknowledge": "yes", "ack_reason": VALID_REASON},
        follow_redirects=False,
    )
    assert r_ok.status_code == 303, (r_ok.status_code, r_ok.text[:200])
    assert admin_conn.execute(
        "select count(*) from shortlist_items where shortlist_id = %s and candidate_id = %s and removed_at is null",
        (sid, cid),
    ).fetchone()[0] == 1
    assert _ack_rows(admin_conn, cid) == [
        {
            "tenant_id": "silico",
            "pod_id": "pod-b",
            "candidate_id": cid,
            "action": "shortlist_add",
            "reason": VALID_REASON,
            "other_pods": 1,
        }
    ]
    (ev,) = events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid)
    assert ev == {"candidate_id": cid, "pod_id": "pod-b", "action": "shortlist_add", "other_pods": 1}

    # 4. Existing refusal (duplicate) wins before soft lock
    r_dup = client.post(f"/shortlists/{sid}/items", data={"candidate_id": cid}, follow_redirects=False)
    assert r_dup.status_code == 409
    assert 'data-refused="duplicate"' in r_dup.text
    assert 'data-code="needs_acknowledgement"' not in r_dup.text


# AC-18-05: Placed wins over soft lock ----------------------------------------------------------------------------


def test_action_placed_wins_even_with_valid_acknowledgement(bench, client, admin_conn):
    """AC-18-05: placed engineer is always refused as placed, with or without acknowledgement; no ack row written."""
    cid = _collided_engineer(client, admin_conn)
    login(client, "silico_pod_a")
    assert place(client, cid).status_code == 303

    sl = make_shortlist(admin_conn, "silico", "pod-b", [], title="Pod B placed test")
    sid = sl["shortlist_id"]
    login(client, "silico_pod_b")

    for data in ({}, {"acknowledge": "yes", "ack_reason": VALID_REASON}):
        r = client.post(f"/candidates/{cid}/contact", data=data, follow_redirects=False)
        assert r.status_code == 409
        assert "Placed by another pod" in html.unescape(r.text)
        assert 'data-code="needs_acknowledgement"' not in r.text

        rs = client.post(
            f"/shortlists/{sid}/items",
            data={"candidate_id": cid, **data},
            follow_redirects=False,
        )
        assert rs.status_code == 409
        assert 'data-refused="placed"' in rs.text
        assert 'data-code="needs_acknowledgement"' not in rs.text

    assert _ack_rows(admin_conn, cid) == []
    assert events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid) == []


# AC-18-06: Anonymity ---------------------------------------------------------------------------------------------


def test_page_anonymity_never_reveals_other_pod_id_or_name(fresh_db, client, admin_conn):
    """AC-18-06: Pod A's id/name absent from Pod B's profile, pool rows, 409 fragments, picker, console, events."""
    cid = _collided_engineer(client, admin_conn)
    sl = make_shortlist(admin_conn, "silico", "pod-b", [], title="Anon shortlist")
    sid = sl["shortlist_id"]
    login(client, "silico_pod_b")

    prof = main_of(client.get(f"/candidates/{cid}").text)
    pool_html = html.unescape(client.get("/pool/results").text)
    r409_contact = client.post(f"/candidates/{cid}/contact", follow_redirects=False)
    assert r409_contact.status_code == 409
    r409_sl = client.post(f"/shortlists/{sid}/items", data={"candidate_id": cid}, follow_redirects=False)
    assert r409_sl.status_code == 409
    picker = main_of(client.get(f"/shortlists?add={cid}").text)

    # Acknowledge so an event lands in /events/recent too
    assert client.post(
        f"/candidates/{cid}/contact",
        data={"acknowledge": "yes", "ack_reason": VALID_REASON},
        follow_redirects=False,
    ).status_code == 303
    console = html.unescape(client.get("/events/recent?all=1").text)

    for label, text in (
        ("candidate page", prof),
        ("pool results", pool_html),
        ("409 contact fragment", html.unescape(r409_contact.text)),
        ("409 shortlist page", main_of(r409_sl.text)),
        ("shortlist picker", picker),
        ("event console", console),
    ):
        assert not POD_A_LEAK.search(text), f"Pod A leaked in {label}"

    # No stored event property of submittal_collision_acknowledged carries another pod's id
    for ev in events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid):
        assert ev["pod_id"] == "pod-b"
        assert not POD_A_LEAK.search(repr(ev))


# AC-18-07: RLS and role grants -----------------------------------------------------------------------------------


def test_rls_acknowledgements_pod_private_and_role_grants(fresh_db, admin_conn):
    """AC-18-07: pod-scoped FORCE RLS, no-tenant returns 0, append-only for app, denied for guest & masker."""
    from app.core.events import emit

    cid = free_engineer(admin_conn)

    # Insert as pragmati_app in Pod B and emit the new event once (also exercises the allowlist for C-18-002).
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "silico", "pod-b", "recruiter")
            row_id = conn.execute(
                "insert into submittal_acknowledgements (tenant_id, pod_id, candidate_id, action, reason, other_pods) "
                "values ('silico', 'pod-b', %s, 'log_contact', %s, 1) returning id::text",
                (cid, VALID_REASON),
            ).fetchone()[0]
            assert conn.execute("select count(*) from submittal_acknowledgements where id = %s", (row_id,)).fetchone()[0] == 1
            emit(
                conn,
                "submittal_collision_acknowledged",
                "log_contact_button",
                {"candidate_id": cid, "pod_id": "pod-b", "action": "log_contact", "other_pods": 1},
            )

    # Pod C sees 0 of Pod B's rows; Carbon Bank sees 0; no tenant sees 0.
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "silico", "pod-c", "recruiter")
            assert conn.execute("select count(*) from submittal_acknowledgements").fetchone()[0] == 0
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            assert conn.execute("select count(*) from submittal_acknowledgements").fetchone()[0] == 0
        with conn.transaction():
            assert conn.execute("select count(*) from submittal_acknowledgements").fetchone()[0] == 0

        # Append-only: app cannot UPDATE or DELETE its own row.
        with pytest.raises(errors.InsufficientPrivilege):
            with conn.transaction():
                set_persona(conn, "silico", "pod-b", "recruiter")
                conn.execute("update submittal_acknowledgements set reason = %s where id = %s", ("x" * 25, row_id))
        with pytest.raises(errors.InsufficientPrivilege):
            with conn.transaction():
                set_persona(conn, "silico", "pod-b", "recruiter")
                conn.execute("delete from submittal_acknowledgements where id = %s", (row_id,))

    # Guest and masker roles: permission denied.
    for dsn_fn, role_name in ((guest_dsn, "pragmati_guest"), (masker_dsn, "pragmati_masker")):
        with psycopg.connect(dsn_fn()) as conn:
            with pytest.raises(errors.InsufficientPrivilege, match="permission denied"):
                with conn.transaction():
                    conn.execute("select count(*) from submittal_acknowledgements")


# AC-18-08: Status "Submitted in another pod" and warning UI ------------------------------------------------------


def test_page_status_submitted_elsewhere_and_warning_ui(fresh_db, client, admin_conn):
    """AC-18-08: pool + profile show submitted_elsewhere and warning UI; after acknowledged Log contact -> Submitted."""
    cid = _collided_engineer(client, admin_conn)
    login(client, "silico_pod_b")

    # Pool row: submitted_elsewhere
    row = _pool_row(html.unescape(client.get("/pool/results").text), cid)
    assert 'data-status="submitted_elsewhere"' in row
    assert "Submitted in another pod" in row

    # Candidate profile: status + ask warning with inputs
    prof = main_of(client.get(f"/candidates/{cid}").text)
    assert 'data-status="submitted_elsewhere"' in prof
    assert "Submitted in another pod" in prof
    assert 'data-collision-warning="ask"' in prof
    assert "Already submitted by another pod today. Pitching twice risks a double-pitch to clients." in prof
    assert 'name="acknowledge"' in prof
    assert 'name="ack_reason"' in prof

    # Age formatting: 1 day ago and 3 days ago (computed in SQL from submittal created_at)
    admin_conn.execute(
        "update submittals set created_at = now() - interval '1 day 2 hours' where candidate_id = %s and pod_id = 'pod-a'",
        (cid,),
    )
    assert "Already submitted by another pod 1 day ago." in main_of(client.get(f"/candidates/{cid}").text)
    admin_conn.execute(
        "update submittals set created_at = now() - interval '3 days 2 hours' where candidate_id = %s and pod_id = 'pod-a'",
        (cid,),
    )
    assert "Already submitted by another pod 3 days ago." in main_of(client.get(f"/candidates/{cid}").text)

    # Shortlist picker shows the warning too
    make_shortlist(admin_conn, "silico", "pod-b", [], title="Picker shortlist")
    picker = main_of(client.get(f"/shortlists?add={cid}").text)
    assert 'data-collision-warning="ask"' in picker
    assert 'name="acknowledge"' in picker
    assert 'name="ack_reason"' in picker

    # After Pod B acknowledges and logs contact -> status becomes Submitted on both pool and profile
    r = client.post(
        f"/candidates/{cid}/contact",
        data={"acknowledge": "yes", "ack_reason": VALID_REASON},
        follow_redirects=False,
    )
    assert r.status_code == 303
    row_after = _pool_row(html.unescape(client.get("/pool/results").text), cid)
    assert 'data-status="submitted"' in row_after
    assert "Submitted in another pod" not in row_after
    prof_after = main_of(client.get(f"/candidates/{cid}").text)
    assert 'data-status="submitted"' in prof_after
    assert "Submitted in another pod" not in prof_after


# AC-18-09: /impact double-pitch tile -----------------------------------------------------------------------------


def test_impact_pitch_tile_matches_sql_since_demo_reset_silico_only(bench, client, admin_conn):
    """AC-18-09: Silico /impact shows acknowledged & blocked counts since latest demo_reset; CB has no pitch tile."""
    _, cb_tiles, _ = _impact_values(client, "cb_recruiter")
    assert "pitch" not in cb_tiles

    # Generate 1 acknowledged warning and 1 placement block for Silico
    cid = _collided_engineer(client, admin_conn)
    login(client, "silico_pod_b")
    assert client.post(
        f"/candidates/{cid}/contact",
        data={"acknowledge": "yes", "ack_reason": VALID_REASON},
        follow_redirects=False,
    ).status_code == 303
    login(client, "silico_pod_a")
    assert place(client, cid).status_code == 303
    login(client, "silico_pod_b")
    assert log_contact(client, cid).status_code == 409

    def sql_pitch_counts() -> tuple[str, str]:
        ack, blk = admin_conn.execute(
            """
            select count(*) filter (where event_name = 'submittal_collision_acknowledged'),
                   count(*) filter (where event_name = 'submittal_collision_blocked')
              from events
             where tenant_id = 'silico'
               and id > coalesce((select max(id) from events where tenant_id = 'silico' and event_name = 'demo_reset'), 0)
            """
        ).fetchone()
        return str(ack), str(blk)

    main, si_tiles, vals = _impact_values(client, "silico_pod_a")
    assert "pitch" in si_tiles and si_tiles["pitch"] is False
    exp_ack, exp_blk = sql_pitch_counts()
    assert (exp_ack, exp_blk) == ("1", "1")
    assert vals.get("pitch.acknowledged") == exp_ack
    assert vals.get("pitch.blocked") == exp_blk
    assert "Double-pitch warnings acknowledged" in main
    assert "Double-pitches blocked" in main

    # Emit a demo_reset and one more block: counts must start after demo_reset
    admin_conn.execute(
        "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) "
        "values ('silico', 'demo_reset', 'seed_reset', '{}', '{\"hires\":0,\"outbox_rows\":0,\"workers\":0}')"
    )
    login(client, "silico_pod_b")
    assert log_contact(client, cid).status_code == 409
    _, _, vals_after = _impact_values(client, "silico_pod_a")
    exp_ack2, exp_blk2 = sql_pitch_counts()
    assert (exp_ack2, exp_blk2) == ("0", "1")
    assert vals_after.get("pitch.acknowledged") == exp_ack2
    assert vals_after.get("pitch.blocked") == exp_blk2


# AC-18-10: Erasure deletes & counts acknowledgements; PII scan covers reason -------------------------------------


def test_erasure_deletes_acknowledgements_and_pii_scan_covers_reason(fresh_db, client, admin_conn):
    """AC-18-10: erasure deletes submittal_acknowledgements, counts them, and PII scan finds no planted reason."""
    cid = add_candidates(admin_conn, "silico", 1)[0]
    planted_reason = "Confidential reason naming Nguyen Erasuretest phone 0987654321"
    admin_conn.execute(
        "insert into submittal_acknowledgements (tenant_id, pod_id, candidate_id, action, reason, other_pods) "
        "values ('silico', 'pod-b', %s, 'log_contact', %s, 1)",
        (cid, planted_reason),
    )

    # PII scan must include submittal_acknowledgements.reason in its scanned values (catches a planted leak into events)
    assert planted_reason in pii_scan.current_pii(admin_conn), "pii_scan.current_pii must read submittal_acknowledgements.reason"

    # Erase via API as Silico Delivery lead
    login(client, "silico_delivery_lead")
    r = client.delete(f"/v1/candidates/{cid}")
    assert r.status_code == 200, (r.status_code, r.text)
    body = r.json()
    assert body["rows"]["submittal_acknowledgements"] == 1
    assert admin_conn.execute(
        "select count(*) from submittal_acknowledgements where candidate_id = %s", (cid,)
    ).fetchone()[0] == 0
    assert pii_scan.find_everywhere(admin_conn, {planted_reason}) == []


# AC-18-11: Carbon Bank unaffected --------------------------------------------------------------------------------


def test_action_carbon_bank_never_answers_needs_acknowledgement(fresh_db, client, admin_conn):
    """AC-18-11: single-pod Carbon Bank Log contact and shortlist add never ask for acknowledgement."""
    cid = free_cb_candidates(admin_conn, 1)[0]
    login(client, "cb_recruiter")
    assert log_contact(client, cid).status_code == 303

    sl = make_shortlist(admin_conn, "carbon_bank", "cb-ta", [], title="CB shortlist")
    login(client, "cb_hr_exec")
    assert log_contact(client, cid).status_code == 303
    assert client.post(
        f"/shortlists/{sl['shortlist_id']}/items", data={"candidate_id": cid}, follow_redirects=False
    ).status_code == 303
    assert _ack_rows(admin_conn, cid) == []
    assert events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid) == []


# AC-18-12: Race (plain POST after page load + concurrent lock wait) ----------------------------------------------


def test_race_pod_b_plain_post_after_pod_a_contact_gets_409(fresh_db, client, admin_conn):
    """AC-18-12 (sequential): Pod B loaded page before collision; Pod A logs contact; Pod B's plain POST gets 409."""
    cid = free_engineer(admin_conn)
    login(client, "silico_pod_b")
    before = main_of(client.get(f"/candidates/{cid}").text)
    assert "data-collision-warning" not in before

    login(client, "silico_pod_a")
    assert log_contact(client, cid).status_code == 303

    login(client, "silico_pod_b")
    r = log_contact(client, cid)
    assert r.status_code == 409
    assert 'data-code="needs_acknowledgement"' in r.text
    assert submittals_of(admin_conn, cid) == {"pod-a": "active"}


def test_race_concurrent_contact_waits_on_candidate_lock_and_gets_409(fresh_db, admin_conn, monkeypatch):
    """AC-18-12 (concurrent): Pod A holds candidate lock in log_contact; Pod B waits (pg_blocking_pids), then gets 409."""
    from app.core import pool

    cid = free_engineer(admin_conn)
    holder = Holding(("silico", "pod-a"), lambda conn: pool.log_contact(conn, cid))
    assert holder.result == pool.CONTACT_LOGGED
    t, out = web_in_thread(monkeypatch, "silico_pod_b", lambda c: log_contact(c, cid))
    assert_waits_on(admin_conn, holder)
    finish(holder, t, out)
    assert out["response"].status_code == 409, out["response"].text[:200]
    assert 'data-code="needs_acknowledgement"' in out["response"].text
    assert submittals_of(admin_conn, cid) == {"pod-a": "active"}


def test_race_concurrent_shortlist_add_waits_on_candidate_lock_and_gets_409(fresh_db, admin_conn, monkeypatch):
    """AC-18-12 (concurrent shortlist add): Pod B's add_item takes the candidate lock, waits on Pod A, then gets 409."""
    from app.core import pool

    cid = free_engineer(admin_conn)
    sl = make_shortlist(admin_conn, "silico", "pod-b", [], title="Race shortlist")
    sid = sl["shortlist_id"]
    holder = Holding(("silico", "pod-a"), lambda conn: pool.log_contact(conn, cid))
    assert holder.result == pool.CONTACT_LOGGED
    t, out = web_in_thread(
        monkeypatch,
        "silico_pod_b",
        lambda c: c.post(f"/shortlists/{sid}/items", data={"candidate_id": cid}, follow_redirects=False),
    )
    assert_waits_on(admin_conn, holder)
    finish(holder, t, out)
    assert out["response"].status_code == 409, out["response"].text[:200]
    assert 'data-code="needs_acknowledgement"' in out["response"].text
    assert admin_conn.execute("select count(*) from shortlist_items where shortlist_id = %s", (sid,)).fetchone()[0] == 0


# AC-18-13: Own submittal skips ask + info-only warning + Q2 cover ------------------------------------------------


def test_action_and_page_own_submittal_skips_ask_and_shows_info_warning(fresh_db, client, admin_conn):
    """AC-18-13: Pod A logs first; Pod B acknowledges; neither Pod A nor Pod B is asked again; Pod A sees info warning."""
    cid = _collided_engineer(client, admin_conn)
    sl_a = make_shortlist(admin_conn, "silico", "pod-a", [], title="Pod A shortlist")
    sl_b = make_shortlist(admin_conn, "silico", "pod-b", [], title="Pod B shortlist")

    # Pod B acknowledges and logs contact -> 1 ack row, 1 event
    login(client, "silico_pod_b")
    assert client.post(
        f"/candidates/{cid}/contact",
        data={"acknowledge": "yes", "ack_reason": VALID_REASON},
        follow_redirects=False,
    ).status_code == 303
    assert len(_ack_rows(admin_conn, cid)) == 1
    assert len(events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid)) == 1

    # Pod A holds its own active submittal: page shows info-only warning (no inputs) and status Submitted
    login(client, "silico_pod_a")
    prof_a = main_of(client.get(f"/candidates/{cid}").text)
    assert 'data-collision-warning="info"' in prof_a
    assert 'name="ack_reason"' not in prof_a
    assert 'name="acknowledge"' not in prof_a
    assert 'data-status="submitted"' in prof_a

    # Pod A's Log contact and shortlist add succeed with no ack, no Pod A row, no new event
    assert log_contact(client, cid).status_code == 303
    assert client.post(
        f"/shortlists/{sl_a['shortlist_id']}/items", data={"candidate_id": cid}, follow_redirects=False
    ).status_code == 303
    assert [r["pod_id"] for r in _ack_rows(admin_conn, cid)] == ["pod-b"]
    assert len(events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid)) == 1
    assert 'data-status="shortlisted"' in main_of(client.get(f"/candidates/{cid}").text)

    # Pod B's later Log contact and shortlist add also go through without an acknowledgement or new event
    login(client, "silico_pod_b")
    assert log_contact(client, cid).status_code == 303
    assert client.post(
        f"/shortlists/{sl_b['shortlist_id']}/items", data={"candidate_id": cid}, follow_redirects=False
    ).status_code == 303
    assert len(_ack_rows(admin_conn, cid)) == 1
    assert len(events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid)) == 1


def test_action_q2_acknowledgement_covers_until_newer_other_pod_submittal(fresh_db, client, admin_conn):
    """Q2 cover: Pod B acknowledges on shortlist_add (no own submittal); covered for second shortlist_add until Pod C submits."""
    cid = _collided_engineer(client, admin_conn)
    sl1 = make_shortlist(admin_conn, "silico", "pod-b", [], title="Pod B first")
    sl2 = make_shortlist(admin_conn, "silico", "pod-b", [], title="Pod B second")

    login(client, "silico_pod_b")
    assert client.post(
        f"/shortlists/{sl1['shortlist_id']}/items",
        data={"candidate_id": cid, "acknowledge": "yes", "ack_reason": VALID_REASON},
        follow_redirects=False,
    ).status_code == 303
    # Still no own submittal, but covered by Pod B's acknowledgement (created_at >= Pod A's submittal created_at)
    assert client.post(
        f"/shortlists/{sl2['shortlist_id']}/items",
        data={"candidate_id": cid},
        follow_redirects=False,
    ).status_code == 303
    assert len(_ack_rows(admin_conn, cid)) == 1
    assert len(events_named(admin_conn, "submittal_collision_acknowledged", candidate_id=cid)) == 1

    # Pod C submits later (acknowledging Pod A), creating a newer other-pod active submittal
    login(client, "silico_pod_c")
    assert client.post(
        f"/candidates/{cid}/contact",
        data={"acknowledge": "yes", "ack_reason": VALID_REASON},
        follow_redirects=False,
    ).status_code == 303

    # Now Pod B (still no own submittal) is asked again on Log contact
    login(client, "silico_pod_b")
    r = log_contact(client, cid)
    assert r.status_code == 409
    assert 'data-code="needs_acknowledgement"' in r.text
