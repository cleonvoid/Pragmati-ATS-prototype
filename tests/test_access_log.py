"""C-01-014: the app's access log records route templates, never query strings or raw paths.

A recruiter's "name contains" search travels in the URL (GET /pool/results?q=...). uvicorn's own access log would write
that URL, and so a candidate's name, into `docker compose logs`. CLAUDE.md: PII never leaves the database, and that
includes logs. So uvicorn's access log is off (`--no-access-log` in docker-compose.yml) and a middleware logs one line per
request: method, route template, status, latency_ms.

These tests drive real requests with seeded personal data in the query string and in the path, capture what the app logs,
and fail if any name, email, phone or national ID in the database appears in it.
"""

import logging
import re
import uuid

import pytest

import pii_scan
from conftest import login

ACCESS_LOGGER = "app.access"


@pytest.fixture
def seeded_person(admin_conn):
    """A standard Carbon Bank candidate's name, email and phone, and a hire's national ID (all fake seed data)."""
    name, email, phone = admin_conn.execute(
        "select full_name, email, phone from candidates "
        "where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' and email is not null and phone is not null "
        "order by full_name limit 1"
    ).fetchone()
    national_id = admin_conn.execute("select national_id from hires limit 1").fetchone()[0]
    return {"name": name, "email": email, "phone": phone, "national_id": national_id}


def access_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == ACCESS_LOGGER]


def test_access_log_a_name_search_logs_the_route_and_none_of_the_personal_data(client, admin_conn, caplog, seeded_person):
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER)
    login(client, "cb_recruiter")
    candidate_id = str(uuid.uuid4())
    requests = [
        client.get("/pool/results", params={"q": seeded_person["name"]}),           # the search that started this
        client.get("/pool/results", params={"skill": seeded_person["email"]}),
        client.get("/pool/results", params={"q": seeded_person["phone"]}),
        client.get("/pool/results", params={"q": seeded_person["national_id"]}),
        client.get(f"/candidates/{candidate_id}"),                                  # an id in the path
        client.get(f"/nobody/{seeded_person['name']}"),                             # a path no route matches
    ]
    assert requests[0].status_code == 200

    lines = access_lines(caplog)
    assert len(lines) >= len(requests), "every request is logged (otherwise an empty log proves nothing)"
    logged = "\n".join(lines)
    leaks = [value for value in pii_scan.current_pii(admin_conn) if value in logged]
    assert leaks == [], f"the access log holds personal data: {len(leaks)} value(s)"
    assert candidate_id not in logged, "a raw path (with an id) reached the log"
    assert "?" not in logged and "q=" not in logged, "a query string reached the log"


def test_access_log_one_line_per_request_with_method_route_status_and_latency(client, caplog):
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER)
    login(client, "silico_pod_b")
    caplog.clear()

    client.get("/pool/results", params={"skill": "Go"})
    client.get(f"/candidates/{uuid.uuid4()}")
    client.get("/no/such/page")

    lines = access_lines(caplog)
    assert len(lines) == 3, lines
    assert re.fullmatch(r"method=GET route=/pool/results status=200 latency_ms=\d+", lines[0]), lines[0]
    assert "route=/candidates/{candidate_id}" in lines[1], "the route template, not the raw path"
    assert "route=unmatched" in lines[2] and "status=404" in lines[2], "no route matched: say so, never the path"


def test_access_log_still_one_line_when_the_request_is_refused(client, caplog):
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER)
    client.cookies.clear()
    caplog.clear()
    r = client.get("/pool/results", params={"q": "anything"})
    assert r.status_code == 401
    (line,) = access_lines(caplog)
    assert "status=401" in line and "route=/pool/results" in line and "anything" not in line
