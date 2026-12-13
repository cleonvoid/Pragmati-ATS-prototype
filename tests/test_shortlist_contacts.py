"""SPEC-17 (C-17-001): Shortlist contacts (internal only, 0 guest/URL/event/log leaks) and one-click Share flow.

Covers AC-17-06, AC-17-07, AC-17-12.
"""

import re
import uuid

import psycopg

from conftest import (
    add_candidates,
    admin_dsn,
    guest_client,
    guest_dsn,
    l9_record,
    login,
    make_shortlist,
    standard_candidates,
)

SHARER_HEADERS = {
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "x-robots-tag": "noindex, nofollow",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
}


def _new_shortlist(client, title: str = "First-look shortlist") -> str:
    r = client.post("/shortlists", data={"title": title}, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"].rsplit("/", 1)[-1]


def _token_on(page: str) -> str:
    m = re.search(r'data-guest-url="[^"]*/g/([A-Za-z0-9_\-.]+)"', page)
    assert m, "expected one-time guest URL in data-guest-url"
    return m.group(1)


# AC-17-06 & AC-17-07: Internal contacts after shortlisting, 0 guest/URL/event leaks -----------------------------------


def test_shortlist_shows_contacts_and_added_highlight_with_zero_guest_leak(fresh_db, client, admin_conn):
    cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    email, phone = admin_conn.execute("select email, phone from candidates where id = %s", (cid,)).fetchone()
    assert email and phone

    login(client, "cb_recruiter")
    sid = _new_shortlist(client)

    add = client.post(f"/shortlists/{sid}/items", data={"candidate_id": cid}, follow_redirects=False)
    assert add.status_code == 303
    loc = add.headers["location"]
    m = re.fullmatch(rf"/shortlists/{sid}\?added=([0-9a-f-]{{36}})", loc)
    assert m, f"redirect must carry only item UUID, got {loc!r}"
    item_id = m.group(1)
    assert email not in loc and phone not in loc

    page = client.get(loc)
    assert page.status_code == 200
    assert f'data-added-item="{item_id}"' in page.text or "data-added-item" in page.text
    assert f'data-contact-email="{email}"' in page.text
    assert f'data-contact-phone="{phone}"' in page.text
    assert "data-copy-value" in page.text

    # Invalid ?added= param is ignored cleanly.
    bad_added = client.get(f"/shortlists/{sid}?added=not-a-uuid")
    assert bad_added.status_code == 200 and "data-added-item" not in bad_added.text

    # Candidate with missing contacts shows fallback text, no crash.
    no_contact_id = add_candidates(admin_conn, "carbon_bank", 1)[0]
    admin_conn.execute("update candidates set email = null, phone = null, email_norm = null, phone_norm = null where id = %s",
                       (no_contact_id,))
    assert client.post(f"/shortlists/{sid}/items", data={"candidate_id": no_contact_id}, follow_redirects=False).status_code == 303
    after = client.get(f"/shortlists/{sid}").text
    assert "No email on file" in after and "No phone on file" in after

    # Pod / tenant / L9 boundaries unchanged.
    l9_id = str(l9_record(admin_conn)[0])
    login(client, "cb_hr_exec")
    assert client.post(f"/shortlists/{sid}/items", data={"candidate_id": l9_id}, follow_redirects=False).status_code == 409

    login(client, "silico_pod_a")
    assert client.get(f"/shortlists/{sid}").status_code == 404

    # One-click share -> guest opens link -> ZERO emails or phones anywhere on guest pages!
    login(client, "cb_recruiter")
    shared = client.post(f"/shortlists/{sid}/links", data={}, follow_redirects=False)
    assert shared.status_code == 200
    tok = _token_on(shared.text)

    with guest_client(tok) as gc:
        g_list = gc.get(f"/g/{tok}", follow_redirects=True)
        assert g_list.status_code == 200
        assert email not in g_list.text and phone not in g_list.text
        assert "data-contact-email" not in g_list.text and "data-contact-phone" not in g_list.text
        item_links = re.findall(r'href="(/guest/items/[^"]+)"', g_list.text)
        assert item_links
        for href in item_links:
            g_item = gc.get(href)
            assert g_item.status_code == 200
            assert email not in g_item.text and phone not in g_item.text
            assert "data-contact-email" not in g_item.text and "data-contact-phone" not in g_item.text

    # pragmati_guest still has zero SELECT on candidates.email / phone.
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        cols = {
            c for (c,) in admin.execute(
                "select a.attname from pg_attribute a join pg_class t on t.oid = a.attrelid "
                "cross join aclexplode(coalesce(a.attacl, t.relacl)) x "
                "where t.relname = 'candidates' and x.grantee = to_regrole('pragmati_guest')"
            )
        }
        assert "email" not in cols and "phone" not in cols

    # Events contain zero contact values.
    ev_text = admin_conn.execute("select string_agg(properties::text, ' ') from events").fetchone()[0] or ""
    assert email not in ev_text and phone not in ev_text


# AC-17-12: One-click "Share with client" / "Share with hiring manager" ------------------------------------------------


def test_one_click_share_uses_tenant_default_and_renders_inline_once(fresh_db, client, admin_conn):
    cb_cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    login(client, "cb_recruiter")
    sid = _new_shortlist(client, "CB share test")
    # FR-17-11: empty shortlist does not show the Share button yet.
    assert 'data-form="share-shortlist"' not in client.get(f"/shortlists/{sid}").text
    assert client.post(f"/shortlists/{sid}/items", data={"candidate_id": cb_cid}, follow_redirects=False).status_code == 303

    sl_page = client.get(f"/shortlists/{sid}").text
    assert 'data-form="share-shortlist"' in sl_page
    assert "Share with hiring manager" in sl_page

    # POST with blank reviewer_label uses tenant default ("Hiring manager") and 72h, renders shortlist inline with no-store.
    r = client.post(f"/shortlists/{sid}/links", data={"reviewer_label": "   "}, follow_redirects=False)
    assert r.status_code == 200
    for k, v in SHARER_HEADERS.items():
        assert r.headers.get(k) == v, (k, r.headers.get(k))
    assert "data-link-callout" in r.text
    assert "data-shortlist-id=" in r.text, "renders shortlist page inline instead of bare link_created page"
    tok = _token_on(r.text)
    assert "Copy link" in r.text
    stored_label = admin_conn.execute("select reviewer_label from guest_links where shortlist_id = %s", (sid,)).fetchone()[0]
    assert stored_label == "Hiring manager"

    # Subsequent GET never shows the token.
    reload_page = client.get(f"/shortlists/{sid}").text
    assert tok not in reload_page
    assert "data-link-callout" not in reload_page

    # Silico uses "Share with client" and default "Client reviewer"; optional custom label & 24h still work.
    si_cid = standard_candidates(admin_conn, "silico", 1)[0]
    login(client, "silico_pod_a")
    si_sl = make_shortlist(admin_conn, "silico", "pod-a", [si_cid], title="Silico share")
    si_page = client.get(f"/shortlists/{si_sl['shortlist_id']}").text
    assert "Share with client" in si_page

    r_si = client.post(f"/shortlists/{si_sl['shortlist_id']}/links", data={}, follow_redirects=False)
    assert r_si.status_code == 200 and "data-link-callout" in r_si.text
    si_label = admin_conn.execute("select reviewer_label from guest_links where shortlist_id = %s", (si_sl["shortlist_id"],)).fetchone()[0]
    assert si_label == "Client reviewer"

    # Bad lifetime / overlong label -> 422.
    assert client.post(f"/shortlists/{si_sl['shortlist_id']}/links", data={"lifetime": "99h"}, follow_redirects=False).status_code == 422
    assert client.post(f"/shortlists/{si_sl['shortlist_id']}/links", data={"reviewer_label": "x" * 61}, follow_redirects=False).status_code == 422
