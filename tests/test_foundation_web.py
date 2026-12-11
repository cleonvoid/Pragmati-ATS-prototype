"""Acceptance tests for SPEC-00, HTTP side: login, JWT, 401, RLS seen through the page, htmx."""

import hashlib
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jwt
import pytest

from conftest import COOKIE, PERSONAS, login

ROOT = Path(__file__).resolve().parent.parent
HTMX = ROOT / "app" / "web" / "static" / "htmx-4.0.2.min.js"

NOTE = {
    "cb-ta": "CONFIDENTIAL CB Talent",
    "pod-a": "CONFIDENTIAL Pod A",
    "pod-b": "CONFIDENTIAL Pod B",
    "pod-c": "CONFIDENTIAL Pod C",
}
L9_NAME = "Vũ Minh Khải"  # the seeded exec_band_L9 candidate


def secret():
    return os.environ["DEV_JWT_SECRET"]


def token(claims, key=None, algorithm="HS256"):
    return jwt.encode(claims, key or secret(), algorithm=algorithm)


def valid_claims(**over):
    now = int(time.time())
    claims = {
        "tenant_id": "silico",
        "pod_id": "pod-a",
        "role": "recruiter",
        "persona": "silico_pod_a",
        "iat": now,
        "exp": now + 3600,
    }
    claims.update(over)
    return claims


def get_home_with(client, raw_token):
    client.cookies.clear()
    client.cookies.set(COOKIE, raw_token)
    return client.get("/")


# AC-00-09 ----------------------------------------------------------------------


@pytest.mark.parametrize("persona", sorted(PERSONAS))
def test_login_each_persona_sets_httponly_cookie(client, persona):
    r = login(client, persona)
    assert r.status_code == 303
    role = PERSONAS[persona][2]
    expected = "/requisitions" if role in ("branch_manager", "risk_approver") else "/interviews" if role in ("panelist_1", "panelist_2") else "/"
    assert r.headers["location"] == expected
    set_cookie = r.headers["set-cookie"]
    assert set_cookie.startswith(f"{COOKIE}=")
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()
    claims = jwt.decode(client.cookies[COOKIE], secret(), algorithms=["HS256"])
    assert (claims["tenant_id"], claims["pod_id"], claims["role"]) == PERSONAS[persona]
    assert claims["exp"] - claims["iat"] == 8 * 3600


def test_login_unknown_persona_is_400(client):
    client.cookies.clear()
    r = client.post("/login", data={"persona": "silico_pod_z"}, follow_redirects=False)  # login() would fail the test
    assert r.status_code == 400
    assert COOKIE not in r.cookies


def test_login_page_and_logout(client):
    assert client.get("/login").status_code == 200
    login(client, "silico_pod_a")
    r = client.post("/logout", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert client.get("/").status_code == 401


def test_login_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json() == {"ok": True}


# AC-00-08 ----------------------------------------------------------------------


def test_jwt_missing_cookie_is_401_with_picker(client):
    client.cookies.clear()
    r = client.get("/")
    assert r.status_code == 401
    assert 'name="persona"' in r.text
    for note in NOTE.values():
        assert note not in r.text


def test_jwt_tampered_is_401(client):
    good = token(valid_claims())
    head, payload, sig = good.split(".")
    flipped = sig[:-2] + ("AA" if sig[-2:] != "AA" else "BB")
    assert get_home_with(client, f"{head}.{payload}.{flipped}").status_code == 401


def test_jwt_alg_none_is_401(client):
    unsigned = jwt.encode(valid_claims(), key=None, algorithm="none")
    assert get_home_with(client, unsigned).status_code == 401


def test_jwt_expired_is_401(client):
    now = int(time.time())
    expired = token(valid_claims(iat=now - 7200, exp=now - 60))
    assert get_home_with(client, expired).status_code == 401


def test_jwt_wrong_secret_is_401(client):
    assert get_home_with(client, token(valid_claims(), key="not-the-secret" * 3)).status_code == 401


def test_jwt_missing_exp_is_401(client):
    claims = valid_claims()
    del claims["exp"]
    assert get_home_with(client, token(claims)).status_code == 401


def test_jwt_signed_but_unknown_combo_is_401(client):
    # Validly signed, but Silico has no pod cb-ta: the claims must match tenants.py.
    forged = token(valid_claims(tenant_id="silico", pod_id="cb-ta"))
    assert get_home_with(client, forged).status_code == 401


# AC-00-05 ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "persona,own_pod",
    [("silico_pod_a", "pod-a"), ("silico_pod_b", "pod-b"), ("silico_pod_c", "pod-c"), ("cb_recruiter", "cb-ta")],
)
def test_notes_only_own_pod(client, persona, own_pod):
    login(client, persona)
    r = client.get("/")
    assert r.status_code == 200
    for pod, note in NOTE.items():
        assert (note in r.text) == (pod == own_pod), f"{persona} sees {pod}'s note?"


def test_notes_switch_pod_a_to_pod_b(client):
    login(client, "silico_pod_a")
    assert NOTE["pod-a"] in client.get("/").text
    login(client, "silico_pod_b")  # header picker switch
    page = client.get("/").text
    assert NOTE["pod-b"] in page and NOTE["pod-a"] not in page


# AC-00-06 ----------------------------------------------------------------------


def test_exec_band_hidden_from_recruiter(client):
    login(client, "cb_recruiter")
    page = client.get("/").text
    assert L9_NAME not in page and "exec_band_L9" not in page


def test_exec_band_visible_to_hr_exec(client):
    login(client, "cb_hr_exec")
    assert L9_NAME in client.get("/").text


def test_exec_band_hidden_at_db_level(app_conn):
    from conftest import set_persona

    with app_conn.transaction():
        set_persona(app_conn, "carbon_bank", "cb-ta", "recruiter")
        assert app_conn.execute(
            "select count(*) from candidates where confidentiality_tier = 'exec_band_L9'"
        ).fetchone()[0] == 0
    with app_conn.transaction():
        set_persona(app_conn, "carbon_bank", "cb-ta", "hr_exec")
        assert app_conn.execute(
            "select count(*) from candidates where confidentiality_tier = 'exec_band_L9'"
        ).fetchone()[0] == 1


# AC-00-07 ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "tenant,pod,role,other",
    [("carbon_bank", "cb-ta", "hr_exec", "silico"), ("silico", "pod-a", "recruiter", "carbon_bank")],
)
def test_tenant_isolation_db(app_conn, tenant, pod, role, other):
    from conftest import set_persona

    with app_conn.transaction():
        set_persona(app_conn, tenant, pod, role)
        for table in ["candidates", "branches", "hires", "submittals", "candidate_sources", "pod_notes"]:
            n = app_conn.execute(
                f"select count(*) from {table} where tenant_id = %s", (other,)
            ).fetchone()[0]
            assert n == 0, f"{tenant} sees {other} rows in {table}"


def test_tenant_isolation_page_counts(client):
    login(client, "cb_recruiter")
    assert re.search(r"Candidates visible:\s*15\b", client.get("/").text)
    login(client, "cb_hr_exec")
    assert re.search(r"Candidates visible:\s*16\b", client.get("/").text)
    login(client, "silico_pod_a")
    assert re.search(r"Candidates visible:\s*40\b", client.get("/").text)


# AC-00-10 ----------------------------------------------------------------------


def test_parallel_requests_do_not_bleed(seeded_db):
    from fastapi.testclient import TestClient

    from app.main import app

    tokens = {}
    with TestClient(app) as c:
        for persona in ("silico_pod_a", "silico_pod_b"):
            login(c, persona)
            tokens[persona] = c.cookies[COOKIE]

    def one(i):
        persona = "silico_pod_a" if i % 2 == 0 else "silico_pod_b"
        mine, theirs = ("pod-a", "pod-b") if persona == "silico_pod_a" else ("pod-b", "pod-a")
        with TestClient(app) as c:
            c.cookies.set(COOKIE, tokens[persona])
            text = c.get("/").text
        return NOTE[mine] in text and NOTE[theirs] not in text

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(one, range(50)))
    assert all(results), f"{results.count(False)} of 50 responses leaked or lost the pod note"


# AC-00-15 ----------------------------------------------------------------------


def test_htmx_vendored_and_checksum_in_readme(client):
    assert HTMX.exists()
    digest = hashlib.sha256(HTMX.read_bytes()).hexdigest()
    readme = (ROOT / "README.md").read_text()
    assert digest in readme, "README must record the htmx-4.0.2.min.js SHA-256"
    assert client.get("/static/htmx-4.0.2.min.js").status_code == 200


def test_htmx_loaded_by_base_template(client):
    for path in ("/login",):
        assert '/static/htmx-4.0.2.min.js' in client.get(path).text
    login(client, "silico_pod_a")
    page = client.get("/").text
    assert '/static/htmx-4.0.2.min.js' in page
    assert 'name="persona"' in page, "the persona picker is in the header of every page"
