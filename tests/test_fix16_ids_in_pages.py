"""FIX-16: no whole national ID in a page, and no internal interview or slot id on a guest page (review H-6).

1. The Confirm form on /hires and the Record accepted offer form put the stored national ID in the input's value: the
   whole number sat in the page source, the browser's cache and history. Now the input starts empty, the page says which
   ID is on file (masked), and an empty field keeps it.
2. The guest item page showed interview and slot ids, so two links to the same candidate shared an identifier.

Name keyword for `pytest -k`: fix16.
"""

import re

from conftest import (confirm, free_cb_candidates, hire, login, make_link, make_shortlist, new_cccd, offer,
                      seeded_hire_id, standard_candidates)

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def test_fix16_hires_page_has_no_whole_national_id(unlocked, client, admin_conn):
    hid = seeded_hire_id(admin_conn, "valid")
    nid = hire(admin_conn, hid)["national_id"]
    login(client, "cb_recruiter")
    page = client.get("/hires")
    assert page.status_code == 200 and f'data-hire-id="{hid}"' in page.text
    assert nid not in page.text, "the whole national ID is in the /hires page"


def test_fix16_an_empty_id_on_confirm_keeps_the_one_on_file(unlocked, client, admin_conn):
    hid = seeded_hire_id(admin_conn, "valid")
    nid = hire(admin_conn, hid)["national_id"]
    h = hire(admin_conn, hid)
    login(client, "cb_recruiter")
    r = confirm(client, hid, national_id="", branch_code=h["branch_code"], start_date=h["start_date"].isoformat())
    assert r.status_code == 200, r.text[:300]
    after = hire(admin_conn, hid)
    assert (after["status"], after["national_id"]) == ("queued", nid)


def test_fix16_an_empty_id_with_none_on_file_is_still_required(unlocked, client, admin_conn):
    hid = seeded_hire_id(admin_conn, "valid")
    admin_conn.execute("update hires set national_id = null where id = %s", (hid,))
    h = hire(admin_conn, hid)
    login(client, "cb_recruiter")
    confirm(client, hid, national_id="", branch_code=h["branch_code"], start_date=h["start_date"].isoformat())
    assert hire(admin_conn, hid)["status"] == "rejected"


def test_fix16_offer_form_after_a_rejection_has_no_whole_id_and_keeps_it(unlocked, client, admin_conn):
    cand = str(free_cb_candidates(admin_conn, 1)[0])
    login(client, "cb_recruiter")
    nid = new_cccd()
    assert offer(client, cand, nid, branch_code="CB-XX-99").status_code == 200  # rejected: unknown branch, ID kept
    from app.db.session import tenant_tx
    from app.web.auth import Persona
    from app.web.hires import offer_context

    persona = Persona(key="cb_recruiter", tenant_id="carbon_bank", pod_id="cb-ta", role="recruiter")
    with tenant_tx(persona) as conn:  # Carbon Bank shows no direct form (FIX-10): the context itself
        typed = offer_context(conn, persona, cand)["typed"]
    assert nid not in str(typed) and typed["on_file"].endswith(nid[-3:])
    assert offer(client, cand, "", branch_code="CB-HN-01").status_code == 303  # empty: the one on file
    assert admin_conn.execute("select national_id, status from hires where candidate_id = %s", (cand,)).fetchone() \
        == (nid, "queued")


def _guest_page_with_a_slot(admin_conn, client):
    from app.web import guest_auth

    cid = standard_candidates(admin_conn, "silico", 1)[0]
    sl = make_shortlist(admin_conn, "silico", "pod-a", [cid])
    link = make_link(admin_conn, sl)
    item_id = sl["item_ids"][0]
    login(client, "silico_pod_a")
    r = client.post("/interviews", data={"candidate_id": cid, "shortlist_item_id": item_id, "title": "Loop",
                                          "default_timezone": "America/New_York"}, follow_redirects=False)
    iid = r.headers["location"].split("/")[2]
    client.post(f"/interviews/{iid}/slots", data={"starts_at": "2026-12-15T20:00", "ends_at": "2026-12-15T21:00",
                                                   "timezone": "Asia/Ho_Chi_Minh"}, follow_redirects=False)
    slot_id = str(admin_conn.execute("select id from interview_slots where interview_id = %s", (iid,)).fetchone()[0])
    client.cookies.clear()
    client.get(f"/g/{link['token']}", follow_redirects=False)
    ref = guest_auth.ref(link["link_id"], item_id)
    return iid, slot_id, ref, client.get(f"/guest/items/{ref}")


def test_fix16_guest_item_page_shows_no_interview_or_slot_id(fresh_db, admin_conn, client):
    iid, slot_id, _, page = _guest_page_with_a_slot(admin_conn, client)
    assert page.status_code == 200 and "data-slot-id" in page.text
    assert iid not in page.text and slot_id not in page.text
    assert UUID.findall(page.text) == []


def test_fix16_guest_picks_a_slot_by_its_ref_and_not_by_its_id(fresh_db, admin_conn, client):
    iid, slot_id, ref, page = _guest_page_with_a_slot(admin_conn, client)
    assert client.post(f"/guest/items/{ref}/slots/{slot_id}/pick", follow_redirects=False).status_code == 404
    slot_ref = re.search(r'data-slot-id="([^"]+)"', page.text).group(1)
    assert client.post(f"/guest/items/{ref}/slots/{slot_ref}/pick", follow_redirects=False).status_code == 303
    assert admin_conn.execute("select status from interviews where id = %s", (iid,)).fetchone()[0] == "scheduled"
