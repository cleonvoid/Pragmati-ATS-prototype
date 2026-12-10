"""C-16-001 (built by C-16-008): B-44, the sims landing page, and the persona page's wording (SPEC-16 FR-16-15; AC-16-14).
Name keywords for `pytest -k`: landing.
"""

import httpx

from conftest import SIMS_BASE

PERSONA_SENTENCE = "Demo sign-in: pick who you are. What each person sees is enforced by the database."


def test_landing_sims_root_links_the_simulators(sims_server):
    r = httpx.get(f"{SIMS_BASE}/", timeout=5)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "Pragmati simulators" in r.text
    for path in ("/sim/peoplecore", "/sim/bench-erp"):
        assert f'href="{path}' in r.text, path


def test_landing_has_no_link_to_the_fault_plan(sims_server):
    # Caddy blocks /sim/openrouter/faults from outside: a link would 404 on the hosted demo (SPEC-16, decided at C-16-003)
    r = httpx.get(f"{SIMS_BASE}/", timeout=5)
    assert r.status_code == 200 and "/sim/openrouter/faults" not in r.text


def test_landing_fault_state_is_read_only_json(sim):
    r = httpx.get(f"{SIMS_BASE}/sim/openrouter/faults", timeout=5)
    assert r.status_code == 200 and set(r.json()) == {"kind", "remaining"}


def test_landing_persona_page_sentence(seeded_db, client):
    client.cookies.clear()
    assert PERSONA_SENTENCE in client.get("/login").text
