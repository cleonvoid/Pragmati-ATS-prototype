"""C-03-002 (visibility) and C-03-006 (behaviour): Carbon Bank's hire flow is exactly as PROOF-02 proved it (SPEC-03
items 1 and 2). `placement_locks_candidate` is False for Carbon Bank, and pod-private hires hide nothing from its two
personas, who share the pod `cb-ta`.

AC-03-13. The whole row-02 suite and `scripts/proof_02.sh` are the rest of the evidence (run after every card).

Name keywords for `pytest -k`: cb_unchanged.
"""

from conftest import (candidate_row, confirm, free_cb_candidates, hire, hire_fields, l9_record, login, new_cccd, offer,
                      run_worker, seeded_hire_id, set_lock, set_persona)


def visible_hire_ids(app_conn, role: str) -> set[str]:
    with app_conn.transaction():
        set_persona(app_conn, "carbon_bank", "cb-ta", role)
        return {r[0] for r in app_conn.execute("select id::text from hires")}


def test_cb_unchanged_hires_carry_their_pod(seeded_db, admin_conn):
    pods = {r[0] for r in admin_conn.execute("select pod_id from hires where tenant_id = 'carbon_bank'")}
    assert pods == {"cb-ta"}


def test_cb_unchanged_recruiter_and_hr_exec_see_the_same_hires_as_before(unlocked, client, admin_conn, app_conn):
    """After migration 008 the recruiter sees every Carbon Bank hire except the exec_band_L9 one, and the HR exec sees
    every Carbon Bank hire including it: by SQL and on /hires."""
    l9_id = str(l9_record(admin_conn)[0])
    login(client, "cb_hr_exec")
    assert offer(client, l9_id, new_cccd()).status_code == 303
    l9_hire = str(admin_conn.execute("select id from hires where candidate_id = %s", (l9_id,)).fetchone()[0])

    every = {r[0] for r in admin_conn.execute("select id::text from hires where tenant_id = 'carbon_bank'")}
    assert l9_hire in every and len(every) == 4
    assert visible_hire_ids(app_conn, "hr_exec") == every
    assert visible_hire_ids(app_conn, "recruiter") == every - {l9_hire}

    hr_page = client.get("/hires").text
    assert all(h in hr_page for h in every)
    login(client, "cb_recruiter")
    page = client.get("/hires").text
    assert all(h in page for h in every - {l9_hire}) and l9_hire not in page


def test_cb_unchanged_confirm_makes_no_submittal_and_no_availability(unlocked, client, admin_conn):
    login(client, "cb_recruiter")
    hid = seeded_hire_id(admin_conn, "valid")
    cid = str(hire(admin_conn, hid)["candidate_id"])
    before = admin_conn.execute("select count(*) from submittals where candidate_id = %s", (cid,)).fetchone()[0]
    assert confirm(client, hid, **hire_fields(admin_conn, hid)).status_code == 200
    run_worker()
    assert hire(admin_conn, hid)["status"] == "sent"
    assert admin_conn.execute("select count(*) from submittals where candidate_id = %s", (cid,)).fetchone()[0] == before
    assert candidate_row(admin_conn, cid)["availability"] is None
    assert admin_conn.execute("select count(*) from events where event_name like 'submittal_%%'").fetchone()[0] == 0
    names = [r[0] for r in admin_conn.execute("select event_name from events where properties->>'hire_id' = %s order by id", (hid,))]
    assert names == ["hire_validated", "handoff_sent"]


def test_cb_unchanged_held_and_rejected_and_cancel_touch_no_submittal(unlocked, client, admin_conn):
    login(client, "cb_recruiter")
    bad = seeded_hire_id(admin_conn, "bad_cccd_11_digits")
    assert hire(admin_conn, bad)["status"] == "accepted"
    confirm(client, bad, **hire_fields(admin_conn, bad))
    assert hire(admin_conn, bad)["status"] == "rejected"
    assert client.post(f"/hires/{bad}/cancel", follow_redirects=False).status_code == 200

    set_lock("on")
    locked = seeded_hire_id(admin_conn, "payroll_lock_demo")
    confirm(client, locked, **hire_fields(admin_conn, locked))
    run_worker()
    assert hire(admin_conn, locked)["status"] == "held"

    assert admin_conn.execute("select count(*) from submittals where tenant_id = 'carbon_bank'").fetchone()[0] == 0
    assert admin_conn.execute(
        "select count(*) from candidates where tenant_id = 'carbon_bank' and availability is not null").fetchone()[0] == 0


def test_cb_unchanged_re_placement_still_gets_a_new_hire(unlocked, client, admin_conn):
    """AC-02-22 through the same pod: a sent hire, then a new offer → a second hire, sent in turn."""
    (cid,) = free_cb_candidates(admin_conn, 1)
    login(client, "cb_recruiter")
    assert offer(client, cid, new_cccd()).status_code == 303
    run_worker()
    assert offer(client, cid, new_cccd()).status_code == 303
    run_worker()
    assert [r[0] for r in admin_conn.execute("select status from hires where candidate_id = %s order by created_at", (cid,))] == ["sent", "sent"]


def test_cb_unchanged_offer_form_and_nav_are_as_before(client, admin_conn):
    (cid,) = free_cb_candidates(admin_conn, 1)
    login(client, "cb_recruiter")
    page = client.get(f"/candidates/{cid}").text
    assert 'data-nav="hires"' in page and ">Accepted offers<" in page
    # FIX-10 (Hoang, Dec 12): on full-app the hire starts from an approved offer; the direct form is gone from the page.
    assert "data-hire-via-offer" in page and 'name="national_id"' not in page
