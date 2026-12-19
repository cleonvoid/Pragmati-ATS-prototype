"""CHORE-hackathon, Card 1: the hosted demo's sign-in page (app/web/site_login.py). What Caddy does with it (the open and
blocked paths, the real client IP) is checked by scripts/proof_deploy.sh. Name keyword for `pytest -k`: site_login."""

import time
from concurrent.futures import ThreadPoolExecutor

import jwt
import pytest

from app.web import site_login
from app.web.auth import issue_token

PASSWORD = "proof-correct-horse-battery"
PAGE = {"Accept": "text/html", "X-Forwarded-Method": "GET", "X-Forwarded-Host": "prats.uspark.space"}


@pytest.fixture(scope="module")
def stored():
    return site_login.hash_password(PASSWORD)


@pytest.fixture
def site(client, monkeypatch, stored):
    """The test client with the hosted demo's settings and nobody blocked."""
    for name, value in {"SITE_LOGIN_USER": "demo", "SITE_LOGIN_HASH": stored, "APP_HOST": "prats.uspark.space",
                        "SIMS_HOST": "sims.prats.uspark.space", "COOKIE_DOMAIN": "prats.uspark.space", "DEPLOY_ENV": "prod"}.items():
        monkeypatch.setenv(name, value)
    site_login._failed.clear()
    client.cookies.clear()
    yield client
    site_login._failed.clear()
    client.cookies.clear()


def sign_in(client, password=PASSWORD, username="demo", **form):
    return client.post("/signin", data={"username": username, "password": password, **form}, follow_redirects=False)


def check(client, token=None, **headers):
    cookie = {"Cookie": f"{site_login.COOKIE}={token}"} if token else {}
    return client.get("/signin/check", headers={**PAGE, **headers, **cookie}, follow_redirects=False)


def test_site_login_form_is_one_a_password_manager_knows(site):
    html = site.get("/signin").text
    assert 'method="post"' in html and 'autocomplete="username"' in html and 'autocomplete="current-password"' in html
    assert 'for="username"' in html and 'for="password"' in html and 'type="password"' in html


def test_site_login_cookie(site):
    r = sign_in(site)
    assert r.status_code == 303 and r.headers["location"] == "https://prats.uspark.space/"
    cookie = r.headers["set-cookie"].lower()
    for part in ("httponly", "secure", "samesite=lax", "max-age=86400", "domain=prats.uspark.space", "path=/"):
        assert part in cookie, part
    token = r.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims["exp"] - claims["iat"] == 86400
    assert check(site, token).status_code == 204


@pytest.mark.parametrize("user,password", [("demo", "wrong"), ("other", PASSWORD), ("", ""), ("demo", "mật khẩu")])
def test_site_login_refuses(site, user, password):
    r = sign_in(site, password, user)
    assert r.status_code == 401 and "set-cookie" not in r.headers
    assert not password or password not in r.text


def test_site_login_refuses_other_tokens(site, monkeypatch):
    good = site_login.issue_cookie()
    now = int(time.time())

    def made(key=None, **claims):
        return jwt.encode({"typ": "site", "iat": now, "exp": now + 60, **claims}, key or site_login._key(), algorithm="HS256")

    assert check(site, made()).status_code == 204  # the helper makes a good one, so the refusals below mean something
    bad = {"expired": made(exp=now - 1), "guest type": made(typ="guest"), "tampered": good[:-4] + "AAAA", "junk": "x.y.z",
           "persona token": issue_token("silico_pod_c"), "unsigned": jwt.encode({"typ": "site", "iat": now, "exp": now + 60}, None, algorithm="none")}
    for name, token in bad.items():
        assert check(site, token).status_code == 303, name
    monkeypatch.setenv("SITE_LOGIN_HASH", site_login.hash_password("another-password"))
    assert check(site, good).status_code == 303, "a new password ends old sessions"


def test_site_login_check_answers_by_kind_of_request(site):
    r = check(site, **{"X-Forwarded-Uri": "/pool/results?q=Nguyen&skill=Go"})
    assert r.status_code == 303
    assert r.headers["location"] == "https://prats.uspark.space/signin?site=app&path=%2Fpool%2Fresults", "the query is dropped"
    r = check(site, **{"X-Forwarded-Host": "sims.prats.uspark.space", "X-Forwarded-Uri": "/sim/bench-erp"})
    assert r.headers["location"] == "https://prats.uspark.space/signin?site=sims&path=%2Fsim%2Fbench-erp"
    for headers in ({"HX-Request": "true"}, {"X-Forwarded-Method": "POST"}, {"Accept": "*/*"}):
        r = check(site, **headers)
        assert r.status_code == 401 and "<form" not in r.text, headers


@pytest.mark.parametrize("target,path,host", [
    ("sims", "/sim/bench-erp", "sims.prats.uspark.space"), ("app", "/pool", "prats.uspark.space"),
    ("evil.example", "/", "prats.uspark.space"), ("https://evil.example", "/", "prats.uspark.space"),
    ("app", "https://evil.example/", "prats.uspark.space"), ("app", "//evil.example", "prats.uspark.space"),
    ("app", ".evil.example/", "prats.uspark.space"), ("app", "@evil.example", "prats.uspark.space"),
    ("app", "/\\evil.example", "prats.uspark.space"), ("app", "/\r\nLocation: https://evil.example", "prats.uspark.space"),
])
def test_site_login_redirects_only_to_our_hosts(site, target, path, host):
    r = sign_in(site, site=target, path=path)
    assert r.status_code == 303
    assert r.headers["location"].startswith(f"https://{host}/") and "\n" not in r.headers["location"]
    assert len(r.headers.get_list("location")) == 1


def test_site_login_blocks_one_ip_and_only_new_sign_ins(site):
    from fastapi.testclient import TestClient

    from app.main import app
    token = sign_in(site).headers["set-cookie"].split(";")[0].split("=", 1)[1]
    for _ in range(site_login.MAX_TRIES):
        assert sign_in(site, "wrong").status_code == 401
    r = sign_in(site)
    assert r.status_code == 429 and 0 < int(r.headers["retry-after"]) <= site_login.WINDOW_SECONDS + 1
    assert "set-cookie" not in r.headers, "the right password doesn't help while blocked"
    assert check(site, token).status_code == 204, "someone already signed in keeps working"
    assert sign_in(TestClient(app, client=("203.0.113.7", 1))).status_code == 303, "another address isn't blocked"


def test_site_login_block_ends_and_success_clears(site, monkeypatch):
    monkeypatch.setattr(site_login, "password_ok", lambda user, password: password == PASSWORD)  # quick
    clock = [1000.0]
    monkeypatch.setattr(site_login.time, "monotonic", lambda: clock[0])
    for _ in range(site_login.MAX_TRIES - 1):
        site_login.try_sign_in("a", "demo", "wrong")
    assert site_login.try_sign_in("a", "demo", PASSWORD) == (True, 0)
    assert "a" not in site_login._failed, "a success clears the count"
    for _ in range(site_login.MAX_TRIES):
        site_login.try_sign_in("a", "demo", "wrong")
    assert site_login.try_sign_in("a", "demo", PASSWORD)[0] is False
    clock[0] += site_login.WINDOW_SECONDS
    assert site_login.try_sign_in("a", "demo", PASSWORD) == (True, 0)


def test_site_login_parallel_guesses_all_count(site, monkeypatch):
    checked = []

    def slow_no(user, password):
        checked.append(1)
        time.sleep(0.01)
        return False

    monkeypatch.setattr(site_login, "password_ok", slow_no)
    with ThreadPoolExecutor(20) as pool:
        answers = list(pool.map(lambda _: site_login.try_sign_in("b", "demo", "x"), range(40)))
    assert len(checked) == site_login.MAX_TRIES
    assert sum(1 for _, wait in answers if wait) == 40 - site_login.MAX_TRIES


def test_site_login_is_off_without_a_hash(site, monkeypatch):
    token = site_login.issue_cookie()
    monkeypatch.delenv("SITE_LOGIN_HASH")
    assert site.get("/signin").status_code == 404 and sign_in(site).status_code == 404
    assert check(site, token).status_code == 303 and check(site, site_login.issue_cookie()).status_code == 303


def test_site_login_malformed_hash_lets_nobody_in(site, monkeypatch):
    for bad in ("change-me", "scrypt:zz:00", "scrypt::", "scrypt:00"):
        monkeypatch.setenv("SITE_LOGIN_HASH", bad)
        assert sign_in(site).status_code == 401, bad
        site_login._failed.clear()
