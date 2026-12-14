"""Row 11 (SPEC-11 AC-11-01..09): HTTP routes for internal interviews, blind scorecards, and guest-link
3-party timezone slot picking & pod-private client feedback.

Name keywords for `pytest -k`: interviews_web.
"""

import re

import pytest

from conftest import login, make_link, make_shortlist, standard_candidates


def _interview_id_from_redirect(resp) -> str:
    assert resp.status_code == 303, (resp.status_code, resp.text[:300])
    m = re.match(r"^/interviews/([0-9a-f-]+)", resp.headers["location"])
    assert m, resp.headers["location"]
    return m.group(1)


# AC-11-01, AC-11-02, AC-11-03, AC-11-06: Carbon Bank panel flow over HTTP ---------------------------------------------


def test_carbon_bank_panel_scheduling_and_blind_scorecards_http(fresh_db, admin_conn, client):
    c1, c2 = standard_candidates(admin_conn, "carbon_bank", 2)
    login(client, "cb_recruiter")

    # Create interview 1 with two panelists
    r = client.post("/interviews", data={
        "candidate_id": c1, "title": "Branch Risk Panel", "panelist_keys": ["panelist_1", "panelist_2"],
    }, follow_redirects=False)
    iid1 = _interview_id_from_redirect(r)

    # Offer 2 slots
    assert client.post(f"/interviews/{iid1}/slots", data={
        "starts_at": "2026-12-24T09:00", "ends_at": "2026-12-24T10:00", "timezone": "Asia/Ho_Chi_Minh",
    }, follow_redirects=False).status_code == 303
    assert client.post(f"/interviews/{iid1}/slots", data={
        "starts_at": "2026-12-24T11:00", "ends_at": "2026-12-24T12:00", "timezone": "Asia/Ho_Chi_Minh",
    }, follow_redirects=False).status_code == 303

    slot1_id = str(admin_conn.execute(
        "select id from interview_slots where interview_id = %s order by starts_at limit 1", (iid1,)
    ).fetchone()[0])

    # Pick slot 1
    assert client.post(f"/interviews/{iid1}/slots/{slot1_id}/pick", follow_redirects=False).status_code == 303

    # Create interview 2 assigning panelist_1 on overlapping time -> 409 conflict
    r2 = client.post("/interviews", data={
        "candidate_id": c2, "title": "Overlapping Panel", "panelist_keys": ["panelist_1"],
    }, follow_redirects=False)
    iid2 = _interview_id_from_redirect(r2)
    assert client.post(f"/interviews/{iid2}/slots", data={
        "starts_at": "2026-12-24T09:30", "ends_at": "2026-12-24T10:30", "timezone": "Asia/Ho_Chi_Minh",
    }, follow_redirects=False).status_code == 303
    slot2_id = str(admin_conn.execute(
        "select id from interview_slots where interview_id = %s limit 1", (iid2,)
    ).fetchone()[0])
    conflict = client.post(f"/interviews/{iid2}/slots/{slot2_id}/pick", follow_redirects=False)
    assert conflict.status_code == 409
    assert "already booked" in conflict.text.lower()

    # Recruiter cannot submit a scorecard (403)
    assert client.post(f"/interviews/{iid1}/scorecards", data={
        "role_fit": "4", "problem_solving": "4", "communication": "4", "recommendation": "yes",
    }, follow_redirects=False).status_code == 403

    # Panelist 2 submits first
    login(client, "cb_panelist_2")
    assert client.post(f"/interviews/{iid1}/scorecards", data={
        "role_fit": "5", "problem_solving": "4", "communication": "5",
        "recommendation": "strong_yes", "comment": "P2_SECRET_RATIONALE",
    }, follow_redirects=False).status_code == 303

    # Panelist 1 views BEFORE submitting -> peer comment AND event-console recommendation are hidden!
    login(client, "cb_panelist_1")
    before = client.get(f"/interviews/{iid1}")
    assert before.status_code == 200
    assert "P2_SECRET_RATIONALE" not in before.text
    assert "Submit your scorecard to view" in before.text
    assert "Technical Panel" not in before.text  # free-text recruiter title never leaks to panelists
    console_before = client.get("/events/recent")
    assert console_before.status_code == 200
    assert "strong_yes" not in console_before.text
    assert '"recommendation"' not in console_before.text

    # Panelist 1 submits -> both scorecards now visible!
    assert client.post(f"/interviews/{iid1}/scorecards", data={
        "role_fit": "4", "problem_solving": "4", "communication": "4",
        "recommendation": "yes", "comment": "P1_OWN_RATIONALE",
    }, follow_redirects=False).status_code == 303
    after = client.get(f"/interviews/{iid1}")
    assert after.status_code == 200
    assert "P2_SECRET_RATIONALE" in after.text and "P1_OWN_RATIONALE" in after.text

    # Duplicate submission -> 409
    dup = client.post(f"/interviews/{iid1}/scorecards", data={
        "role_fit": "3", "problem_solving": "3", "communication": "3", "recommendation": "no",
    }, follow_redirects=False)
    assert dup.status_code == 409


# AC-11-04, AC-11-07, AC-11-08: Silico guest timezone picking + pod-private client feedback ----------------------------


def test_silico_guest_timezone_pick_reschedule_and_pod_private_feedback(fresh_db, admin_conn, client):
    cid = standard_candidates(admin_conn, "silico", 1)[0]
    sl = make_shortlist(admin_conn, "silico", "pod-a", [cid])
    link = make_link(admin_conn, sl)
    item_id = sl["item_ids"][0]

    login(client, "silico_pod_a")
    r = client.post("/interviews", data={
        "candidate_id": cid, "shortlist_item_id": item_id, "title": "US Client Technical Loop",
        "default_timezone": "America/New_York",
    }, follow_redirects=False)
    iid = _interview_id_from_redirect(r)

    # Offer 2026-12-15 20:00-21:00 ICT (= 08:00-09:00 EST)
    assert client.post(f"/interviews/{iid}/slots", data={
        "starts_at": "2026-12-15T20:00", "ends_at": "2026-12-15T21:00", "timezone": "Asia/Ho_Chi_Minh",
    }, follow_redirects=False).status_code == 303
    slot_id = str(admin_conn.execute("select id from interview_slots where interview_id = %s", (iid,)).fetchone()[0])

    # Open guest link in clean guest cookie session
    client.cookies.clear()
    open_r = client.get(f"/g/{link['token']}", follow_redirects=False)
    assert open_r.status_code == 303

    from app.web import guest_auth
    ref = guest_auth.ref(link["link_id"], item_id)

    page = client.get(f"/guest/items/{ref}?tz=America/New_York")
    assert page.status_code == 200
    assert "08:00" in page.text and "EST" in page.text
    assert "US Client Technical Loop" not in page.text  # free-text recruiter title never leaks to guests
    assert page.headers["cache-control"] == "no-store"

    # Guest picks the slot
    pick_r = client.post(f"/guest/items/{ref}/slots/{guest_auth.ref(link['link_id'], slot_id)}/pick", data={"tz": "America/New_York"}, follow_redirects=False)
    assert pick_r.status_code == 303
    assert admin_conn.execute("select status from interviews where id = %s", (iid,)).fetchone()[0] == "scheduled"

    # Guest requests reschedule
    resched_r = client.post(f"/guest/items/{ref}/reschedule", data={"tz": "America/New_York"}, follow_redirects=False)
    assert resched_r.status_code == 303
    assert admin_conn.execute("select status from interviews where id = %s", (iid,)).fetchone()[0] == "reschedule_requested"

    # Guest submits structured client feedback
    fb_r = client.post(f"/guest/items/{ref}/feedback", data={
        "role_fit": "5", "problem_solving": "5", "communication": "4",
        "recommendation": "strong_yes", "comment": "POD_A_PRIVATE_CLIENT_NOTE", "tz": "America/New_York",
    }, follow_redirects=False)
    assert fb_r.status_code == 303

    # Guest never reads their own comment back (RAW_NAME / comment not selectable)
    after_fb = client.get(f"/guest/items/{ref}?tz=America/New_York")
    assert after_fb.status_code == 200
    assert "POD_A_PRIVATE_CLIENT_NOTE" not in after_fb.text
    assert "strong_yes" in after_fb.text or "Strong yes" in after_fb.text

    # Pod A sees the full feedback comment
    client.cookies.clear()
    login(client, "silico_pod_a")
    pod_a_page = client.get(f"/interviews/{iid}")
    assert pod_a_page.status_code == 200
    assert "POD_A_PRIVATE_CLIENT_NOTE" in pod_a_page.text

    # Pod B gets 404 (pod-private!)
    login(client, "silico_pod_b")
    assert client.get(f"/interviews/{iid}").status_code == 404

    # Delivery lead gets 403 on write routes
    login(client, "silico_delivery_lead")
    assert client.post("/interviews", data={"candidate_id": cid, "title": "Nope"}).status_code == 403

    # Approver gets 403 on /interviews
    login(client, "cb_branch_manager")
    assert client.get("/interviews").status_code == 403
