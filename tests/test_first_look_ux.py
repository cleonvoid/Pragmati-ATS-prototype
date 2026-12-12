"""SPEC-17 (C-17-001): First-look UX — nav labels, page hints, Start here, pipeline status, blank-field wording, empty states.

Covers AC-17-01, AC-17-02, AC-17-03, AC-17-04, AC-17-05.
"""

import re

import pytest

from conftest import (
    add_candidates,
    admin_conn,
    events_named,
    free_cb_candidates,
    l9_record,
    log_contact,
    login,
    make_shortlist,
    new_cccd,
    offer,
    place,
    run_worker,
    search,
    standard_candidates,
    unlocked,
)


def _row_for(html_text: str, candidate_id: str) -> str:
    marker = f'data-candidate-id="{candidate_id}"'
    assert marker in html_text, f"candidate {candidate_id} missing from pool results"
    return html_text.split(marker, 1)[1].split("</tr>", 1)[0]


# AC-17-01: Nav labels and page hints ----------------------------------------------------------------------------------


def test_nav_labels_and_page_hints_carbon_bank(seeded_db, client):
    login(client, "cb_recruiter")
    for path in ("/", "/pool", "/imports", "/requisitions", "/shortlists", "/hires", "/impact"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "data-page-hint" in r.text, f"missing data-page-hint on {path}"
        assert "<main>" in r.text
    nav = client.get("/pool").text
    assert ">Start here<" in nav
    assert ">Pool<" in nav
    assert ">Board imports<" in nav
    assert ">Requisitions<" in nav
    assert ">Shortlists<" in nav
    assert 'data-nav="hires"' in nav and ">Accepted offers<" in nav
    assert ">Impact<" in nav


def test_nav_labels_silico_and_restricted_personas(seeded_db, client):
    login(client, "silico_pod_a")
    nav = client.get("/pool").text
    assert 'data-nav="hires"' in nav and ">Placements<" in nav
    assert ">Board imports<" in nav and ">Start here<" in nav

    login(client, "cb_branch_manager")
    approver = client.get("/requisitions")
    assert approver.status_code == 200 and "data-page-hint" in approver.text
    assert ">Requisitions<" in approver.text
    assert ">Start here<" not in approver.text and ">Pool<" not in approver.text

    login(client, "silico_delivery_lead")
    lead = client.get("/")
    assert lead.status_code == 200 and ">Start here<" in lead.text and 'data-nav="pool"' in lead.text and ">Internal Bench (Rolling Off)<" in lead.text and ">Impact<" in lead.text
    assert ">Board imports<" not in lead.text and ">Shortlists<" not in lead.text and 'data-nav="hires"' not in lead.text


# AC-17-03: Start here landing page ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "persona,expected_links",
    [
        ("cb_recruiter", ["/imports", "/pool", "/hires"]),
        ("cb_hr_exec", ["/imports", "/pool", "/requisitions"]),
        ("silico_pod_a", ["/pool", "/shortlists", "/requisitions"]),
        ("silico_delivery_lead", ["/pool", "/impact"]),
    ],
)
def test_start_here_renders_persona_tasks_and_preserves_scope(seeded_db, client, persona, expected_links):
    login(client, persona)
    r = client.get("/")
    assert r.status_code == 200
    assert "data-start-here" in r.text
    tasks = re.findall(r'data-task="([^"]+)"', r.text)
    assert 2 <= len(tasks) <= 3, (persona, tasks)
    for href in expected_links:
        assert f'href="{href}"' in r.text, (persona, href)
    assert re.search(r"Candidates visible:\s*\d+", r.text)


# AC-17-04 & AC-17-05: Blank seniority/availability + Pool initial load + empty states ---------------------------------


def test_blank_seniority_and_availability_say_not_given_by_the_board(seeded_db, client, admin_conn):
    cb_cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    login(client, "cb_recruiter")
    res = client.get("/pool/results").text
    row = _row_for(res, cb_cid)
    assert 'data-availability=""' in row
    assert "Not given by the board" in row
    assert "seniority not set" not in row.lower()

    profile = client.get(f"/candidates/{cb_cid}").text
    assert profile.count("Not given by the board") >= 2

    # Silico's 40 seeded engineers still show real seniority and availability.
    login(client, "silico_pod_a")
    si_res = client.get("/pool/results").text
    assert "Not given by the board" not in si_res
    assert "Available" in si_res or "assigned" in si_res.lower()


def test_pool_initial_load_shows_candidates_without_emitting_pool_search(fresh_db, client, admin_conn):
    login(client, "cb_recruiter")
    before = len(events_named(admin_conn, "pool_search"))
    r = client.get("/pool")
    assert r.status_code == 200
    assert 'hx-get="/pool/results?initial=1"' in r.text and 'hx-trigger="load"' in r.text
    init_res = client.get("/pool/results", params={"initial": "1"})
    assert init_res.status_code == 200 and "data-candidate-id=" in init_res.text
    assert len(events_named(admin_conn, "pool_search")) == before, "initial load must not emit a synthetic pool_search"
    assert client.get("/pool/results").status_code == 200
    assert len(events_named(admin_conn, "pool_search")) == before + 1


def test_empty_states_include_direct_next_action_links(fresh_db, client):
    login(client, "cb_recruiter")
    sl = client.get("/shortlists").text
    assert 'href="/pool"' in sl or 'action="/shortlists"' in sl
    # Empty search result offers a clear path.
    empty = client.get("/pool/results", params={"skill": "NoSuchSkillXYZ"}).text
    assert 'href="/pool"' in empty or 'href="/imports"' in empty


# AC-17-02: Pipeline status and next action (RLS-safe) -----------------------------------------------------------------


def test_pipeline_status_stages_and_next_actions_carbon_bank(unlocked, client, admin_conn):
    c_pool, c_sub, c_short, c_prog, c_hired = free_cb_candidates(admin_conn, 5)
    login(client, "cb_recruiter")

    # Submitted
    assert log_contact(client, c_sub).status_code == 303
    # Shortlisted
    sl = make_shortlist(admin_conn, "carbon_bank", "cb-ta", [c_short], title="CB shortlist")
    # Hired (sent)
    r = offer(client, c_hired, new_cccd())
    assert r.status_code == 303
    run_worker()
    # Offer in progress (accepted)
    admin_conn.execute(
        "insert into hires (tenant_id, pod_id, candidate_id, national_id, branch_code, start_date, status) "
        "values ('carbon_bank', 'cb-ta', %s, %s, 'CB-HN-01', '2027-01-04', 'accepted')",
        (c_prog, new_cccd()),
    )

    page = client.get("/pool/results").text
    assert 'data-pipeline-status="in_pool"' in _row_for(page, c_pool)
    assert 'data-next-action="shortlist"' in _row_for(page, c_pool)

    assert 'data-pipeline-status="submitted"' in _row_for(page, c_sub)
    assert 'data-next-action="shortlist"' in _row_for(page, c_sub)

    assert 'data-pipeline-status="shortlisted"' in _row_for(page, c_short)
    assert 'data-next-action="view-shortlist"' in _row_for(page, c_short)
    assert f'/shortlists/{sl["shortlist_id"]}' in _row_for(page, c_short)

    assert 'data-pipeline-status="offer_in_progress"' in _row_for(page, c_prog)
    assert 'data-next-action="view-offer"' in _row_for(page, c_prog)

    assert 'data-pipeline-status="hired"' in _row_for(page, c_hired)
    assert 'data-next-action="view-offer"' in _row_for(page, c_hired)

    # Candidate page header shows status and Add to shortlist (not hidden inside CV tab only).
    prof = client.get(f"/candidates/{c_pool}").text
    assert 'data-pipeline-status="in_pool"' in prof
    header_part = prof.split('<nav class="tabs"', 1)[0]
    assert 'data-action="add-to-shortlist"' in header_part

    # L9 candidate: recruiter never sees it; HR exec sees it with view-profile only (never shortlist).
    l9_id = str(l9_record(admin_conn)[0])
    assert l9_id not in page
    login(client, "cb_hr_exec")
    hr_page = client.get("/pool/results").text
    l9_row = _row_for(hr_page, l9_id)
    assert 'data-next-action="view-profile"' in l9_row
    assert 'data-next-action="shortlist"' not in l9_row


def test_pipeline_status_silico_pod_isolation_and_rolloff_returns_to_pool(fresh_db, client, admin_conn):
    c_a, c_b = standard_candidates(admin_conn, "silico", 2)
    # Pod A shortlists c_a and places c_b.
    make_shortlist(admin_conn, "silico", "pod-a", [c_a], title="Pod A only")
    login(client, "silico_pod_a")
    assert place(client, c_b).status_code == 303

    pa = client.get("/pool/results").text
    assert 'data-pipeline-status="shortlisted"' in _row_for(pa, c_a)
    assert 'data-pipeline-status="offer_in_progress"' in _row_for(pa, c_b)

    # Pod B must NOT see Pod A's shortlist or in-progress hire; sees placed only via availability.
    login(client, "silico_pod_b")
    pb = client.get("/pool/results").text
    assert 'data-pipeline-status="in_pool"' in _row_for(pb, c_a)
    assert 'data-pipeline-status="placed"' in _row_for(pb, c_b)
    assert 'data-next-action="view-profile"' in _row_for(pb, c_b)
    assert "pod-a" not in pb.lower()

    # Delivery lead sees view-profile only on every row.
    login(client, "silico_delivery_lead")
    dl = client.get("/pool/results").text
    assert 'data-pipeline-status="in_pool"' in _row_for(dl, c_a)
    assert 'data-pipeline-status="placed"' in _row_for(dl, c_b)
    assert 'data-next-action="shortlist"' not in dl
    assert 'data-next-action="view-offer"' not in dl

    # Simulate sent placement then Bench ERP roll-off: engineer returns to in_pool, NOT hired (Q2).
    admin_conn.execute("update hires set status = 'sent' where candidate_id = %s", (c_b,))
    admin_conn.execute(
        "update candidates set availability = 'available', available_from = current_date where id = %s",
        (c_b,),
    )
    login(client, "silico_pod_a")
    pa_after = client.get("/pool/results").text
    assert 'data-pipeline-status="in_pool"' in _row_for(pa_after, c_b)
