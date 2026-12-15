"""C-03-003 (and C-03-007 for the toggle): the Bench ERP simulator on the sims process, over real HTTP.

AC-03-05 (signature, skew, idempotency, fail toggle, page), AC-03-04 (the replay with a changed key), AC-03-16 (access,
grants), AC-03-01 (the sim side of Roll off). The simulator verifies with its OWN HMAC code; these tests sign with the
test's own `sign()` (conftest), so neither side's code checks itself.

Name keywords for `pytest -k`: bench_sim, failure (the toggle, C-03-007).
"""

import json
import time
import uuid

import httpx
import pytest

from conftest import BENCH_URL, SIMS_BASE, bench_page, bench_post, placement_body, roll_off, set_fail_next, sign, signed_headers


def log_rows(conn) -> list[dict]:
    cur = conn.execute("select * from sim_webhook_log order by received_at, id")
    names = [c.name for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def accepted(conn, key: str) -> int:
    return conn.execute(
        "select count(*) from sim_webhook_log where idempotency_key = %s and status_code = 201", (key,)).fetchone()[0]


# AC-03-05: the placements API ---------------------------------------------------------------------


def test_bench_sim_a_signed_placement_is_201_and_logged(bench, admin_conn):
    key = f"handoff:{uuid.uuid4()}:1"
    r = bench_post(placement_body(), key=key)
    assert r.status_code == 201, r.text
    assert accepted(admin_conn, key) == 1
    row = [x for x in log_rows(admin_conn) if x["idempotency_key"] == key][0]
    assert row["signature_ok"] is True and row["erp_id"] == "ERP-ENG-136"


def test_bench_sim_a_wrong_secret_is_401_bad_signature(bench, admin_conn):
    key = f"handoff:{uuid.uuid4()}:1"
    r = bench_post(placement_body(), key=key, secret="not-the-secret")
    assert r.status_code == 401 and r.json() == {"error": "bad_signature"}
    assert accepted(admin_conn, key) == 0


def test_bench_sim_replay_with_a_changed_key_is_401_bad_signature(bench, admin_conn):
    """AC-03-04 (Hoang, Q1): the key is signed. The same timestamp, signature and body under a different key fails."""
    body = placement_body()
    key = f"handoff:{uuid.uuid4()}:1"
    headers = signed_headers(__import__("os").environ["BENCH_ERP_WEBHOOK_SECRET"], key, body)
    assert bench_post(body, headers=headers).status_code == 201
    replay = dict(headers, **{"Idempotency-Key": f"handoff:{uuid.uuid4()}:1"})
    r = bench_post(body, headers=replay)
    assert r.status_code == 401 and r.json() == {"error": "bad_signature"}
    assert accepted(admin_conn, replay["Idempotency-Key"]) == 0


@pytest.mark.parametrize("drop", ["X-Pragmati-Timestamp", "X-Pragmati-Signature", "Idempotency-Key"])
def test_bench_sim_missing_headers_are_401(bench, drop):
    body = placement_body()
    headers = signed_headers(__import__("os").environ["BENCH_ERP_WEBHOOK_SECRET"], f"handoff:{uuid.uuid4()}:1", body)
    del headers[drop]
    r = bench_post(body, headers=headers)
    assert r.status_code == 401


@pytest.mark.parametrize("skew", [301, -301])
def test_bench_sim_clock_skew_over_300_s_is_401(bench, skew):
    r = bench_post(placement_body(), ts=int(time.time()) + skew)
    assert r.status_code == 401 and r.json() == {"error": "clock_skew"}


def test_bench_sim_same_key_same_body_is_200_original_and_one_record(bench, admin_conn):
    body, key = placement_body(), f"handoff:{uuid.uuid4()}:1"
    first = bench_post(body, key=key)
    again = bench_post(body, key=key)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    assert accepted(admin_conn, key) == 1


def test_bench_sim_same_key_different_body_is_409(bench, admin_conn):
    key = f"handoff:{uuid.uuid4()}:1"
    assert bench_post(placement_body(), key=key).status_code == 201
    r = bench_post(placement_body(start_date="2027-02-01"), key=key)
    assert r.status_code == 409 and r.json() == {"error": "idempotency_key_reused"}
    assert accepted(admin_conn, key) == 1


def test_bench_sim_bad_fields_are_422_without_values(bench):
    r = bench_post(placement_body(start_date="not-a-date-SECRET"))
    assert r.status_code == 422
    assert "SECRET" not in r.text


def test_bench_sim_a_placement_marks_the_engineer_assigned_again_in_the_erp(bench, admin_conn):
    """FR-03-12: after a 201 the engineer can be rolled off again later (rolled_off false, no event id)."""
    admin_conn.execute("update sim_bench_engineers set rolled_off = true, rolloff_event_id = gen_random_uuid() where erp_id = 'ERP-ENG-120'")
    assert bench_post(placement_body(erp_id="ERP-ENG-120")).status_code == 201
    rolled, event = admin_conn.execute(
        "select rolled_off, rolloff_event_id from sim_bench_engineers where erp_id = 'ERP-ENG-120'").fetchone()
    assert (rolled, event) == (False, None)


# AC-03-05 / C-03-007: the fail toggle ----------------------------------------------------------------


def test_bench_sim_failure_toggle_answers_503_three_times_then_201(bench, admin_conn):
    set_fail_next("on")
    codes = [bench_post(placement_body()).status_code for _ in range(4)]
    assert codes == [503, 503, 503, 201]
    assert admin_conn.execute("select value from sim_settings where key = 'bench_fail_next'").fetchone()[0] == 0


def test_bench_sim_failure_toggle_off_clears_it(bench):
    set_fail_next("on")
    set_fail_next("off")
    assert bench_post(placement_body()).status_code == 201


def test_bench_sim_failure_toggle_bad_mode_is_422(bench):
    from conftest import sim_cookie

    r = httpx.post(f"{BENCH_URL}/fail-next", data={"mode": "sometimes"}, cookies=sim_cookie(), timeout=5)
    assert r.status_code == 422


# The page (AC-03-05, AC-03-16) ----------------------------------------------------------------------


def test_bench_sim_page_lists_engineers_and_the_log_without_names_or_pods(bench, admin_conn):
    from conftest import SILICO_SEED

    assert bench_post(placement_body(pod_id="pod-a")).status_code == 201
    r = bench_page("silico_pod_b")
    assert r.status_code == 200
    assert "ERP-ENG-111" in r.text and "Roll off" in r.text
    for e in SILICO_SEED["engineers"]:
        assert e["name"] not in r.text
    assert "pod-a" not in r.text and "Pod A" not in r.text


def test_bench_sim_page_uses_the_silico_design_system(bench):
    page = bench_page().text
    assert 'data-tenant="silico"' in page and "<style" not in page
    for css in ("tokens.css", "app.css", "silico-theme.css"):
        assert f'href="/static/{css}"' in page
        assert httpx.get(f"{SIMS_BASE}/static/{css}", timeout=5).status_code == 200, css


def test_bench_sim_page_without_a_persona_is_401(bench):
    assert httpx.get(BENCH_URL, timeout=5).status_code == 401
    assert httpx.post(f"{BENCH_URL}/engineers/ERP-ENG-111/roll-off", timeout=5).status_code == 401
    assert httpx.post(f"{BENCH_URL}/fail-next", data={"mode": "on"}, timeout=5).status_code == 401


def test_bench_sim_roll_off_of_an_unknown_engineer_is_404(bench):
    assert roll_off("ERP-ENG-999").status_code == 404


def test_bench_sim_app_roles_have_no_grant_on_the_webhook_log(seeded_db, admin_conn):
    """AC-03-16: the ATS's roles can't touch the simulator's tables."""
    for role in ("pragmati_app", "pragmati_worker"):
        rows = admin_conn.execute(
            "select privilege_type from information_schema.role_table_grants where grantee = %s and table_name = 'sim_webhook_log'",
            (role,)).fetchall()
        assert rows == [], role
    assert admin_conn.execute(
        "select has_table_privilege('sim_role', 'sim_webhook_log', 'insert')").fetchone()[0] is True


# AC-03-01 (sim side): Roll off signs and sends to the ATS -------------------------------------------


def test_bench_sim_roll_off_sends_a_signed_event_and_shows_the_ats_answer(bench, admin_conn):
    r = roll_off("ERP-ENG-111")
    assert r.status_code in (200, 303)
    page = bench_page().text
    assert "202 in " in page, "the row shows the ATS's answer and the round trip, e.g. '202 in 37 ms'"
    rolled, event_id = admin_conn.execute(
        "select rolled_off, rolloff_event_id from sim_bench_engineers where erp_id = 'ERP-ENG-111'").fetchone()
    assert rolled is True and event_id is not None
    keys = [r[0] for r in admin_conn.execute("select idempotency_key from outbox where kind = 'availability.released'")]
    assert keys == [f"erp-event:{event_id}"]


def test_bench_sim_resend_reuses_the_event_id_so_the_ats_sees_a_duplicate(bench, admin_conn):
    roll_off("ERP-ENG-111")
    first = admin_conn.execute("select rolloff_event_id from sim_bench_engineers where erp_id = 'ERP-ENG-111'").fetchone()[0]
    roll_off("ERP-ENG-111")  # now a Resend
    again = admin_conn.execute("select rolloff_event_id from sim_bench_engineers where erp_id = 'ERP-ENG-111'").fetchone()[0]
    assert first == again
    assert admin_conn.execute("select count(*) from outbox where kind = 'availability.released'").fetchone()[0] == 1


def test_bench_sim_signature_matches_the_test_hmac(seeded_db):
    """The scheme pinned in conftest.sign: sha256= + hex(HMAC-SHA256(secret, f"{ts}.{key}.{body}"))."""
    import hashlib
    import hmac

    body = json.dumps({"a": 1}).encode()
    expected = "sha256=" + hmac.new(b"s", b"1700000000.k." + body, hashlib.sha256).hexdigest()
    assert sign("s", 1700000000, "k", body) == expected
