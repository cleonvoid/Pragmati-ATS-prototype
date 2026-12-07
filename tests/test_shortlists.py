"""Row 09 (SPEC-09 FR-09-01, 02, 08): shortlists and guest links, the sharer's side.

Core tests (app/core/shortlists.py, C-09-003) run in tenant_tx as a persona; route tests (C-09-006) go through the API
contract. Page markers: data-refused="<code>" on a 409, data-guest-url on the link-created page, data-link-id and
data-link-state on the shortlist page, data-decision-id per decision shown.
"""

import base64
import hashlib
import json
import re
import threading
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import psycopg
import pytest

from conftest import PERSONAS, events_named, l9_record, login, make_link, make_shortlist, standard_candidates
from test_placement_lock import LOCK_TIMEOUT, assert_waits_on

PAYLOAD = '<script>alert("x")</script><b>bold</b>'
CLAIMS = {"typ", "tid", "lid", "n", "iat", "exp"}
SHARER_HEADERS = {"cache-control": "no-store", "referrer-policy": "no-referrer", "x-robots-tag": "noindex, nofollow",
                  "x-content-type-options": "nosniff", "x-frame-options": "DENY"}


@contextmanager
def as_persona(key: str):
    from app.db.session import tenant_tx
    from app.web.auth import Persona

    tenant_id, pod_id, role = PERSONAS[key]
    with tenant_tx(Persona(key, tenant_id, pod_id, role)) as conn:
        yield conn


def profile(tenant: str) -> dict:
    from app.config.tenants import masking_profile

    return masking_profile(tenant)


def refused_code(fn) -> str:
    from app.core import shortlists

    with pytest.raises(shortlists.Refused) as exc:
        fn()
    return exc.value.code


# 1. Core (C-09-003) ---------------------------------------------------------------------------------------------------


def test_core_every_change_moves_updated_at(fresh_db, admin_conn):
    """Hoang, C-09-002 STOP: adding or removing an item and adding or revoking a link each set shortlists.updated_at."""
    from app.core import shortlists

    a, b = standard_candidates(admin_conn, "carbon_bank", 2)
    sl = make_shortlist(admin_conn, "carbon_bank", "cb-ta", [a])
    sid = sl["shortlist_id"]
    stamp = lambda: admin_conn.execute("select updated_at from shortlists where id = %s", (sid,)).fetchone()[0]  # noqa: E731
    lid = str(uuid.uuid4())
    steps = {
        "add_item": lambda conn: shortlists.add_item(conn, sid, b, profile=profile("carbon_bank")),
        "remove_item": lambda conn: shortlists.remove_item(conn, sid, sl["item_ids"][0]),
        "create_link": lambda conn: shortlists.create_link(conn, sid, link_id=lid, token_sha256=b"u" * 32,
                                                           reviewer_label="Reviewer", hours=72),
        "revoke_link": lambda conn: shortlists.revoke_link(conn, sid, lid),
    }
    for name, step in steps.items():
        before = stamp()
        with as_persona("cb_hr_exec") as conn:  # each step in its own transaction, so now() moves on
            step(conn)
        assert stamp() > before, f"{name} left shortlists.updated_at unchanged"



def test_core_add_item_checks_codes_and_events(fresh_db, admin_conn):
    from app.core import shortlists

    a, b = standard_candidates(admin_conn, "carbon_bank", 2)
    l9 = str(l9_record(admin_conn)[0])
    with as_persona("cb_hr_exec") as conn:
        sid = shortlists.create_shortlist(conn, "Branch managers, Hanoi")
        item = shortlists.add_item(conn, sid, a, profile=profile("carbon_bank"))
        assert uuid.UUID(item)
        codes = [refused_code(lambda: shortlists.add_item(conn, sid, l9, profile=profile("carbon_bank"))),
                 refused_code(lambda: shortlists.add_item(conn, sid, a, profile=profile("carbon_bank")))]
        with pytest.raises(shortlists.NotFound):
            shortlists.add_item(conn, sid, str(uuid.uuid4()), profile=profile("carbon_bank"))
    assert codes == ["restricted", "duplicate"]
    with as_persona("cb_recruiter") as conn:  # the recruiter can't see the L9 candidate at all: not found, not a code
        with pytest.raises(shortlists.NotFound):
            shortlists.add_item(conn, sid, l9, profile=profile("carbon_bank"))
        assert shortlists.add_item(conn, sid, b, profile=profile("carbon_bank"))
    assert len(events_named(admin_conn, "shortlist_created", shortlist_id=sid)) == 1
    assert len(events_named(admin_conn, "shortlist_item_added", shortlist_id=sid)) == 2
    assert [e["reason"] for e in events_named(admin_conn, "shortlist_item_refused", shortlist_id=sid)] == ["restricted", "duplicate"]


def test_core_placed_and_withheld_are_refused(fresh_db, admin_conn, client):
    from app.core import shortlists
    from test_masking import ensure_cv_pii

    withheld = ensure_cv_pii(client)["CV-PII-16"]  # a Silico CV the masker withholds (row 08)
    placed = standard_candidates(admin_conn, "silico", 1)[0]
    admin_conn.execute("update candidates set availability = 'placed' where id = %s", (placed,))
    with as_persona("silico_pod_a") as conn:
        sid = shortlists.create_shortlist(conn, "Go engineers")
        codes = [refused_code(lambda: shortlists.add_item(conn, sid, placed, profile=profile("silico"))),
                 refused_code(lambda: shortlists.add_item(conn, sid, withheld, profile=profile("silico")))]
    assert codes == ["placed", "withheld"]
    assert [e["reason"] for e in events_named(admin_conn, "shortlist_item_refused", shortlist_id=sid)] == ["placed", "withheld"]


def test_core_twenty_items_at_most_and_remove_frees_a_slot(fresh_db, admin_conn):
    from app.core import shortlists

    people = standard_candidates(admin_conn, "silico", 21)  # Silico: the seed has only 15 standard Carbon Bank candidates
    sl = make_shortlist(admin_conn, "silico", "pod-a", people[:20])
    with as_persona("silico_pod_a") as conn:
        assert refused_code(lambda: shortlists.add_item(conn, sl["shortlist_id"], people[20], profile=profile("silico"))) == "full"
        assert shortlists.remove_item(conn, sl["shortlist_id"], sl["item_ids"][0]) is True
        assert shortlists.add_item(conn, sl["shortlist_id"], people[20], profile=profile("silico"))
    assert len(events_named(admin_conn, "shortlist_item_removed", shortlist_id=sl["shortlist_id"])) == 1


def test_core_links_lifetimes_cap_and_revoke(fresh_db, admin_conn):
    from app.core import shortlists

    sl = make_shortlist(admin_conn, "carbon_bank", "cb-ta", standard_candidates(admin_conn, "carbon_bank", 1))
    sid = sl["shortlist_id"]
    links = []
    with as_persona("cb_hr_exec") as conn:
        for n in range(10):
            lid = str(uuid.uuid4())
            shortlists.create_link(conn, sid, link_id=lid, token_sha256=hashlib.sha256(lid.encode()).digest(),
                                   reviewer_label=f"Reviewer {n}", hours=24 if n % 2 else 72)
            links.append(lid)
        for hours in (0, 48, 168):
            with pytest.raises(ValueError), conn.transaction():
                shortlists.create_link(conn, sid, link_id=str(uuid.uuid4()), token_sha256=b"x" * 32,
                                       reviewer_label="Bad lifetime", hours=hours)
        assert refused_code(lambda: shortlists.create_link(conn, sid, link_id=str(uuid.uuid4()), token_sha256=b"y" * 32,
                                                           reviewer_label="Eleventh", hours=72)) == "links_full"
        assert shortlists.revoke_link(conn, sid, links[0]) is True
        assert shortlists.revoke_link(conn, sid, links[0]) is False, "revoking twice is a no-op"
        shortlists.create_link(conn, sid, link_id=str(uuid.uuid4()), token_sha256=b"z" * 32, reviewer_label="After a revoke", hours=72)
    hours = sorted(e["expires_in_hours"] for e in events_named(admin_conn, "guest_link_created", shortlist_id=sid))
    assert hours == [24] * 5 + [72] * 6
    assert len(events_named(admin_conn, "guest_link_revoked", shortlist_id=sid)) == 1
    lifetimes = {r[0] for r in admin_conn.execute(
        "select extract(epoch from expires_at - created_at)::int / 3600 from guest_links where shortlist_id = %s", (sid,))}
    assert lifetimes == {24, 72}


def test_the_database_refuses_any_other_lifetime(fresh_db, admin_conn):
    sl = make_shortlist(admin_conn, "carbon_bank", "cb-ta", standard_candidates(admin_conn, "carbon_bank", 1))
    for hours in (1, 48, 73, 168):
        with pytest.raises(psycopg.errors.CheckViolation):
            with admin_conn.transaction():
                admin_conn.execute(
                    "insert into guest_links (tenant_id, pod_id, shortlist_id, token_sha256, reviewer_label, created_at, expires_at) "
                    "values ('carbon_bank', 'cb-ta', %s, %s, 'x', now(), now() + make_interval(hours => %s))",
                    (sl["shortlist_id"], uuid.uuid4().bytes * 2, hours))


def test_core_other_pod_and_tenant_get_not_found(fresh_db, admin_conn):
    from app.core import shortlists

    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1)), mint=False)
    other = standard_candidates(admin_conn, "silico", 2)[1]
    for persona in ("silico_pod_b", "cb_hr_exec"):
        with as_persona(persona) as conn:
            with pytest.raises(shortlists.NotFound):
                shortlists.add_item(conn, link["shortlist_id"], other, profile=profile("silico"))
            with pytest.raises(shortlists.NotFound):
                shortlists.revoke_link(conn, link["shortlist_id"], link["link_id"])
    assert admin_conn.execute("select revoked_at from guest_links where id = %s", (link["link_id"],)).fetchone()[0] is None


def test_core_carbon_bank_add_item_and_create_link(fresh_db, admin_conn):
    """Hoang, C-09-003 approval: the seed keeps its 15 standard Carbon Bank candidates, so the Carbon Bank path gets its own
    small test (3 candidates). Rows carry the sharer's pod, never an empty one; an empty pod setting fails closed."""
    from app.core import shortlists
    from app.db.session import tenant_tx
    from app.web.auth import Persona

    a, b, c = standard_candidates(admin_conn, "carbon_bank", 3)
    lid = str(uuid.uuid4())
    with as_persona("cb_recruiter") as conn:
        sid = shortlists.create_shortlist(conn, "Branch tellers")
        items = [shortlists.add_item(conn, sid, cid, profile=profile("carbon_bank")) for cid in (a, b)]
        shortlists.create_link(conn, sid, link_id=lid, token_sha256=hashlib.sha256(lid.encode()).digest(),
                               reviewer_label="Branch manager", hours=24)
    pods = admin_conn.execute(
        "select (select pod_id from shortlists where id = %(s)s), array(select distinct pod_id from shortlist_items "
        "where shortlist_id = %(s)s), (select pod_id from guest_links where id = %(l)s)", {"s": sid, "l": lid}).fetchone()
    assert pods == ("cb-ta", ["cb-ta"], "cb-ta")
    assert len(items) == 2 and [e["expires_in_hours"] for e in events_named(admin_conn, "guest_link_created", link_id=lid)] == [24]
    no_pod = Persona("cb_recruiter", "carbon_bank", "", "recruiter")
    with pytest.raises(psycopg.Error), tenant_tx(no_pod) as conn:
        shortlists.create_shortlist(conn, "No pod")
    with tenant_tx(no_pod) as conn:
        with pytest.raises(shortlists.NotFound):
            shortlists.add_item(conn, sid, c, profile=profile("carbon_bank"))
        with pytest.raises(shortlists.NotFound):
            shortlists.create_link(conn, sid, link_id=str(uuid.uuid4()), token_sha256=b"n" * 32,
                                   reviewer_label="No pod", hours=72)
    assert admin_conn.execute("select count(*) from shortlists where pod_id is null or pod_id = ''").fetchone()[0] == 0


LINK_FIELDS = {"link_id", "reviewer_label", "state", "created_at", "expires_at", "revoked_at", "last_opened", "decisions"}


def test_core_view_shows_last_opened_and_nothing_else_about_the_reviewer(fresh_db, admin_conn):
    """Hoang, C-09-003: the sharer sees when a link was last used (guest_links.last_used_at) as a timestamp, nothing more."""
    from app.core import shortlists

    sl = make_shortlist(admin_conn, "carbon_bank", "cb-ta", standard_candidates(admin_conn, "carbon_bank", 1))
    opened, never = make_link(admin_conn, sl, mint=False), make_link(admin_conn, sl, mint=False)
    at = admin_conn.execute("update guest_links set last_used_at = now() - interval '5 minutes' where id = %s "
                            "returning last_used_at", (opened["link_id"],)).fetchone()[0]
    with as_persona("cb_recruiter") as conn:
        view = shortlists.shortlist_view(conn, sl["shortlist_id"])
    links = {link["link_id"]: link for link in view["links"]}
    assert all(set(link) == LINK_FIELDS for link in links.values()), [sorted(link) for link in links.values()]
    assert links[opened["link_id"]]["last_opened"] == at and links[never["link_id"]]["last_opened"] is None
    assert {link["state"] for link in links.values()} == {"active"}


def _add(sid: str, cid: str, out: dict):
    from app.core import shortlists

    try:
        with as_persona("silico_pod_a") as conn:
            out["item"] = shortlists.add_item(conn, sid, cid, profile=profile("silico"))
    except shortlists.Refused as exc:
        out["refused"] = exc.code
    except Exception as exc:
        out["error"] = type(exc).__name__


def test_two_adds_on_a_19_item_shortlist_one_wins(fresh_db, admin_conn, monkeypatch):
    """The shortlist row is locked (through lock_for_update) before the cap is counted: the second add waits, then sees 20."""
    from app.core import shortlists
    from app.db.session import tenant_tx
    from app.web.auth import Persona

    monkeypatch.setenv("PGOPTIONS", f"-c lock_timeout={LOCK_TIMEOUT}")
    people = standard_candidates(admin_conn, "silico", 21)  # Silico: the seed has only 15 standard Carbon Bank candidates
    sl = make_shortlist(admin_conn, "silico", "pod-a", people[:19])
    tx = tenant_tx(Persona("silico_pod_a", "silico", "pod-a", "recruiter"))
    conn = tx.__enter__()
    try:
        assert shortlists.add_item(conn, sl["shortlist_id"], people[19], profile=profile("silico"))
        out = {}
        t = threading.Thread(target=_add, args=(sl["shortlist_id"], people[20], out))
        t.start()
        assert_waits_on(admin_conn, SimpleNamespace(pid=conn.info.backend_pid))
    finally:
        tx.__exit__(None, None, None)
    t.join(timeout=10)
    assert not t.is_alive() and out == {"refused": "full"}, out
    assert admin_conn.execute("select count(*) from shortlist_items where shortlist_id = %s and removed_at is null",
                              (sl["shortlist_id"],)).fetchone()[0] == 20


# 2. Routes (C-09-006) -------------------------------------------------------------------------------------------------


def new_shortlist(client, title="Shortlist") -> str:
    r = client.post("/shortlists", data={"title": title}, follow_redirects=False)
    assert r.status_code == 303, r.text
    m = re.fullmatch(r"/shortlists/([0-9a-f-]{36})", r.headers["location"])
    assert m, r.headers["location"]
    return m.group(1)


def new_link(client, sid: str, **form):
    return client.post(f"/shortlists/{sid}/links", data={"reviewer_label": "Hiring manager", **form}, follow_redirects=False)


def token_on(page: str) -> str:
    m = re.search(r'data-guest-url="[^"]*/g/([A-Za-z0-9_\-.]+)"', page)
    assert m, "the link-created page shows the URL in data-guest-url"
    return m.group(1)


def test_routes_need_a_persona(client, seeded_db):
    client.cookies.clear()
    sid = str(uuid.uuid4())
    for method, url in (("GET", "/shortlists"), ("GET", f"/shortlists/{sid}"), ("POST", "/shortlists"),
                        ("POST", f"/shortlists/{sid}/items"), ("POST", f"/shortlists/{sid}/links"),
                        ("POST", f"/shortlists/{sid}/items/{uuid.uuid4()}/remove"),
                        ("POST", f"/shortlists/{sid}/links/{uuid.uuid4()}/revoke")):
        assert client.request(method, url, follow_redirects=False).status_code == 401, f"{method} {url}"


def test_routes_create_add_refuse(fresh_db, client, admin_conn):
    a = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    login(client, "cb_hr_exec")
    sid = new_shortlist(client, "Branch managers")
    assert client.get("/shortlists").status_code == 200 and sid in client.get("/shortlists").text
    assert client.post(f"/shortlists/{sid}/items", data={"candidate_id": a}, follow_redirects=False).status_code == 303
    for cid, code in ((str(l9_record(admin_conn)[0]), "restricted"), (a, "duplicate")):
        r = client.post(f"/shortlists/{sid}/items", data={"candidate_id": cid}, follow_redirects=False)
        assert r.status_code == 409 and f'data-refused="{code}"' in r.text, code
    assert client.post(f"/shortlists/{sid}/items", data={"candidate_id": str(uuid.uuid4())}, follow_redirects=False).status_code == 404
    assert sorted(e["reason"] for e in events_named(admin_conn, "shortlist_item_refused", shortlist_id=sid)) == \
        ["duplicate", "restricted"], "a refusal's event is committed, though the add was refused"
    item = admin_conn.execute("select id::text from shortlist_items where shortlist_id = %s", (sid,)).fetchone()[0]
    assert client.post(f"/shortlists/{sid}/items/{item}/remove", follow_redirects=False).status_code == 303


def test_routes_lifetimes(fresh_db, client, admin_conn):
    login(client, "cb_hr_exec")
    sid = new_shortlist(client)
    for form, hours in (({"lifetime": "24h"}, 24), ({"lifetime": "72h"}, 72), ({}, 72)):
        r = new_link(client, sid, **form)
        assert r.status_code == 200, form
        lid = payload_claims(token_on(r.text))["lid"]
        got = admin_conn.execute("select extract(epoch from expires_at - created_at)::int / 3600 from guest_links where id = %s",
                                 (lid,)).fetchone()[0]
        assert got == hours, form
    for bad in ("7d", "48h", "168h", "0", "72"):
        r = new_link(client, sid, lifetime=bad)
        assert r.status_code == 422, bad
    assert admin_conn.execute("select count(*) from guest_links where shortlist_id = %s", (sid,)).fetchone()[0] == 3


def payload_claims(token: str) -> dict:
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def test_link_created_page_shows_the_url_once_and_only_the_hash_is_stored(fresh_db, client, admin_conn):
    from app.web import guest_auth

    login(client, "cb_hr_exec")
    sid = new_shortlist(client)
    r = new_link(client, sid, lifetime="24h")
    assert r.status_code == 200
    wrong = {k: r.headers.get(k) for k, v in SHARER_HEADERS.items() if r.headers.get(k) != v}
    assert wrong == {}, wrong
    token = token_on(r.text)
    claims = payload_claims(token)
    assert set(claims) == CLAIMS and claims["typ"] == "guest" and claims["tid"] == "carbon_bank"
    assert guest_auth.verify(token) == ("carbon_bank", claims["lid"])
    stored = admin_conn.execute("select token_sha256 from guest_links where id = %s", (claims["lid"],)).fetchone()[0]
    assert bytes(stored) == hashlib.sha256(token.encode()).digest()
    assert token not in client.get(f"/shortlists/{sid}").text, "shown once: not on the shortlist page after"
    tables = [t for (t,) in admin_conn.execute("select relname from pg_class where relnamespace = 'public'::regnamespace and relkind = 'r'")]
    found = [t for t in tables if admin_conn.execute(f'select count(*) from "{t}" x where strpos(to_jsonb(x)::text, %s) > 0',
                                                       (token.split(".")[2],)).fetchone()[0]]
    assert found == [], "the token's signature is stored nowhere"


def test_routes_ten_links_at_most(fresh_db, client, admin_conn):
    login(client, "cb_hr_exec")
    sid = new_shortlist(client)
    for _ in range(10):
        assert new_link(client, sid).status_code == 200
    r = new_link(client, sid)
    assert r.status_code == 409 and 'data-refused="links_full"' in r.text


def test_routes_revoke_twice_is_a_no_op(fresh_db, client, admin_conn):
    login(client, "cb_hr_exec")
    sid = new_shortlist(client)
    lid = payload_claims(token_on(new_link(client, sid).text))["lid"]
    assert client.post(f"/shortlists/{sid}/links/{lid}/revoke", follow_redirects=False).status_code == 303
    first = admin_conn.execute("select revoked_at from guest_links where id = %s", (lid,)).fetchone()[0]
    assert client.post(f"/shortlists/{sid}/links/{lid}/revoke", follow_redirects=False).status_code == 303
    assert admin_conn.execute("select revoked_at from guest_links where id = %s", (lid,)).fetchone()[0] == first
    assert f'data-link-id="{lid}"' in (page := client.get(f"/shortlists/{sid}").text) and 'data-link-state="revoked"' in page
    assert len(events_named(admin_conn, "guest_link_revoked", link_id=lid)) == 1


def test_routes_other_pods_and_tenants_get_404(fresh_db, client, admin_conn):
    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1)), mint=False)
    sid, lid, item = link["shortlist_id"], link["link_id"], link["item_ids"][0]
    other = standard_candidates(admin_conn, "silico", 2)[1]
    for persona in ("silico_pod_b", "cb_hr_exec"):
        login(client, persona)
        assert client.get(f"/shortlists/{sid}").status_code == 404, persona
        for url, data in ((f"/shortlists/{sid}/items", {"candidate_id": other}), (f"/shortlists/{sid}/links", {"reviewer_label": "x"}),
                          (f"/shortlists/{sid}/items/{item}/remove", {}), (f"/shortlists/{sid}/links/{lid}/revoke", {})):
            assert client.post(url, data=data, follow_redirects=False).status_code == 404, f"{persona} {url}"
    login(client, "silico_pod_a")
    assert client.get(f"/shortlists/{sid}").status_code == 200, "control: its own pod"


def test_sharer_page_shows_decisions_history_and_escapes_comments(fresh_db, client, admin_conn):
    link = make_link(admin_conn, make_shortlist(admin_conn, "carbon_bank", "cb-ta", standard_candidates(admin_conn, "carbon_bank", 1)),
                     label="Committee member 1", mint=False)
    for decision, reason, comment in (("approve", "good_match", None), ("reject", "other", PAYLOAD)):
        admin_conn.execute("insert into shortlist_decisions (tenant_id, pod_id, link_id, item_id, decision, reason, comment) "
                           "values ('carbon_bank', 'cb-ta', %s, %s, %s, %s, %s)",
                           (link["link_id"], link["item_ids"][0], decision, reason, comment))
    login(client, "cb_recruiter")
    r = client.get(f"/shortlists/{link['shortlist_id']}")
    assert r.status_code == 200
    assert r.text.count("data-decision-id=") == 2, "the latest and the history"
    assert "&lt;script&gt;" in r.text and '<script>alert' not in r.text and "<b>bold" not in r.text
    assert "Committee member 1" in r.text and f'data-link-id="{link["link_id"]}"' in r.text and 'data-link-state="active"' in r.text


def test_sharer_page_shows_last_opened_only_for_an_opened_link(fresh_db, client, admin_conn):
    """Hoang, C-09-003: "last opened" is a timestamp (data-last-opened), shown only once a guest has used the link."""
    sl = make_shortlist(admin_conn, "carbon_bank", "cb-ta", standard_candidates(admin_conn, "carbon_bank", 1))
    opened, _never = make_link(admin_conn, sl, mint=False), make_link(admin_conn, sl, mint=False)
    admin_conn.execute("update guest_links set last_used_at = now() where id = %s", (opened["link_id"],))
    login(client, "cb_recruiter")
    r = client.get(f"/shortlists/{sl['shortlist_id']}")
    assert r.status_code == 200 and r.text.count("data-last-opened=") == 1
