"""AC-00-18: PII never leaves the database through telemetry or stored outbound payloads.

Named test_zz_* so it runs last, after every other test (later rows' tests run the demo
flows: imports, hand-offs, webhooks), and scans what they produced.

The scan itself lives in tests/pii_scan.py, because `fresh_db` (conftest) runs it too: before
every database reset and again after its test. This file keeps the final end-to-end scan and
proves the scanner and the guard really catch a leak.
"""

import uuid

import psycopg
import pytest

import conftest
import pii_scan
from conftest import admin_dsn


def test_no_pii_seed_values_collected(seeded_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        pii = pii_scan.current_pii(conn)
        name, email, phone_norm = conn.execute(
            "select full_name, email, phone_norm from candidates order by full_name limit 1"
        ).fetchone()
        nid = conn.execute("select national_id from sim_peoplecore_workers limit 1").fetchone()[0]
    assert {name, email, nid} <= pii
    assert pii_scan.phone_forms(phone_norm) <= pii


def test_no_pii_in_events_or_payloads(seeded_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        hits = pii_scan.find_pii(conn)
    assert hits == [], f"PII found outside the candidate record: {hits[:5]}"


@pytest.mark.parametrize(
    "form", ["as_entered", "e164", "digits", "itviec", "linkedin", "email", "name", "national_id"]
)
def test_no_pii_scanner_catches_planted_value(seeded_db, form):
    with psycopg.connect(admin_dsn()) as conn:  # not autocommit: rolled back at the end
        name, email, phone, phone_norm = conn.execute(
            "select full_name, email, phone, phone_norm from candidates limit 1"
        ).fetchone()
        nid = conn.execute("select national_id from hires limit 1").fetchone()[0]
        rest = phone_norm[3:]
        planted = {
            "as_entered": phone,
            "e164": phone_norm,
            "digits": "0" + rest,
            "itviec": f"0{rest[:3]} {rest[3:6]} {rest[6:]}",
            "linkedin": f"84-{rest[:3]}-{rest[3:6]}-{rest[6:]}",
            "email": email,
            "name": name,
            "national_id": nid,
        }[form]
        conn.execute(
            "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) "
            "values ('silico', 'planted', 'pytest', '{}', jsonb_build_object('ref', %s::text))",
            (planted,),
        )
        assert pii_scan.find_pii(conn) != [], f"scanner missed a planted {form} value"
        conn.rollback()


# Row 01: contacts kept per board row (candidate_sources) ---------------------------------


@pytest.mark.parametrize("where", ["events", "outbox_last_error"])
def test_no_pii_scanner_catches_an_old_email_only_on_candidate_sources(seeded_db, where):
    """An email that is no longer on `candidates`, only on one of its sources, is still personal data."""
    old_email = f"old.{uuid.uuid4().hex[:8]}@example.vn"
    with psycopg.connect(admin_dsn()) as conn:  # rolled back at the end
        cid, tenant = conn.execute("select id, tenant_id from candidates limit 1").fetchone()
        conn.execute(
            "insert into candidate_sources (tenant_id, candidate_id, board, email, email_norm) "
            "values (%s, %s, 'linkedin', %s, %s)",
            (tenant, cid, old_email, old_email),
        )
        assert old_email in pii_scan.current_pii(conn), "current_pii must read candidate_sources contacts"
        if where == "events":
            conn.execute(
                "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) "
                "values (%s, 'planted', 'pytest', '{}', jsonb_build_object('ref', %s::text))",
                (tenant, old_email),
            )
        else:  # a psycopg error message such as "Key (email_norm)=(...)" stored by a worker
            conn.execute(
                "insert into outbox (tenant_id, kind, idempotency_key, payload, last_error) "
                "values (%s, 'import.parse', %s, '{}', %s)",
                (tenant, f"planted:{uuid.uuid4()}", f"Key (email_norm)=({old_email}) already exists"),
            )
        assert pii_scan.find_pii(conn) != [], f"scanner missed an old email planted in {where}"
        conn.rollback()


# The guard behind `fresh_db` -----------------------------------------------------------------


def test_reset_is_refused_when_a_seeded_phone_was_planted_in_events(seeded_db, request, monkeypatch):
    """`fresh_db` calls reset_database(), which scans first. A leak must stop the reset and
    name the tests that ran since the last scan. seed.run is replaced, so nothing is wiped."""
    from app import seed

    wiped = []
    monkeypatch.setattr(seed, "run", lambda reset=False: wiped.append(reset))
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        phone = conn.execute("select phone_norm from candidates where phone_norm is not null limit 1").fetchone()[0]
        conn.execute(
            "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) "
            "values ('silico', 'planted', 'pytest', '{}', jsonb_build_object('ref', %s::text))",
            (phone,),
        )
    conftest.RAN_SINCE_SCAN[:] = ["tests/test_a.py::test_one", "tests/test_b.py::test_two"]
    try:
        with pytest.raises(pytest.fail.Exception) as refused:
            conftest.reset_database(current_test=request.node.nodeid)
        message = str(refused.value)
        assert "tests/test_a.py::test_one" in message and "tests/test_b.py::test_two" in message
        assert phone in message  # the hit is named too
        assert wiped == [], "the reset must not run when the scan found a leak"
    finally:
        with psycopg.connect(admin_dsn(), autocommit=True) as conn:
            conn.execute("delete from events where event_name = 'planted'")
        conftest.RAN_SINCE_SCAN.clear()


def test_reset_runs_when_the_scan_is_clean(seeded_db, request, monkeypatch):
    from app import seed

    wiped = []
    monkeypatch.setattr(seed, "run", lambda reset=False: wiped.append(reset))
    conftest.reset_database(current_test=request.node.nodeid)
    assert wiped == [True]


# Row 14 (SPEC-14 AC-14-10, T-6): every event type is produced by some test, and every payload was scanned -----------

# Event names no test path produces, each with its reason (shown at PROOF). C-14-009 fills it; empty until then.
UNREACHABLE: dict[str, str] = {}


def test_every_allowed_event_was_produced(seeded_db, request):
    """Runs last (test_zz_*). conftest.SEEN_EVENTS collects the event names of every scan, before each reset wipes them,
    and every scan also checked their payloads for PII. Only meaningful on a full run: a partial run is skipped."""
    from pathlib import Path

    from app.core.events import ALLOWED

    files = {Path(str(item.fspath)).name for item in request.session.items}
    every = {p.name for p in Path(__file__).parent.glob("test_*.py")}
    if files != every:
        pytest.skip(f"partial run ({len(files)} of {len(every)} test files): event coverage needs the full suite")
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        conftest.SEEN_EVENTS.update(n for (n,) in conn.execute("select distinct event_name from events"))
    assert set(UNREACHABLE) <= set(ALLOWED), set(UNREACHABLE) - set(ALLOWED)
    missing = sorted(set(ALLOWED) - conftest.SEEN_EVENTS - set(UNREACHABLE))
    assert missing == [], f"event types no test produced (add a path, or list them in UNREACHABLE with a reason): {missing}"
    for name in ("candidate_erased", "candidate_erase_refused", "retention_sweep"):
        assert name in ALLOWED, f"{name} is not in the emit() allowlist"



# Row 16 (SPEC-16 FR-16-16; AC-16-15): new events on the allowlist, and the tricky CVs' values in the scan ---------------

ROW16_EVENTS = {
    "ai_screening_switched": {"enabled": False},
    "screening_retry_requested": {"run_id": str(uuid.uuid4())},
    "screening_retried": {"run_id": str(uuid.uuid4()), "candidates": 2},
    "sim_fault_set": {"kind": "timeout", "count": 3},
}


@pytest.mark.parametrize("name", sorted(ROW16_EVENTS))
def test_no_pii_row16_events_are_on_the_allowlist(name):
    from app.core.events import check_event

    check_event(name, "pytest", ROW16_EVENTS[name])
    with pytest.raises(ValueError):
        check_event(name, "pytest", {**ROW16_EVENTS[name], "email": "test.planted@example.vn"})


@pytest.mark.parametrize("name, props", [
    ("screening_refused", {"requisition_id": str(uuid.uuid4()), "code": "ai_paused"}),
    ("screening_not_screened", {"run_id": str(uuid.uuid4()), "candidate_id": str(uuid.uuid4()), "reason": "ai_paused"}),
    ("scoring_run_halted", {"run_id": str(uuid.uuid4()), "reason": "ai_paused"}),
])
def test_no_pii_ai_paused_is_an_allowed_code(name, props):
    from app.core.events import check_event

    check_event(name, "pytest", props)


@pytest.mark.parametrize("props", [{"kind": "meteor", "count": 3}, {"kind": "timeout", "count": "Jane Fakeinject"},
                                   {"enabled": "yes"}])
def test_no_pii_row16_bad_values_are_refused(props):
    from app.core.events import check_event

    name = "ai_screening_switched" if "enabled" in props else "sim_fault_set"
    check_event(name, "pytest", ROW16_EVENTS[name])  # the event is known (else any ValueError below would mean nothing)
    with pytest.raises(ValueError):
        check_event(name, "pytest", props)


def test_no_pii_scanner_catches_a_tricky_cv_value(seeded_db):
    if not pii_scan.TRICKY_CSV.exists():
        pytest.fail("fixtures/demo/tricky_cvs.csv does not exist yet (C-16-007)", pytrace=False)
    values = pii_scan.tricky_sample_pii()
    disguised = [v for v in values if "[at]" in v]
    assert disguised, "the disguised email is one of the values"
    with psycopg.connect(admin_dsn()) as conn:  # rolled back at the end
        for planted in (disguised[0], min(v for v in values if "@example.vn" in v)):
            with conn.transaction(force_rollback=True):
                conn.execute(
                    "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) "
                    "values ('silico', 'planted', 'pytest', '{}', jsonb_build_object('ref', %s::text))", (planted,))
                assert pii_scan.find_pii(conn) != [], f"scanner missed a planted tricky value {planted!r}"
