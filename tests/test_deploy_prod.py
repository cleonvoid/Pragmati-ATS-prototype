"""chore/deploy: the hosted demo (DEPLOY_ENV=prod) refuses a live AI flag or key, and shares the persona cookie with the
sims' subdomain over HTTPS only. Name keyword for `pytest -k`: deploy."""

import pytest

from conftest import FAKE_KEY
from test_standin_scorer import worker_output

# Real-looking values for every secret, so prod's placeholder check (FIX-07) passes and the check under test is the one that fires.
def strong() -> dict:
    from app import settings

    return {name: f"proof-{n:02d}-a8f3c1d9e07b5264" for n, name in enumerate(settings.SECRET_ENV)}


@pytest.mark.parametrize("live, key", [("1", FAKE_KEY), ("0", FAKE_KEY), ("1", "")])
def test_deploy_prod_refuses_live_flag_or_key(monkeypatch, live, key):
    from app.adapters import scoring
    monkeypatch.setenv("DEPLOY_ENV", "prod")
    monkeypatch.setenv("AI_SCORING_LIVE", live)
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    with pytest.raises(RuntimeError, match="DEPLOY_ENV=prod"):
        scoring.select()


def test_deploy_prod_standin_allowed(monkeypatch):
    from app.adapters import scoring
    monkeypatch.setenv("DEPLOY_ENV", "prod")
    monkeypatch.setenv("AI_SCORING_LIVE", "0")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert scoring.select().model_code == "standin-v1"


def test_deploy_dev_keeps_the_key(monkeypatch):
    from app.adapters import scoring
    monkeypatch.delenv("DEPLOY_ENV", raising=False)
    monkeypatch.setenv("AI_SCORING_LIVE", "0")
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    scoring.refuse_live_in_prod()  # no raise outside prod


def test_deploy_prod_worker_refuses_to_start(fresh_db):
    code, out = worker_output({**strong(), "DEPLOY_ENV": "prod", "AI_SCORING_LIVE": "0", "OPENROUTER_API_KEY": FAKE_KEY})
    assert code == 2, f"exit {code}: {out[-300:]}"
    assert "refusing to start: DEPLOY_ENV=prod" in out and "placeholder" not in out, "the key, not a placeholder, refused it"
    assert FAKE_KEY not in out


def test_deploy_prod_app_refuses_to_start(seeded_db, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    for name, value in strong().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("DEPLOY_ENV", "prod")
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    with pytest.raises(RuntimeError, match="DEPLOY_ENV=prod") as refused:
        with TestClient(app):
            pass
    assert "placeholder" not in str(refused.value), "the key, not a placeholder, refused it"


def test_deploy_cookie_domain_and_secure(client, monkeypatch):
    monkeypatch.setenv("DEPLOY_ENV", "prod")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("COOKIE_DOMAIN", "prats.uspark.space")
    r = client.post("/login", data={"persona": "cb_recruiter"}, follow_redirects=False)
    cookie = r.headers["set-cookie"].lower()
    assert "domain=prats.uspark.space" in cookie and "secure" in cookie
    assert "domain=" in client.post("/logout", follow_redirects=False).headers["set-cookie"].lower()


def test_deploy_dev_cookie_host_only(client, monkeypatch):
    monkeypatch.delenv("DEPLOY_ENV", raising=False)
    monkeypatch.delenv("COOKIE_DOMAIN", raising=False)
    cookie = client.post("/login", data={"persona": "cb_recruiter"}, follow_redirects=False).headers["set-cookie"].lower()
    assert "domain=" not in cookie and "secure" not in cookie


def _guest_cookie(client, admin_conn) -> str:
    from conftest import make_link, make_shortlist, standard_candidates

    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1)))
    r = client.get(f"/g/{link['token']}", follow_redirects=False)
    assert r.status_code == 303
    return r.headers["set-cookie"].lower()


def test_deploy_guest_cookie_secure_in_prod(fresh_db, client, admin_conn, monkeypatch):
    """FIX-05 (4): the guest cookie is the guest's token; over HTTPS only on the hosted demo."""
    monkeypatch.setenv("DEPLOY_ENV", "prod")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    cookie = _guest_cookie(client, admin_conn)
    assert "pragmati_guest=" in cookie and "secure" in cookie


def test_deploy_guest_cookie_not_secure_in_dev(fresh_db, client, admin_conn, monkeypatch):
    monkeypatch.delenv("DEPLOY_ENV", raising=False)
    cookie = _guest_cookie(client, admin_conn)
    assert "pragmati_guest=" in cookie and "secure" not in cookie
