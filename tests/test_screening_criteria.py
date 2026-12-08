"""C-15-001 (built by C-15-002 and C-15-007): screening criteria on a requisition (SPEC-15 FR-15-01; AC-15-01).

The contract these tests pin (SPEC-15 API contract and Data):
- POST /requisitions/{id}/criteria (form, `lines` repeated, at most 8): 303 back to /requisitions/{id}; 422 fragment with
  data-error, the refused value never echoed; 404 for a requisition the pod can't see.
- requisitions.criteria text[] not null default '{}', with a check: at most 8 elements, each 3–120 characters, no line
  break. The database refuses a bad array even from the superuser.

Name keywords for `pytest -k`: criteria.
"""

import psycopg
import pytest

from conftest import CRITERIA, admin_dsn, login, open_requisition, set_criteria

BAD = {
    "nine lines": [f"Criterion number {n}" for n in range(1, 10)],
    "two characters": ["ok"],
    "121 characters": ["r" * 121],
    "a line break": ["Leads code reviews\nand mentors juniors"],
    "an email": ["Contact criterion.probe@example.vn first"],
    "nine digits in a row": ["Employee id 123456789 required"],
    "a url": ["Portfolio at https://example.vn/portfolio"],
}
REFUSED_TEXT = "Criteria can't contain contact details or ids"


@pytest.fixture
def req(fresh_db, client):
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        rid = open_requisition(admin, "silico", "pod-a")
    login(client, "silico_pod_a")
    return rid


def criteria_of(rid: str) -> list[str]:
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        return admin.execute("select criteria from requisitions where id = %s", (rid,)).fetchone()[0]


def test_criteria_saved_in_order(req, client):
    r = set_criteria(client, req, CRITERIA)
    assert r.status_code == 303, f"saving criteria answered {r.status_code}"
    assert r.headers["location"].endswith(f"/requisitions/{req}")
    assert criteria_of(req) == CRITERIA


@pytest.mark.parametrize("case", sorted(BAD))
def test_criteria_refused_without_echoing_the_value(req, client, case):
    lines = BAD[case]
    r = set_criteria(client, req, lines)
    assert r.status_code == 422, f"{case}: answered {r.status_code}"
    assert "data-error" in r.text, f"{case}: no error fragment"
    for line in lines[-1:]:  # the offending line (for nine lines, the ninth) is not in the response
        assert line not in r.text, f"{case}: the refused value is echoed"
    if case in ("an email", "nine digits in a row", "a url"):
        assert REFUSED_TEXT in r.text
    assert criteria_of(req) == [], f"{case}: something was stored"


def test_criteria_cleared_with_no_lines(req, client):
    assert set_criteria(client, req, CRITERIA).status_code == 303
    assert set_criteria(client, req, []).status_code == 303
    assert criteria_of(req) == []


def test_criteria_another_pod_or_tenant_gets_404(req, client):
    for persona in ("silico_pod_b", "cb_recruiter"):
        login(client, persona)
        assert set_criteria(client, req, CRITERIA).status_code == 404, persona
    assert criteria_of(req) == []


def test_criteria_carbon_bank_pending_requisition_is_editable(fresh_db, client):
    """Carbon Bank: criteria can be edited in any status (only Screen needs open)."""
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        rid = open_requisition(admin, "carbon_bank", "cb-ta", status="pending_approval", title="Teller")
    login(client, "cb_recruiter")
    assert set_criteria(client, rid, CRITERIA).status_code == 303
    assert criteria_of(rid) == CRITERIA


@pytest.mark.parametrize("case", ["nine lines", "two characters", "121 characters", "a line break"])
def test_criteria_database_check_refuses_even_the_superuser(fresh_db, case):
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        rid = open_requisition(admin)
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute("update requisitions set criteria = %s where id = %s", (BAD[case], rid))


def test_criteria_core_refusal_codes_and_hash():
    """The core check the form uses (C-15-003); the hash is over the lines joined by \\n, in order (FR-15-12)."""
    import hashlib

    from conftest import need
    s = need("app.core.screening", "C-15-003")
    assert s.criteria_refusal(CRITERIA) is None and s.criteria_refusal([]) is None
    expected = {"nine lines": "too_many", "two characters": "bad_length", "121 characters": "bad_length",
                "a line break": "line_break", "an email": "looks_personal", "nine digits in a row": "looks_personal",
                "a url": "looks_personal"}
    assert {case: s.criteria_refusal(BAD[case]) for case in BAD} == expected
    assert s.criteria_refusal(["Python 3.12 and Go 1.22", "8 years of Java"]) is None, "short numbers are fine"
    assert s.criteria_sha256(["a b c", "d e f"]) == hashlib.sha256(b"a b c\nd e f").hexdigest()
