"""Acceptance tests for SPEC-02, the PeopleCore + VN-PaySync simulator (row 02): AC-02-06, AC-02-12 and the API contract.

Everything goes over real HTTP to the sims process the test session starts (conftest `sims_server`), the same entry point
as the Compose `sims` service, on the test DB. No simulator code is called directly (Hoang, Dec 4). The lock-window edges
use the read-only `?at=` query of GET /api/lock.

Written before any row 02 code (C-02-001). Name keywords for `pytest -k`: sim, lock, grants.
"""

import uuid

import pytest

from conftest import SIMS_URL, new_cccd, set_lock, sim_api, sim_cookie

ICT = "+07:00"


def lock_at(when: str) -> dict:
    r = sim_api("GET", "/api/lock", params={"at": when})
    assert r.status_code == 200, r.text
    return r.json()


def a_hire(**changes) -> dict:
    body = {
        "hire_ref": str(uuid.uuid4()),
        "national_id": new_cccd(),
        "full_name": "Sim Test Person",
        "branch_code": "CB-HN-01",
        "start_date": "2027-01-04",
    }
    body.update(changes)
    return body


# AC-02-06: the lock window ------------------------------------------------------------------


@pytest.mark.parametrize(
    "when, locked",
    [
        (f"2026-12-22T23:59:59{ICT}", False),
        (f"2026-12-23T00:00:00{ICT}", True),
        (f"2026-12-24T23:59:59{ICT}", True),
        (f"2026-12-25T00:00:00{ICT}", False),
        (f"2027-01-23T12:00:00{ICT}", True),   # every month, not only December
        (f"2026-12-22T17:00:00+00:00", True),   # 00:00 ICT on the 23rd, written in UTC
    ],
)
def test_sim_lock_auto_window_edges(unlocked, when, locked):
    """AC-02-06: under `auto` the lock runs from the 23rd 00:00 ICT for 48 hours."""
    set_lock("auto")
    state = lock_at(when)
    assert state["mode"] == "auto"
    assert state["locked"] is locked


def test_sim_lock_override_beats_auto(unlocked):
    """AC-02-06: `on` and `off` override the window either way."""
    set_lock("on")
    assert lock_at(f"2026-12-10T10:00:00{ICT}")["locked"] is True
    set_lock("off")
    assert lock_at(f"2026-12-23T10:00:00{ICT}")["locked"] is False


def test_sim_lock_reports_the_window(unlocked):
    """AC-02-06: the API names the window it applies (start and end, 48 h apart)."""
    set_lock("auto")
    state = lock_at(f"2026-12-23T10:00:00{ICT}")
    assert state["window_start"].startswith("2026-12-23T00:00:00")
    assert state["window_end"].startswith("2026-12-25T00:00:00")


def test_sim_lock_bad_at_is_422(unlocked):
    assert sim_api("GET", "/api/lock", params={"at": "yesterday"}).status_code == 422


def test_sim_lock_bad_mode_is_422(unlocked):
    import httpx

    r = httpx.post(f"{SIMS_URL}/lock", data={"mode": "sometimes"}, cookies=sim_cookie(), timeout=5)
    assert r.status_code == 422


def test_sim_lock_writes_423_reads_200_while_locked(unlocked):
    """AC-02-06: while locked, hand-off writes get 423 and directory reads still answer 200."""
    set_lock("on")
    body = a_hire()
    assert sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": "t-locked"}).status_code == 423
    check = sim_api("POST", "/api/directory/check",
                    json={"national_id": body["national_id"], "branch_code": "CB-HN-01", "hire_ref": body["hire_ref"]})
    assert check.status_code == 200
    assert check.json() == {"branch_known": True, "national_id_taken": False}


# The API contract -------------------------------------------------------------------------


def test_sim_hires_created_then_already_received(unlocked, admin_conn):
    """Same hire_ref twice → 201 then 200, one record (the worker-crash case relies on this)."""
    body = a_hire()
    first = sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": "k1"})
    again = sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": "k1"})
    assert (first.status_code, again.status_code) == (201, 200)
    n = admin_conn.execute("select count(*) from sim_peoplecore_workers where hire_ref = %s", (body["hire_ref"],)).fetchone()[0]
    assert n == 1


def test_sim_hires_same_key_same_body_replays_the_original_result(unlocked, admin_conn):
    """C-02-005 (Hoang, Dec 4): a repeated Idempotency-Key with the same body → 200 and the original result, no second worker."""
    body, key = a_hire(), f"replay-{uuid.uuid4()}"
    first = sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": key})
    again = sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": key})
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json(), "the original result, not a new one"
    n = admin_conn.execute("select count(*) from sim_peoplecore_workers where idempotency_key = %s", (key,)).fetchone()[0]
    assert n == 1


@pytest.mark.parametrize(
    "change, code",
    [
        ({"full_name": "Someone Else"}, "hire_ref_conflict"),   # same hire_ref: the hire_ref rule wins, whatever the key
        ({"start_date": "2027-02-01"}, "hire_ref_conflict"),
        ({"hire_ref": str(uuid.uuid4()), "national_id": new_cccd()}, "idempotency_key_reused"),  # a different hire, same key
    ],
)
def test_sim_hires_same_key_different_body_is_409(unlocked, admin_conn, change, code):
    """C-02-005 (Hoang, Dec 4): a repeated Idempotency-Key with a different body → 409, nothing stored, no value echoed."""
    body, key = a_hire(), f"reuse-{uuid.uuid4()}"
    assert sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": key}).status_code == 201
    other = {**body, **change}
    r = sim_api("POST", "/api/hires", json=other, headers={"Idempotency-Key": key})
    assert r.status_code == 409
    assert r.json() == {"error": code}
    assert all(str(v) not in r.text for v in other.values()), "error bodies hold a code, never a value sent"
    assert admin_conn.execute("select count(*) from sim_peoplecore_workers where idempotency_key = %s", (key,)).fetchone()[0] == 1


@pytest.mark.parametrize(
    "change",
    [{"full_name": "Someone Else"}, {"start_date": "2027-02-01"}, {"branch_code": "CB-HN-02"}, {"national_id": new_cccd()}],
)
@pytest.mark.parametrize("same_key", [True, False])
def test_sim_hires_same_hire_ref_different_body_is_409_hire_ref_conflict(unlocked, admin_conn, change, same_key):
    """AC-02-30 (Hoang, Dec 4): the same hire_ref with a different body → 409 `hire_ref_conflict`, whatever the key.
    The first record is untouched and nothing is echoed."""
    body = a_hire()
    first = sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": "k-first"})
    assert first.status_code == 201
    other = {**body, **change}
    r = sim_api("POST", "/api/hires", json=other, headers={"Idempotency-Key": "k-first" if same_key else f"k-{uuid.uuid4()}"})
    assert r.status_code == 409
    assert r.json() == {"error": "hire_ref_conflict"}
    assert all(str(v) not in r.text for v in other.values())
    rows = admin_conn.execute(
        "select national_id, full_name, branch_code, start_date::text from sim_peoplecore_workers where hire_ref::text = %s",
        (body["hire_ref"],),
    ).fetchall()
    assert rows == [(body["national_id"], body["full_name"], body["branch_code"], body["start_date"])]


def test_sim_hires_same_hire_ref_same_body_new_key_is_200_with_the_original_result(unlocked, admin_conn):
    """AC-02-30: the same hire_ref with the same body (even under a new key) → 200, the original result, still one record."""
    body = a_hire()
    first = sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": "k-one"})
    again = sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": "k-two"})
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    assert admin_conn.execute("select count(*) from sim_peoplecore_workers where hire_ref::text = %s", (body["hire_ref"],)).fetchone()[0] == 1


def test_peoplecore_handoff_adapter_maps_the_conflict_to_a_failed_delivery(unlocked):
    """AC-02-30: PeopleCoreHandoff sends the same hire twice (delivered both times: a 200 replay counts), then with
    different details: failed, detail `hire_ref_conflict` (a code, no value)."""
    from app.adapters.carbon_bank import PeopleCoreHandoff

    hire_id = str(uuid.uuid4())
    payload = {"hire_id": hire_id, "candidate_id": str(uuid.uuid4()), "full_name": "Adapter Test Person",
               "national_id": new_cccd(), "branch_code": "CB-HN-01", "start_date": "2027-01-04"}
    adapter = PeopleCoreHandoff()
    assert adapter.send("hire.handoff", payload, "handoff:a:1").status == "delivered"
    assert adapter.send("hire.handoff", payload, "handoff:a:2").status == "delivered"   # a 200, new key, same body
    conflict = adapter.send("hire.handoff", {**payload, "full_name": "A Different Name"}, "handoff:a:3")
    assert (conflict.status, conflict.detail) == ("failed", "hire_ref_conflict")
    assert payload["national_id"] not in str(conflict) and "Different" not in str(conflict)


def test_sim_hires_conflict_on_another_workers_id(unlocked):
    body = a_hire()
    assert sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": "k2"}).status_code == 201
    other = a_hire(national_id=body["national_id"])
    r = sim_api("POST", "/api/hires", json=other, headers={"Idempotency-Key": "k3"})
    assert r.status_code == 409
    assert body["national_id"] not in r.text, "error bodies hold a code, never the value sent"


def test_sim_hires_bad_fields_422(unlocked):
    r = sim_api("POST", "/api/hires", json=a_hire(national_id="12345"), headers={"Idempotency-Key": "k4"})
    assert r.status_code == 422
    assert "12345" not in r.text


def test_sim_directory_check_knows_branches_and_workers(unlocked):
    body = a_hire()
    sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": "k5"})
    theirs = sim_api("POST", "/api/directory/check",
                     json={"national_id": body["national_id"], "branch_code": "CB-XX-99", "hire_ref": str(uuid.uuid4())})
    assert theirs.json() == {"branch_known": False, "national_id_taken": True}
    mine = sim_api("POST", "/api/directory/check",
                   json={"national_id": body["national_id"], "branch_code": "CB-HN-01", "hire_ref": body["hire_ref"]})
    assert mine.json() == {"branch_known": True, "national_id_taken": False}, "its own record is not a duplicate"


# AC-02-12: who may call what -----------------------------------------------------------------


@pytest.mark.parametrize("key", [None, "wrong-key"])
@pytest.mark.parametrize(
    "method, path, body",
    [
        ("GET", "/api/lock", None),
        ("POST", "/api/directory/check", {"national_id": "000000000000", "branch_code": "CB-HN-01", "hire_ref": str(uuid.uuid4())}),
        ("POST", "/api/hires", {"hire_ref": str(uuid.uuid4())}),
    ],
)
def test_sim_api_needs_the_key(sims_server, key, method, path, body):
    """AC-02-12: no key or a wrong key → 401 on every API route."""
    r = sim_api(method, path, key=key, json=body)
    assert r.status_code == 401


def test_sim_page_needs_a_persona(sims_server):
    """The page and toggle need a persona JWT (fail closed)."""
    import httpx

    assert httpx.get(SIMS_URL, timeout=5).status_code == 401
    assert httpx.post(f"{SIMS_URL}/lock", data={"mode": "on"}, timeout=5).status_code == 401


def test_sim_page_shows_masked_ids_and_no_names(unlocked):
    """AC-02-12: received hires show a masked national ID, the branch and the time; no names."""
    import httpx

    body = a_hire(full_name="Sim Visible Name")
    assert sim_api("POST", "/api/hires", json=body, headers={"Idempotency-Key": "k6"}).status_code == 201
    page = httpx.get(SIMS_URL, cookies=sim_cookie("silico_pod_a"), timeout=5)
    assert page.status_code == 200
    assert body["national_id"] not in page.text
    assert "•" * 9 + body["national_id"][-3:] in page.text
    assert "Sim Visible Name" not in page.text


def test_sim_grants_app_and_worker_have_none_on_sim_tables(admin_conn):
    """AC-02-12: the ATS roles can't touch sim_* (only sim_role can); the simulator is reached over HTTP."""
    tables = [r[0] for r in admin_conn.execute("select tablename from pg_tables where tablename like 'sim\\_%'")]
    assert tables
    for role in ("pragmati_app", "pragmati_worker"):
        for t in tables:
            for priv in ("select", "insert", "update", "delete"):
                has = admin_conn.execute("select has_table_privilege(%s, %s, %s)", (role, t, priv)).fetchone()[0]
                assert not has, f"{role} has {priv} on {t}"
