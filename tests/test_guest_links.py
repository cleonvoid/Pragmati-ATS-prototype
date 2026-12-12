"""Row 09 (SPEC-09): guest review links, as a guest sees them.

Sections: the guest token (app/web/guest_auth.py, C-09-004), the guest core (app/core/shortlists.py, C-09-004), the guest
routes over the API contract (C-09-005), and the revoke-vs-decision races. Links are built as the DB admin
(conftest make_link) with a token minted by guest_auth.mint, so nothing here needs the sharer's core or routes.

Fixed texts the SPEC pins (checked as text, CLAUDE.md allows it): the 404 page "This link isn't valid" and the 410 page
"This link has expired or was withdrawn. Ask the person who sent it for a new one." Everything else by data-* markers.
"""

import base64
import hashlib
import json
import logging
import re
import threading
import time
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import jwt
import psycopg
import pytest
from jwt.warnings import InsecureKeyLengthWarning
from markupsafe import escape

from conftest import (GUEST_COOKIE, age_link, events_named, guest_client, l9_record, login, make_link, make_shortlist,
                      standard_candidates)
from test_placement_lock import LOCK_TIMEOUT, assert_waits_on

NOT_VALID = "This link isn't valid"
GONE = "This link has expired or was withdrawn. Ask the person who sent it for a new one."
WITHHELD_MESSAGE = "This CV couldn't be masked safely, so it isn't shown. Nothing was shared."
GUEST_HEADERS = {
    "cache-control": "no-store", "referrer-policy": "no-referrer", "x-robots-tag": "noindex, nofollow",
    "x-content-type-options": "nosniff", "x-frame-options": "DENY",
}
CLAIMS = {"typ", "tid", "lid", "n", "iat", "exp"}


def text(r) -> str:
    return r.text.replace("&#39;", "'").replace("&#x27;", "'")


def assert_guest_headers(r, what: str) -> None:
    wrong = {k: r.headers.get(k) for k, v in GUEST_HEADERS.items() if r.headers.get(k) != v}
    assert wrong == {}, f"{what} ({r.status_code}): {wrong}"


def setup_link(admin, tenant="carbon_bank", pod="cb-ta", n=2, hours=72) -> dict:
    return make_link(admin, make_shortlist(admin, tenant, pod, standard_candidates(admin, tenant, n)), hours=hours)


@contextmanager
def as_guest(token: str):
    c = guest_client(token)
    try:
        yield c
    finally:
        c.__exit__(None, None, None)


def gref(link: dict, value: str) -> str:
    """value (an item or shortlist id) as this link names it on guest pages (guest_auth.ref)."""
    from app.web import guest_auth

    return guest_auth.ref(link["link_id"], value)


def approve_url(link: dict) -> str:
    return f"/v1/shortlists/{gref(link, link['shortlist_id'])}/approve"


def decisions(admin, link_id: str, item_id: str | None = None) -> list[tuple]:
    sql = "select decision, reason, comment from shortlist_decisions where link_id = %s"
    params = [link_id]
    if item_id:
        sql += " and item_id = %s"
        params.append(item_id)
    return admin.execute(sql + " order by decided_at, id", params).fetchall()


def b64(obj) -> str:
    raw = json.dumps(obj).encode() if not isinstance(obj, bytes) else obj
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def hs512_forgery(claims: dict, secret: str) -> str:
    """The guest's own claims and secret, signed HS512: a token the app must refuse (HS256 is pinned). PyJWT warns that a
    44-byte key is short for SHA-512; expected here, so the test asserts the warning instead of leaving it in the report."""
    with pytest.warns(InsecureKeyLengthWarning):
        return jwt.encode(claims, secret, algorithm="HS512")


def payload_of(token: str) -> dict:
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


# 1. The guest token (C-09-004) ----------------------------------------------------------------------------------------


def test_mint_claims_are_exactly_these(seeded_db):
    import jwt

    from app import settings
    from app.web import guest_auth

    lid = str(uuid.uuid4())
    for hours in (24, 72):
        token, sha = guest_auth.mint("carbon_bank", lid, hours)
        assert jwt.get_unverified_header(token)["alg"] == "HS256"
        claims = jwt.decode(token, settings.guest_jwt_secret(), algorithms=["HS256"], options={"verify_exp": False})
        assert set(claims) == CLAIMS
        assert claims["typ"] == "guest" and claims["tid"] == "carbon_bank" and claims["lid"] == lid
        assert claims["exp"] - claims["iat"] == hours * 3600
        assert isinstance(claims["n"], str) and len(claims["n"]) >= 22, "a 128-bit nonce"
        assert sha == hashlib.sha256(token.encode("ascii")).digest()
    assert guest_auth.mint("carbon_bank", lid, 72)[0] != guest_auth.mint("carbon_bank", lid, 72)[0], "a fresh nonce each time"


def test_verify_accepts_its_own_token_and_nothing_else(seeded_db):
    import jwt

    from app import settings
    from app.web import guest_auth
    from app.web.auth import issue_token

    lid = str(uuid.uuid4())
    token, _ = guest_auth.mint("silico", lid, 24)
    assert guest_auth.verify(token) == ("silico", lid)
    claims = payload_of(token)
    secret = settings.guest_jwt_secret()
    header, body, sig = token.split(".")
    flipped = header + "." + body + "." + ("A" if sig[0] != "A" else "B") + sig[1:]
    bad = {
        "garbled": "not-a-token",
        "empty": "",
        "alg none": b64({"alg": "none", "typ": "JWT"}) + "." + b64(claims) + ".",
        "HS512": hs512_forgery(claims, secret),
        "persona JWT": issue_token("cb_recruiter"),
        "dev secret": jwt.encode(claims, settings.jwt_secret(), algorithm="HS256"),
        "wrong typ": jwt.encode({**claims, "typ": "persona"}, secret, algorithm="HS256"),
        "flipped signature": flipped,
        **{f"missing {k}": jwt.encode({c: v for c, v in claims.items() if c != k}, secret, algorithm="HS256") for k in CLAIMS},
    }
    accepted = [name for name, t in bad.items() if guest_auth.verify(t) is not None]
    assert accepted == []
    expired = jwt.encode({**claims, "iat": claims["iat"] - 100 * 3600, "exp": claims["exp"] - 100 * 3600}, secret, algorithm="HS256")
    assert guest_auth.verify(expired) == ("silico", lid), "exp is not enforced here: the link row's expires_at decides"


# 2. The guest core (C-09-004) -----------------------------------------------------------------------------------------


@contextmanager
def guest_session(link: dict):
    from app.db.session import guest_tx

    with guest_tx(link["tenant_id"], link["link_id"]) as conn:
        yield conn


def test_core_check_link_outcomes(fresh_db, admin_conn):
    from app.core import shortlists
    from app.web import guest_auth

    link = setup_link(admin_conn)
    with guest_session(link) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "ok"
        assert conn.execute("select current_setting('app.pod_id')").fetchone()[0] == "cb-ta", "the pod comes from the link row"
    other_token, other_sha = guest_auth.mint(link["tenant_id"], link["link_id"], 72)
    with guest_session(link) as conn:
        assert shortlists.check_link(conn, other_sha) == "mismatch"
    assert len(events_named(admin_conn, "guest_link_refused", link_id=link["link_id"], reason="token_mismatch")) == 1
    with guest_session({**link, "link_id": str(uuid.uuid4())}) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "missing"
    admin_conn.execute("update guest_links set window_start = now(), window_count = 120 where id = %s", (link["link_id"],))
    with guest_session(link) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "throttled"
    admin_conn.execute("update guest_links set revoked_at = now(), window_count = 0 where id = %s", (link["link_id"],))
    with guest_session(link) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "gone"
    aged = setup_link(admin_conn, n=1)
    age_link(admin_conn, aged["link_id"])
    with guest_session(aged) as conn:
        assert shortlists.check_link(conn, aged["sha256"]) == "gone"
    reasons = sorted(e["reason"] for e in events_named(admin_conn, "guest_link_refused"))
    assert reasons == ["expired", "revoked", "token_mismatch"]
    assert len(events_named(admin_conn, "guest_link_throttled", link_id=link["link_id"])) == 1


def test_check_link_stamps_last_used_at_only_when_accepted(fresh_db, admin_conn):
    """Hoang, C-09-003: the one rate-limit statement also sets last_used_at; a refused request leaves it as it was."""
    from app.core import shortlists

    link = setup_link(admin_conn, n=1)
    stamp = lambda: admin_conn.execute("select last_used_at from guest_links where id = %s", (link["link_id"],)).fetchone()[0]  # noqa: E731
    assert stamp() is None
    with guest_session(link) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "ok"
    first = stamp()
    assert first is not None
    with guest_session(link) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "ok"
    second = stamp()
    assert second > first
    with guest_session(link) as conn:
        assert shortlists.check_link(conn, b"\x00" * 32) == "mismatch"
    admin_conn.execute("update guest_links set window_start = now(), window_count = 120 where id = %s", (link["link_id"],))
    with guest_session(link) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "throttled"
    admin_conn.execute("update guest_links set revoked_at = now(), window_count = 0 where id = %s", (link["link_id"],))
    with guest_session(link) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "gone"
    assert stamp() == second


def test_core_guest_items_scope_and_decisions(fresh_db, admin_conn):
    from app.config.tenants import masking_profile
    from app.core import masking, shortlists

    link = setup_link(admin_conn, n=3)
    a_item, b_item, c_item = link["item_ids"]
    admin_conn.execute("update shortlist_items set removed_at = now() where id = %s", (c_item,))
    other = setup_link(admin_conn, n=1)
    profile = masking_profile("carbon_bank")
    with guest_session(link) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "ok"
        assert [i["item_id"] for i in shortlists.guest_items(conn)] == [a_item, b_item]
        assert isinstance(shortlists.guest_item(conn, a_item, profile=profile), (masking.Masked, masking.Withheld))
        assert shortlists.guest_item(conn, c_item, profile=profile) is None, "a removed item"
        assert shortlists.guest_item(conn, other["item_ids"][0], profile=profile) is None, "another shortlist's item"
        first = shortlists.record_decision(conn, link["shortlist_id"], a_item, decision="approve", reason="good_match")
        second = shortlists.record_decision(conn, link["shortlist_id"], a_item, decision="reject", reason="budget",
                                            comment="Over budget")
        assert first and second and first != second
        assert shortlists.record_decision(conn, other["shortlist_id"], a_item, decision="approve", reason="no_reason") is None
        assert shortlists.record_decision(conn, link["shortlist_id"], c_item, decision="approve", reason="no_reason") is None
        for bad in ({"decision": "approve", "reason": "budget"}, {"decision": "maybe", "reason": "other"},
                    {"decision": "reject", "reason": "other", "comment": "x" * 501}):
            with pytest.raises(ValueError), conn.transaction():  # a savepoint, so a refusal can't end the transaction
                shortlists.record_decision(conn, link["shortlist_id"], a_item, **bad)
    assert decisions(admin_conn, link["link_id"], a_item) == [("approve", "good_match", None), ("reject", "budget", "Over budget")]
    assert len(events_named(admin_conn, "guest_decision_recorded", link_id=link["link_id"])) == 2
    assert len(events_named(admin_conn, "guest_cv_viewed", link_id=link["link_id"])) == 1


# 3. Revoke vs decision, interleaved (AC-09-08) --------------------------------------------------------------------------


def _revoke(link: dict, out: dict):
    from app.core import shortlists
    from app.db.session import tenant_tx
    from app.web.auth import Persona

    try:
        with tenant_tx(Persona("cb_hr_exec", link["tenant_id"], link["pod_id"], "hr_exec")) as conn:
            out["revoked"] = shortlists.revoke_link(conn, link["shortlist_id"], link["link_id"])
    except Exception as exc:
        out["error"] = type(exc).__name__


def _decide(link: dict, out: dict):
    from app.core import shortlists

    try:
        with guest_session(link) as conn:
            out["check"] = shortlists.check_link(conn, link["sha256"])
            if out["check"] == "ok":
                out["decision"] = shortlists.record_decision(
                    conn, link["shortlist_id"], link["item_ids"][0], decision="approve", reason="strong_match")
    except Exception as exc:
        out["error"] = type(exc).__name__


def test_revoke_waits_for_a_decision_in_flight(fresh_db, admin_conn, monkeypatch):
    """The guest holds the link row from its first statement; a revoke waits for the decision to commit."""
    from app.core import shortlists
    from app.db.session import guest_tx

    monkeypatch.setenv("PGOPTIONS", f"-c lock_timeout={LOCK_TIMEOUT}")
    link = setup_link(admin_conn, n=1)
    tx = guest_tx(link["tenant_id"], link["link_id"])
    conn = tx.__enter__()
    try:
        assert shortlists.check_link(conn, link["sha256"]) == "ok"
        out = {}
        t = threading.Thread(target=_revoke, args=(link, out))
        t.start()  # the revoke's transaction starts now, before the decision, and waits on the link row
        assert_waits_on(admin_conn, SimpleNamespace(pid=conn.info.backend_pid))
        assert shortlists.record_decision(conn, link["shortlist_id"], link["item_ids"][0], decision="approve", reason="good_match")
    finally:
        tx.__exit__(None, None, None)
    t.join(timeout=10)
    assert not t.is_alive() and "error" not in out and out.get("revoked") is True, out
    decided_at, revoked_at = admin_conn.execute(
        "select d.decided_at, l.revoked_at from shortlist_decisions d join guest_links l on l.id = d.link_id "
        "where l.id = %s", (link["link_id"],)).fetchone()
    assert decided_at < revoked_at, "revoked_at is when the revoke took effect (after the lock), not when its transaction began"


def test_a_decision_waits_for_an_uncommitted_revoke_and_then_gets_gone(fresh_db, admin_conn, monkeypatch):
    from app.core import shortlists
    from app.db.session import tenant_tx
    from app.web.auth import Persona

    monkeypatch.setenv("PGOPTIONS", f"-c lock_timeout={LOCK_TIMEOUT}")
    link = setup_link(admin_conn, n=1)
    tx = tenant_tx(Persona("cb_hr_exec", link["tenant_id"], link["pod_id"], "hr_exec"))
    conn = tx.__enter__()
    try:
        assert shortlists.revoke_link(conn, link["shortlist_id"], link["link_id"]) is True
        out = {}
        t = threading.Thread(target=_decide, args=(link, out))
        t.start()
        assert_waits_on(admin_conn, SimpleNamespace(pid=conn.info.backend_pid))
    finally:
        tx.__exit__(None, None, None)
    t.join(timeout=10)
    assert not t.is_alive() and "error" not in out, out
    assert out["check"] == "gone" and "decision" not in out
    assert decisions(admin_conn, link["link_id"]) == []


# 4. The guest routes (C-09-005) ---------------------------------------------------------------------------------------


def test_open_link_sets_the_cookie_and_redirects(fresh_db, admin_conn, client):
    link = setup_link(admin_conn)
    r = client.get(f"/g/{link['token']}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/guest"
    assert_guest_headers(r, "GET /g/{token}")
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{GUEST_COOKIE}=") and "HttpOnly" in cookie and "samesite=lax" in cookie.lower() and "Path=/" in cookie
    max_age = int(cookie.lower().split("max-age=")[1].split(";")[0])
    assert 71 * 3600 < max_age <= 72 * 3600, "seconds left on the link"
    assert len(events_named(admin_conn, "guest_link_opened", link_id=link["link_id"])) == 1


def test_bad_tokens_are_404_without_touching_the_database(fresh_db, admin_conn, client, monkeypatch):
    import jwt

    from app import settings
    from app.web import guest_auth
    from app.web.auth import issue_token

    link = setup_link(admin_conn)
    claims = payload_of(link["token"])
    header, body, sig = link["token"].split(".")
    tokens = {
        "garbled": "garbled-token",
        "alg none": b64({"alg": "none", "typ": "JWT"}) + "." + b64(claims) + ".",
        "HS512": hs512_forgery(claims, settings.guest_jwt_secret()),
        "persona JWT": issue_token("cb_hr_exec"),
        "missing n": jwt.encode({k: v for k, v in claims.items() if k != "n"}, settings.guest_jwt_secret(), algorithm="HS256"),
        "flipped signature": header + "." + body + "." + ("A" if sig[0] != "A" else "B") + sig[1:],
    }
    assert guest_auth.verify(link["token"]) is not None, "control"
    opened = []
    real_connect = psycopg.connect
    monkeypatch.setattr(psycopg, "connect", lambda *a, **kw: (opened.append(1), real_connect(*a, **kw))[1])
    before = admin_conn.execute("select count(*) from events").fetchone()[0]
    for name, token in tokens.items():
        r = client.get(f"/g/{token}", follow_redirects=False)
        assert r.status_code == 404 and NOT_VALID in text(r), name
        assert_guest_headers(r, f"/g/ {name}")
        assert GUEST_COOKIE not in r.headers.get("set-cookie", ""), name
    assert opened == [], "a bad token is refused before any database connection"
    monkeypatch.setattr(psycopg, "connect", real_connect)
    assert admin_conn.execute("select count(*) from events").fetchone()[0] == before, "no event: a bad token has no tenant"


def test_hash_mismatch_and_unknown_link(fresh_db, admin_conn, client):
    from app.web import guest_auth

    link = setup_link(admin_conn)
    twin, _ = guest_auth.mint(link["tenant_id"], link["link_id"], 72)  # validly signed, same link, another nonce
    r = client.get(f"/g/{twin}", follow_redirects=False)
    assert r.status_code == 404 and NOT_VALID in text(r)
    assert len(events_named(admin_conn, "guest_link_refused", link_id=link["link_id"], reason="token_mismatch")) == 1
    stranger, _ = guest_auth.mint("silico", link["link_id"], 72)  # another tenant's tid with this lid: no such row there
    unknown, _ = guest_auth.mint("carbon_bank", str(uuid.uuid4()), 72)
    for token in (stranger, unknown):
        r = client.get(f"/g/{token}", follow_redirects=False)
        assert r.status_code == 404 and NOT_VALID in text(r)


def test_revoked_and_expired_are_410_with_one_page(fresh_db, admin_conn, client):
    revoked, expired = setup_link(admin_conn), setup_link(admin_conn)
    with as_guest(revoked["token"]) as g:
        assert g.get("/guest").status_code == 200
        admin_conn.execute("update guest_links set revoked_at = now() where id = %s", (revoked["link_id"],))
        r = g.get("/guest")
        assert r.status_code == 410 and GONE in text(r), "a revoke takes effect on the very next request"
        assert_guest_headers(r, "/guest after revoke")
        assert f'{GUEST_COOKIE}=""' in r.headers.get("set-cookie", "") or "max-age=0" in r.headers.get("set-cookie", "").lower()
    age_link(admin_conn, expired["link_id"])
    pages = []
    for link in (revoked, expired):
        r = client.get(f"/g/{link['token']}", follow_redirects=False)
        assert r.status_code == 410 and GONE in text(r)
        pages.append(r.text)
    assert pages[0] == pages[1], "the same page for revoked and expired"
    reasons = {e["reason"] for e in events_named(admin_conn, "guest_link_refused")}
    assert reasons == {"revoked", "expired"}


def test_guest_sees_only_its_shortlists_active_items(fresh_db, admin_conn):
    link = setup_link(admin_conn, n=3)
    admin_conn.execute("update shortlist_items set removed_at = now() where id = %s", (link["item_ids"][2],))
    l9_item = str(admin_conn.execute(
        "insert into shortlist_items (tenant_id, pod_id, shortlist_id, candidate_id, position) "
        "values ('carbon_bank', 'cb-ta', %s, %s, 9) returning id", (link["shortlist_id"], l9_record(admin_conn)[0])).fetchone()[0])
    same_pod = setup_link(admin_conn, n=1)
    si = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1)))
    si_b = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-b", standard_candidates(admin_conn, "silico", 1)))
    with as_guest(link["token"]) as g:
        assert g.get(f"/guest/items/{gref(link, link['item_ids'][0])}").status_code == 200, "control: its own item"
        assert g.get(f"/guest/items/{link['item_ids'][0]}").status_code == 404, "the internal id is not a guest's ref"
        others = {"removed": link["item_ids"][2], "exec_band_L9": l9_item, "another shortlist": same_pod["item_ids"][0],
                  "another tenant": si["item_ids"][0]}
        for name, item in {**{f"{k} (ref)": gref(link, v) for k, v in others.items()},
                           "another shortlist (its own link's ref)": gref(same_pod, same_pod["item_ids"][0]),
                           **others, "not an id": "not-an-id", "unknown": str(uuid.uuid4())}.items():
            r = g.get(f"/guest/items/{item}")
            assert r.status_code == 404 and NOT_VALID in text(r), name
            r = g.post(approve_url(link), data={"item_id": item, "decision": "approve", "reason": "no_reason"}, follow_redirects=False)
            assert r.status_code == 404, f"decision on {name}"
        admin_conn.execute("update candidates set confidentiality_tier = 'exec_band_L9' where id = %s", (link["candidate_ids"][1],))
        assert g.get(f"/guest/items/{gref(link, link['item_ids'][1])}").status_code == 404, "a candidate made exec_band_L9 after sharing"
    with as_guest(si["token"]) as g:  # Pod A's guest; Pod B's item of the same tenant
        assert g.get(f"/guest/items/{gref(si, si_b['item_ids'][0])}").status_code == 404
        assert g.get(f"/guest/items/{gref(si_b, si_b['item_ids'][0])}").status_code == 404
    assert decisions(admin_conn, link["link_id"]) == []


def test_the_list_shows_positions_never_names_ids_or_pods(fresh_db, admin_conn):
    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 3),
                                                 title="Internal title for Pod A"))
    names = [r[0] for r in admin_conn.execute("select full_name from candidates where id = any(%s)", (link["candidate_ids"],))]
    with as_guest(link["token"]) as g:
        r = g.get("/guest")
    assert r.status_code == 200
    assert_guest_headers(r, "/guest")
    body = text(r)
    for n, item in enumerate(link["item_ids"], 1):
        assert f'data-item-ref="{gref(link, item)}"' in body and f"Candidate {n}" in body
    leaks = [v for v in [*names, *link["candidate_ids"], *link["item_ids"], link["shortlist_id"], link["link_id"], "pod-a",
                         "Pod A", "Internal title for Pod A"] if v in body]
    assert leaks == []


def test_item_page_is_mask_output(fresh_db, admin_conn):
    from app.config.tenants import masking_profile
    from app.core import masking
    from app.core import shortlists

    link = setup_link(admin_conn, n=1)
    cid = link["candidate_ids"][0]
    with guest_session(link) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "ok"  # sets the pod from the link row
        expected = masking.mask(conn, cid, purpose="guest", profile=masking_profile("carbon_bank"))
    assert isinstance(expected, masking.Masked)
    raw = admin_conn.execute("select full_name, email, phone from candidates where id = %s", (cid,)).fetchone()
    with as_guest(link["token"]) as g:
        r = g.get(f"/guest/items/{gref(link, link['item_ids'][0])}")
    assert r.status_code == 200 and 'data-mask="masked"' in r.text
    assert str(escape(expected.text)) in r.text
    assert [v for v in raw if v and v in r.text] == []
    assert_guest_headers(r, "/guest/items/{item_id}")
    assert len(events_named(admin_conn, "guest_cv_viewed", link_id=link["link_id"], result="masked")) == 1


def test_withheld_cv_shows_only_the_message(seeded_db, client, admin_conn):
    from test_masking import CASES, ensure_cv_pii

    ids = ensure_cv_pii(client)
    case = next(c for c in CASES if c["case_id"] == "CV-PII-16")
    link = make_link(admin_conn, make_shortlist(admin_conn, case["tenant"], "pod-a" if case["tenant"] == "silico" else "cb-ta",
                                                 [ids["CV-PII-16"]]))
    with as_guest(link["token"]) as g:
        r = g.get(f"/guest/items/{gref(link, link['item_ids'][0])}")
    assert r.status_code == 200 and 'data-mask="withheld"' in r.text and WITHHELD_MESSAGE in text(r)
    assert [v for v in [*case["absent"], case["name"], case["email"]] if v in r.text] == []


def test_decisions_form_json_bearer_append_only(fresh_db, admin_conn):
    link = setup_link(admin_conn)
    a_item = link["item_ids"][0]
    a_ref = gref(link, a_item)
    with as_guest(link["token"]) as g:
        r = g.post(approve_url(link), data={"item_id": a_ref, "decision": "approve", "reason": "good_match"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == f"/guest/items/{a_ref}"
        assert_guest_headers(r, "approve form 303")
        assert 'data-latest-decision="approve"' in g.get("/guest").text
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as api:
        r = api.post(approve_url(link), json={"item_id": a_ref, "decision": "reject", "reason": "budget"},
                     headers={"Authorization": f"Bearer {link['token']}"})
        assert r.status_code == 201 and set(r.json()) == {"decision_id"}
        assert_guest_headers(r, "approve JSON 201")
        r = api.post(approve_url(link), json={"item_id": a_ref, "decision": "approve", "reason": "no_reason"})
        assert r.status_code == 401, "no cookie, no Bearer"
        assert_guest_headers(r, "approve 401")
    assert decisions(admin_conn, link["link_id"], a_item) == [("approve", "good_match", None), ("reject", "budget", None)]
    with as_guest(link["token"]) as g:
        assert 'data-latest-decision="reject"' in g.get("/guest").text, "the latest counts"
        other = setup_link(admin_conn, n=1)
        for sid in (gref(other, other["shortlist_id"]), gref(link, other["shortlist_id"]), link["shortlist_id"]):
            r = g.post(f"/v1/shortlists/{sid}/approve",
                       data={"item_id": a_ref, "decision": "approve", "reason": "no_reason"}, follow_redirects=False)
            assert r.status_code == 404, "{id} is not this link's ref for its shortlist"
            assert_guest_headers(r, "approve 404")
        r = g.post(approve_url(link), data={"item_id": a_item, "decision": "approve", "reason": "no_reason"}, follow_redirects=False)
        assert r.status_code == 404, "the internal item id is not a guest's ref"
        for bad in ({"decision": "approve", "reason": "budget"}, {"decision": "maybe", "reason": "other"}, {"decision": "reject"}):
            r = g.post(approve_url(link), data={"item_id": a_ref, **bad}, follow_redirects=False)
            assert r.status_code == 422, bad
            assert_guest_headers(r, "approve 422")
    assert len(decisions(admin_conn, link["link_id"], a_item)) == 2
    events = events_named(admin_conn, "guest_decision_recorded", link_id=link["link_id"])
    assert [(e["decision"], e["reason"], e["has_comment"]) for e in events] == [("approve", "good_match", False), ("reject", "budget", False)]


def test_comments_500_stored_501_refused_never_shown_to_the_guest(fresh_db, admin_conn):
    link = setup_link(admin_conn)
    item = gref(link, link["item_ids"][0])
    ok, too_long = "Ý kiến " + "x" * 493, "y" * 501
    assert len(ok) == 500
    with as_guest(link["token"]) as g:
        r = g.post(approve_url(link), data={"item_id": item, "decision": "reject", "reason": "other", "comment": too_long},
                   follow_redirects=False)
        assert r.status_code == 422 and too_long not in r.text, "refused, and the 422 page doesn't echo it"
        r = g.post(approve_url(link), data={"item_id": item, "decision": "reject", "reason": "other", "comment": ok},
                   follow_redirects=False)
        assert r.status_code == 303
        pages = [g.get("/guest").text, g.get(f"/guest/items/{item}").text]
    assert decisions(admin_conn, link["link_id"]) == [("reject", "other", ok)]
    assert [p for p in pages if "Ý kiến" in p or "xxxxxxxxxx" in p] == [], "a comment is never shown to a guest"
    assert admin_conn.execute("select count(*) from events where properties::text like '%%xxxxxxxxxx%%' "
                              "or properties::text like '%%Ý kiến%%'").fetchone()[0] == 0
    assert [e["has_comment"] for e in events_named(admin_conn, "guest_decision_recorded", link_id=link["link_id"])] == [True]


def test_no_decision_after_a_revoke(fresh_db, admin_conn):
    link = setup_link(admin_conn)
    with as_guest(link["token"]) as g:
        admin_conn.execute("update guest_links set revoked_at = now() where id = %s", (link["link_id"],))
        r = g.post(approve_url(link), data={"item_id": gref(link, link["item_ids"][0]), "decision": "approve", "reason": "no_reason"},
                   follow_redirects=False)
        assert r.status_code == 410
        assert_guest_headers(r, "approve 410")
    assert decisions(admin_conn, link["link_id"]) == []


def test_rate_limit_121st_request_is_429_with_one_event(fresh_db, admin_conn):
    link = setup_link(admin_conn)
    with as_guest(link["token"]) as g:
        admin_conn.execute("update guest_links set window_start = now(), window_count = 119 where id = %s", (link["link_id"],))
        assert g.get("/guest").status_code == 200, "the 120th request in the window"
        seen = [g.get("/guest"), g.get(f"/guest/items/{gref(link, link['item_ids'][0])}"),
                g.post(approve_url(link), data={"item_id": gref(link, link["item_ids"][0]), "decision": "approve", "reason": "no_reason"},
                       follow_redirects=False)]
        assert [r.status_code for r in seen] == [429, 429, 429]
        for r in seen:
            assert_guest_headers(r, "429")
        r = fresh_get(f"/g/{link['token']}")
        assert r.status_code == 429
        assert_guest_headers(r, "/g/ 429")
    assert len(events_named(admin_conn, "guest_link_throttled", link_id=link["link_id"])) == 1
    assert decisions(admin_conn, link["link_id"]) == []


def fresh_get(url: str):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        return c.get(url, follow_redirects=False)


def test_a_guest_500_is_the_fixed_page_with_the_headers(fresh_db, admin_conn, monkeypatch, capsys):
    """FR-09-11, 15: an exception in a guest route becomes the fixed 500 page, with the five headers; neither the page nor
    the server log shows the token or the path."""
    from fastapi.testclient import TestClient

    from app.core import shortlists
    from app.main import app

    link = setup_link(admin_conn, n=1)

    def broken(conn):
        raise RuntimeError("planted failure")

    monkeypatch.setattr(shortlists, "guest_items", broken)
    with TestClient(app, raise_server_exceptions=False) as c:
        assert c.get(f"/g/{link['token']}", follow_redirects=False).status_code == 303
        r = c.get("/guest")
    assert r.status_code == 500 and "Something went wrong" in r.text
    assert_guest_headers(r, "500")
    out = capsys.readouterr().out
    assert "guest route error: RuntimeError" in out
    assert [v for v in (link["token"], link["token"].split(".")[2], "planted failure") if v in r.text + out] == []


def test_cookies_do_not_cross(fresh_db, admin_conn, client):
    link = setup_link(admin_conn)
    cid = link["candidate_ids"][0]
    with as_guest(link["token"]) as g:
        for url in ("/pool", f"/candidates/{cid}", f"/candidates/{cid}/blind", "/events/recent", "/hires", "/imports"):
            assert g.get(url, follow_redirects=False).status_code == 401, f"guest cookie on {url}"
    r = fresh_get_with_bearer("/events/recent", link["token"])
    assert r.status_code == 401, "a guest Bearer token on /events/recent"
    login(client, "cb_hr_exec")
    for url in ("/guest", f"/guest/items/{gref(link, link['item_ids'][0])}"):
        assert client.get(url, follow_redirects=False).status_code == 401, f"persona cookie on {url}"
    r = client.post(approve_url(link), data={"item_id": gref(link, link["item_ids"][0]), "decision": "approve", "reason": "no_reason"},
                    follow_redirects=False)
    assert r.status_code == 401
    assert decisions(admin_conn, link["link_id"]) == []


def fresh_get_with_bearer(url: str, token: str):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        return c.get(url, headers={"Authorization": f"Bearer {token}"}, follow_redirects=False)


def test_guest_pages_have_no_event_console(fresh_db, admin_conn, client):
    """AC-09-19 (Hoang, PLAN STOP): no event console, no /events/recent, no htmx, no persona picker, no internal link."""
    link = setup_link(admin_conn)
    revoked = setup_link(admin_conn, n=1)
    admin_conn.execute("update guest_links set revoked_at = now() where id = %s", (revoked["link_id"],))
    with as_guest(link["token"]) as g:
        pages = {"/guest": g.get("/guest"), "item": g.get(f"/guest/items/{gref(link, link['item_ids'][0])}"),
                 "404": g.get(f"/guest/items/{uuid.uuid4()}")}
    pages["410"] = client.get(f"/g/{revoked['token']}", follow_redirects=False)
    pages["/g/ 404"] = client.get("/g/garbled", follow_redirects=False)
    forbidden = ["event-console", "/events/recent", "hx-get", "hx-post", "hx-trigger", "htmx-4.0.2", 'name="persona"',
                 'href="/pool', 'href="/candidates', 'href="/hires', 'href="/imports', 'href="/impact', 'href="/shortlists',
                 'action="/login']
    found = {name: [f for f in forbidden if f in r.text] for name, r in pages.items()}
    assert {name: hits for name, hits in found.items() if hits} == {}
    assert pages["/guest"].status_code == 200 and pages["item"].status_code == 200


def test_token_never_leaves(fresh_db, admin_conn, caplog):
    """AC-09-17 (Hoang's test c): the token, its signature part, its SHA-256 hex and its nonce appear in no response body,
    no header (but the guest cookie it is), no Location, no access-log line and no table column (but the stored hash)."""
    from fastapi.testclient import TestClient

    from app.main import app

    caplog.set_level(logging.INFO, logger="app.access")
    link = setup_link(admin_conn)
    token = link["token"]
    header, body, sig = token.split(".")
    secrets_ = {"token": token, "signature": sig, "sha256": hashlib.sha256(token.encode()).hexdigest(),
                "nonce": payload_of(token)["n"], "payload": body}
    flipped = header + "." + body + "." + ("A" if sig[0] != "A" else "B") + sig[1:]
    responses = []
    with TestClient(app) as c:
        responses.append(c.get(f"/g/{token}", follow_redirects=False))
        item = gref(link, link["item_ids"][0])
        for _ in range(2):
            responses += [c.get("/guest"), c.get(f"/guest/items/{item}"), c.get(f"/guest/items/{uuid.uuid4()}"),
                          c.post(approve_url(link), data={"item_id": item, "decision": "approve", "reason": "good_match"},
                                 follow_redirects=False),
                          c.post(approve_url(link), data={"item_id": item, "decision": "approve", "reason": "budget"},
                                 follow_redirects=False),
                          c.post(approve_url(link), content=b"{not json", headers={"Content-Type": "application/json",
                                                                                    "Authorization": f"Bearer {token}"}),
                          c.post(f"/v1/shortlists/{uuid.uuid4()}/approve", json={"item_id": item, "decision": "approve",
                                                                                  "reason": "no_reason"},
                                 headers={"Authorization": f"Bearer {token}"}),
                          c.get(f"/g/{flipped}", follow_redirects=False), c.get(f"/g/{token}x", follow_redirects=False)]
            admin_conn.execute("update guest_links set window_start = now(), window_count = 120 where id = %s", (link["link_id"],))
        responses += [c.get("/guest"), c.get(f"/g/{token}", follow_redirects=False)]
        admin_conn.execute("update guest_links set window_count = 0, revoked_at = now() where id = %s", (link["link_id"],))
        responses += [c.get("/guest"), c.get(f"/g/{token}", follow_redirects=False)]
    statuses = {r.status_code for r in responses}
    assert {303, 200, 404, 410, 422, 429} <= statuses, f"every status class was driven: {sorted(statuses)}"
    problems = []
    for r in responses:
        for name, value in secrets_.items():
            if value in r.text:
                problems.append(f"{r.request.method} {r.status_code}: {name} in the body")
            for key, header_value in r.headers.multi_items():
                if key.lower() == "set-cookie" and header_value.startswith(f"{GUEST_COOKIE}="):
                    continue  # the guest cookie holds the token by design (FR-09-04)
                if value in header_value:
                    problems.append(f"{r.request.method} {r.status_code}: {name} in header {key}")
    lines = [rec.getMessage() for rec in caplog.records if rec.name == "app.access"]
    assert any("route=/g/{token}" in line for line in lines), lines
    problems += [f"access log: {name}" for line in lines for name, value in secrets_.items() if value in line]
    tables = [t for (t,) in admin_conn.execute(
        "select relname from pg_class where relnamespace = 'public'::regnamespace and relkind = 'r'")]
    for table in tables:
        row_text = "to_jsonb(t) - 'token_sha256'" if table == "guest_links" else "to_jsonb(t)"
        for name, value in secrets_.items():
            if admin_conn.execute(f'select count(*) from "{table}" t where strpos(({row_text})::text, %s) > 0',
                                  (value,)).fetchone()[0]:
                problems.append(f"table {table}: {name}")
    stored = admin_conn.execute("select token_sha256 from guest_links where id = %s", (link["link_id"],)).fetchone()[0]
    assert bytes(stored) == hashlib.sha256(token.encode()).digest(), "only the hash is stored"
    assert problems == [], problems


def test_guest_events_carry_only_allowed_keys(fresh_db, admin_conn):
    from app.core.events import check_event

    link = setup_link(admin_conn)
    good = {
        "guest_link_opened": {"shortlist_id": link["shortlist_id"], "link_id": link["link_id"]},
        "guest_cv_viewed": {"shortlist_id": link["shortlist_id"], "link_id": link["link_id"],
                            "candidate_id": link["candidate_ids"][0], "result": "masked"},
        "guest_decision_recorded": {"shortlist_id": link["shortlist_id"], "link_id": link["link_id"],
                                    "candidate_id": link["candidate_ids"][0], "decision": "reject", "reason": "budget",
                                    "has_comment": True},
        "guest_link_refused": {"link_id": link["link_id"], "reason": "token_mismatch"},
        "guest_link_throttled": {"link_id": link["link_id"]},
    }
    for name, props in good.items():
        check_event(name, "guest_page", props)
    for name, extra in (("guest_link_opened", {"token": link["token"]}), ("guest_link_opened", {"reviewer_label": "Ms A"}),
                        ("guest_decision_recorded", {"comment": "free text"}), ("guest_link_refused", {"reason": "because"}),
                        ("guest_link_opened", {"token_sha256": link["sha256"].hex()})):
        with pytest.raises(ValueError):
            check_event(name, "guest_page", {**good[name], **extra})
    with as_guest(link["token"]) as g:
        g.get(f"/guest/items/{gref(link, link['item_ids'][0])}")
        g.post(approve_url(link), data={"item_id": gref(link, link["item_ids"][0]), "decision": "approve", "reason": "strong_match",
                                        "comment": "fine"}, follow_redirects=False)
    rows = admin_conn.execute("select event_name, ui_trigger, tenant_context, properties from events "
                              "where tenant_context ? 'guest_link_id' order by id").fetchall()
    assert {r[0] for r in rows} >= {"guest_link_opened", "guest_cv_viewed", "guest_decision_recorded", "cv_masked"}
    for name, trigger, ctx, props in rows:
        check_event(name, trigger, props)
        assert ctx["guest_link_id"] == link["link_id"] and ctx["role"] == "guest", (name, ctx)


# Hoang, C-09-005 approval -----------------------------------------------------------------------------------------------


def guest_walk(token: str) -> list[str]:
    """Every URL a guest is sent to and every page it sees, following only the pages' own links: /g/ → /guest → each item
    → its decision form → the redirect → /guest again. The /g/{token} URL itself (the token) is left out."""
    from fastapi.testclient import TestClient

    from app.main import app

    seen = []
    with TestClient(app) as c:
        r = c.get(f"/g/{token}", follow_redirects=False)
        seen += [r.headers["location"], c.get("/guest").text]
        for href in re.findall(r'href="(/guest/items/[^"]+)"', seen[-1]):
            page = c.get(href).text
            action = re.search(r'action="([^"]+)"', page).group(1)
            item = re.search(r'name="item_id" value="([^"]+)"', page).group(1)
            r = c.post(action, data={"item_id": item, "decision": "approve", "reason": "good_match"}, follow_redirects=False)
            assert r.status_code == 303, r.status_code
            seen += [href, page, action, r.headers["location"], c.get("/guest").text]
    return seen


def test_two_links_to_one_candidate_share_no_identifier(fresh_db, admin_conn):
    """Hoang, C-09-005 approval: guest pages and URLs carry no internal id (candidate, item, shortlist, link), no pod and no
    tenant or client name; items are named per link. Pod A's and Pod B's links to the same candidate share no identifier:
    every URL and attribute value both show is also on a control link to another candidate (template text, not an id)."""
    cid, other = standard_candidates(admin_conn, "silico", 2)
    links = {"a": make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", [cid])),
             "b": make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-b", [cid])),
             "control": make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-c", [other]))}
    walks = {k: guest_walk(link["token"]) for k, link in links.items()}
    internal = [cid, other, *(v for l in links.values() for v in (l["shortlist_id"], l["link_id"], *l["item_ids"]))]
    # Row 19 white-label exception: Silico guest pages carry Silico branding with zero Pragmati chrome,
    # while Carbon Bank, Pragmati, pod names/IDs, internal IDs, and downstream system names stay strictly forbidden.
    named = ["pragmati", "carbon_bank", "carbon bank", "carbon-bank", "pod-a", "pod-b", "pod-c", "pod a", "pod b", "pod c",
             "cb-ta", "peoplecore", "bench erp", "vn-paysync"]
    found = [(k, v) for k, walk in walks.items() for s in walk for v in internal if v in s]
    found += [(k, v) for k, walk in walks.items() for s in walk for v in named if v in s.lower()]
    assert found == [], found

    def ids(walk):  # URLs and every attribute value on the pages
        return {v for s in walk for v in ([s] if s.startswith("/") else re.findall(r'[\w-]+="([^"]*)"', s))}

    shared = (ids(walks["a"]) & ids(walks["b"])) - ids(walks["control"])
    assert shared == set(), f"an identifier both links show: {shared}"
    assert walks["a"][2] != walks["b"][2], "the same item is named differently per link"


def test_latest_decision_ties_break_on_id(fresh_db, admin_conn):
    """Hoang, C-09-005 approval: "latest" is ORDER BY decided_at, id. Two decisions with the same decided_at: the higher id
    is the latest, on the guest's list and on the sharer's view, whatever the insert order."""
    from app.core import shortlists
    from app.db.session import tenant_tx
    from app.web.auth import Persona

    link = setup_link(admin_conn, n=2)
    expected = {}
    for n, (item, (low_d, high_d)) in enumerate(zip(link["item_ids"], (("approve", "reject"), ("reject", "approve")))):
        low, high = f"00000000-0000-4000-8000-00000000000{n}", f"ffffffff-ffff-4fff-bfff-fffffffffff{n}"
        for did, d in ((high, high_d), (low, low_d)):  # the higher id is inserted first: insert order must not decide
            admin_conn.execute(
                "insert into shortlist_decisions (id, tenant_id, pod_id, link_id, item_id, decision, reason, decided_at) "
                "values (%s, 'carbon_bank', 'cb-ta', %s, %s, %s, %s, '2026-12-07 12:00:00+07')",
                (did, link["link_id"], item, d, "good_match" if d == "approve" else "budget"))
        expected[item] = high_d
    with as_guest(link["token"]) as g:
        body = g.get("/guest").text
    assert {item: re.search(f'data-item-ref="{gref(link, item)}" data-latest-decision="(\\w*)"', body).group(1)
            for item in link["item_ids"]} == expected
    with tenant_tx(Persona(key="cb_recruiter", tenant_id="carbon_bank", pod_id="cb-ta", role="recruiter")) as conn:
        view = shortlists.shortlist_view(conn, link["shortlist_id"])
    assert {item: d[0]["decision"] for item, d in view["links"][0]["decisions"].items()} == expected


def test_a_removal_while_the_page_is_open_does_not_move_the_decision(fresh_db, admin_conn):
    """Hoang, C-09-005 approval: "Candidate N" is only a label; the form carries the link's ref for the item. The sharer
    removes Candidate 2 while the reviewer has Candidate 3's page open: the decision lands on Candidate 3's item, which the
    list now labels Candidate 2."""
    link = setup_link(admin_conn, n=3)
    with as_guest(link["token"]) as g:
        page = g.get(f"/guest/items/{gref(link, link['item_ids'][2])}").text
        action = re.search(r'action="([^"]+)"', page).group(1)
        item = re.search(r'name="item_id" value="([^"]+)"', page).group(1)
        admin_conn.execute("update shortlist_items set removed_at = now() where id = %s", (link["item_ids"][1],))
        r = g.post(action, data={"item_id": item, "decision": "reject", "reason": "budget"}, follow_redirects=False)
        assert r.status_code == 303
        body = g.get("/guest").text
    assert admin_conn.execute("select item_id::text from shortlist_decisions where link_id = %s",
                              (link["link_id"],)).fetchall() == [(link["item_ids"][2],)]
    assert re.search(f'data-item-ref="{gref(link, link["item_ids"][2])}" data-latest-decision="reject">\\s*<a [^>]*>Candidate 2<', body)


def test_refs_and_tokens_never_stand_in_for_each_other(fresh_db, admin_conn):
    """Hoang, C-09-006 approval: guest_auth.ref is HMAC-SHA256 under GUEST_JWT_SECRET (the token's key), domain-separated:
    its input is "guest-ref:<link id>:<id>", while a token's signature is over "<b64url header>.<b64url payload>", which
    can't hold a ':'. So no ref is a token or a token signature, and no token (or its signature) is a ref."""
    import hashlib as _hashlib
    import hmac as _hmac

    from app import settings
    from app.web import guest_auth

    link = setup_link(admin_conn, n=1)
    token, lid = link["token"], link["link_id"]
    header, payload, sig = token.split(".")
    refs = [gref(link, link["item_ids"][0]), gref(link, link["shortlist_id"])]
    expected = _hmac.new(settings.guest_jwt_secret().encode(), f"guest-ref:{lid}:{link['item_ids'][0]}".encode(),
                         _hashlib.sha256).digest()[:16]
    assert refs[0] == base64.urlsafe_b64encode(expected).rstrip(b"=").decode(), "the key and the prefixed input, pinned"
    assert ":" not in f"{header}.{payload}", "a token's signing input never has the ref's separator"
    for r in refs:
        assert guest_auth.verify(r) is None, "a ref is not a token"
        assert guest_auth.verify(f"{header}.{payload}.{r}") is None, "a ref is not a token's signature"
        assert r != sig
    with as_guest(token) as g:
        for v in (token, sig, f"{header}.{payload}"):
            assert g.get(f"/guest/items/{v}").status_code == 404, "a token where an item ref goes"
            assert g.post(f"/v1/shortlists/{v}/approve", data={"item_id": refs[0], "decision": "approve",
                                                               "reason": "no_reason"}, follow_redirects=False).status_code == 404
            assert g.post(approve_url(link), data={"item_id": v, "decision": "approve", "reason": "no_reason"},
                          follow_redirects=False).status_code == 404
    assert decisions(admin_conn, lid) == []


def test_a_decision_waiting_on_its_link_does_not_stall_other_requests(fresh_db, admin_conn):
    """C-09-007 review: approve is async (it reads the body), so its guest transaction must run off the event loop. With
    the link row held FOR UPDATE, a decision waits on it; meanwhile /healthz on the same app must still answer at once."""
    from app.settings import admin_dsn

    link = setup_link(admin_conn, n=1)
    out, threads = {}, []
    g = guest_client(link["token"])
    holder = psycopg.connect(admin_dsn())
    try:
        holder.execute("select 1 from guest_links where id = %s for update", (link["link_id"],))
        decide = threading.Thread(target=lambda: out.update(decision=g.post(
            approve_url(link), data={"item_id": gref(link, link["item_ids"][0]), "decision": "approve", "reason": "good_match"},
            follow_redirects=False).status_code))
        threads.append(decide)
        decide.start()
        assert_waits_on(admin_conn, SimpleNamespace(pid=holder.info.backend_pid))  # the decision is waiting on the row
        health = threading.Thread(target=lambda: out.update(health=g.get("/healthz").status_code))
        threads.append(health)
        started = time.monotonic()
        health.start()
        health.join(timeout=0.5)
        waited = time.monotonic() - started
    finally:
        holder.rollback()
        holder.close()
        for t in threads:
            t.join(timeout=10)
        g.__exit__(None, None, None)
    assert out.get("health") == 200 and waited < 0.5, f"/healthz waited {waited:.2f} s behind a decision on a held link"
    assert out.get("decision") == 303, "the decision went through once the row was free"
