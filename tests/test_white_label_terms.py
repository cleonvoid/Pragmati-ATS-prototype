"""FIX-11: no hardcoded brand or Carbon Bank term on a page a Silico persona reads (titles, headings, nav, guest pages).

Visible text is what a person reads: every text node except <script> and <style>, plus <title>. Silico's words come from
app/config/tenants.py (ui_theme.brand_name and ui_theme.terms); the templates hold none of them.
"""

import re
from html.parser import HTMLParser

import pytest
from conftest import guest_client, login, make_link, make_shortlist, new_requisition, standard_candidates

# Carbon Bank's words for things Silico names differently (terms.requisition(s), terms.bench, terms.hiring_manager,
# terms.downstream_sync) and the vendor brand. Silico's own terms ("Pod Demand", "Internal Bench (Rolling Off)",
# "Client reviewer", "Bench ERP") contain none of them.
SILICO_FORBIDDEN = re.compile(r"pragmati|requisition|\bpool\b|peoplecore|hiring manager", re.IGNORECASE)
# And the other way round: Silico's words must not show on a Carbon Bank page (the header's persona picker lists both
# tenants' personas on every page, so the names "Silico" and "Client Pod" can't be checked here).
CARBON_FORBIDDEN = re.compile(r"pod demand|internal bench|client reviewer", re.IGNORECASE)

PAGES = ["/", "/pool", "/imports", "/requisitions", "/shortlists", "/hires", "/interviews", "/offers", "/impact"]


class _Visible(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        self._skip += tag in ("script", "style")

    def handle_endtag(self, tag):
        self._skip -= tag in ("script", "style") and self._skip > 0

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data.strip())


def visible_text(html: str) -> str:
    p = _Visible()
    p.feed(html)
    return "\n".join(p.parts)


def hits(pattern, html: str) -> set[str]:
    """The visible lines holding a forbidden word (the whole line, so a failure says where to look)."""
    return {line for line in visible_text(html).split("\n") if pattern.search(line)}


@pytest.mark.parametrize("persona", ["silico_pod_a", "silico_delivery_lead"])
def test_silico_pages_have_no_pragmati_or_carbon_bank_terms(fresh_db, client, admin_conn, persona):
    login(client, persona)
    cid = admin_conn.execute(
        "select id from candidates where tenant_id = 'silico' and confidentiality_tier = 'standard' limit 1").fetchone()[0]
    paths = PAGES + [f"/candidates/{cid}", f"/candidates/{cid}/blind"]
    if persona == "silico_pod_a":
        paths.append(f"/requisitions/{new_requisition(client, persona)}")
        sl = make_shortlist(admin_conn, "silico", "pod-a", [str(cid)])  # an item, then an empty one
        empty = make_shortlist(admin_conn, "silico", "pod-a", [])
        paths += [f"/shortlists/{sl['shortlist_id']}", f"/shortlists/{empty['shortlist_id']}"]
    found = {}
    for path in paths:
        r = client.get(path)
        assert r.status_code == 200, (path, r.status_code)
        if bad := hits(SILICO_FORBIDDEN, r.text):
            found[path] = bad
    assert not found, "\n" + "\n".join(f"{p}: {sorted(v)}" for p, v in found.items())


def test_silico_guest_pages_have_no_pragmati_or_carbon_bank_terms(fresh_db, admin_conn):
    sl = make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 2))
    link = make_link(admin_conn, sl, hours=72)
    found = {}
    with guest_client(link["token"]) as gc:
        listing = gc.get("/guest")
        ref = re.search(r'data-item-ref="([^"]+)"', listing.text).group(1)
        for path, r in {"/guest": listing, f"/guest/items/{ref}": gc.get(f"/guest/items/{ref}")}.items():
            assert r.status_code == 200, path
            if bad := hits(SILICO_FORBIDDEN, r.text):
                found[path] = bad
    assert not found, "\n" + "\n".join(f"{p}: {sorted(v)}" for p, v in found.items())


def test_silico_titles_use_the_configured_brand(client):
    login(client, "silico_pod_a")
    for path in PAGES:
        title = re.search(r"<title>(.*?)</title>", client.get(path).text, re.S).group(1)
        assert "Silico Talent Platform" in title, (path, title)


def test_carbon_bank_keeps_its_terms_and_brand(fresh_db, client):
    login(client, "cb_hr_exec")
    for path in PAGES:
        r = client.get(path)
        assert r.status_code == 200, (path, r.status_code)
        assert not hits(CARBON_FORBIDDEN, r.text), (path, hits(CARBON_FORBIDDEN, r.text))
        title = re.search(r"<title>(.*?)</title>", r.text, re.S).group(1)
        assert "Pragmati ATS" in title, (path, title)
    nav = visible_text(client.get("/requisitions").text)
    assert "Requisitions" in nav and "Pool" in nav
