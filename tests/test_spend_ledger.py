"""C-15-001 (built by C-15-002 and C-15-004): the spend ledger (SPEC-15 FR-15-13, 14, 16, 17, 18; AC-15-12 (DB race),
13, 14, 16, 17, 18; change log A11: reservations carry a tenant, the cap stays global).

The contract these tests pin (conftest "AI screening (row 15)"): app.core.spend functions take the worker's connection
and never commit; the caller's transaction does. scoring_ledger (id = 1: spent_usd, reserved_usd, check spent + reserved
<= 9.99) and scoring_reservations (id, worst_usd, status open | settled | released | swept, actual_usd, created_at,
closed_at) have no RLS and are granted to pragmati_worker only. The end-to-end halves of AC-15-12, 13, 16 and 17 (through
the worker and the fake endpoint) are in test_screening_worker.py.

Name keywords for `pytest -k`: spend, race.
"""

import threading
import time
from decimal import Decimal

import psycopg
import pytest

from conftest import admin_dsn, events_named, ledger, need, set_spent, worker_dsn

D = Decimal


def spend():
    return need("app.core.spend", "C-15-004")


@pytest.fixture
def books(fresh_db):
    """A fresh ledger; yields an autocommit admin connection to read it."""
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        set_spent(admin, "0")
        yield admin


def as_worker(fn):
    """Run fn(conn) in one committed transaction on a new worker connection, with the system context of one tenant (the
    sweep writes an event)."""
    from app.worker import set_system_context

    with psycopg.connect(worker_dsn()) as conn:
        with conn.transaction():
            set_system_context(conn, "silico")
            return fn(conn)


# AC-15-18 and the worst case ------------------------------------------------------------------------------------------


def test_spend_cap_env_can_only_lower_it(monkeypatch, capsys):
    s = spend()
    assert s.HARD_CAP_USD == D("5.00")
    monkeypatch.delenv("SCORING_CAP_USD", raising=False)
    assert s.cap() == D("5.00")
    monkeypatch.setenv("SCORING_CAP_USD", "1.00")
    assert s.cap() == D("1.00")
    monkeypatch.setenv("SCORING_CAP_USD", "50")
    capsys.readouterr()
    assert s.cap() == D("5.00")
    assert "SCORING_CAP_USD" in capsys.readouterr().out, "an ignored env cap is logged"
    monkeypatch.setenv("SCORING_CAP_USD", "abc")
    with pytest.raises(ValueError):
        s.cap()


def test_spend_worst_is_bytes_times_prompt_price_plus_2000_completion_tokens():
    s = spend()
    assert s.worst(1000, D("0.0000001"), D("0.0000005")) == D("0.0011")
    assert s.worst(9000, D("0.0000001"), D("0.0000005")) == D("0.0019")
    assert s.worst(5000, D(0), D(0)) == D(0), "the stand-in's worst case is 0"


# reserve, settle, release ---------------------------------------------------------------------------------------------


def test_spend_reserve_fits_under_the_cap_or_returns_none(books):
    s = spend()
    set_spent(books, "4.99")
    assert as_worker(lambda c: s.reserve(c, D("0.02"))) is None
    assert ledger(books) == (D("4.99"), D("0"))
    rid = as_worker(lambda c: s.reserve(c, D("0.01")))
    assert rid is not None and ledger(books) == (D("4.99"), D("0.01"))
    assert books.execute("select status, worst_usd, tenant_id from scoring_reservations where id = %s",
                         (rid,)).fetchone() == ("open", D("0.01"), "silico"), "the reservation carries the worker's tenant (A11)"


def test_spend_settle_counts_the_actual_and_frees_the_reservation(books):
    s = spend()
    rid = as_worker(lambda c: s.reserve(c, D("0.004")))
    assert as_worker(lambda c: s.settle(c, rid, D("0.0017"))) is True
    assert ledger(books) == (D("0.0017"), D("0"))
    assert books.execute("select status, actual_usd from scoring_reservations where id = %s", (rid,)).fetchone() == ("settled", D("0.0017"))


def test_spend_no_usage_counts_the_whole_reservation(books):
    """AC-15-17: no usable usage → actual = worst (fail closed)."""
    s = spend()
    rid = as_worker(lambda c: s.reserve(c, D("0.004")))
    as_worker(lambda c: s.settle(c, rid, None))
    assert ledger(books) == (D("0.004"), D("0"))


def test_spend_overrun_counts_the_full_actual_and_then_refuses(books):
    """AC-15-16: actual above the reservation is counted in full; with the ledger then at the cap, nothing fits."""
    s = spend()
    set_spent(books, "4.995")
    rid = as_worker(lambda c: s.reserve(c, D("0.004")))
    as_worker(lambda c: s.settle(c, rid, D("0.02")))
    assert ledger(books) == (D("5.015"), D("0")), "the ledger may sit above the cap after one overrun"
    assert as_worker(lambda c: s.reserve(c, D("0.000001"))) is None


def test_spend_release_puts_the_reservation_back(books):
    """AC-15-13 (DB half): release() leaves reserved_usd at its start value. Each failure mode: test_screening_worker.py."""
    s = spend()
    start = ledger(books)
    rid = as_worker(lambda c: s.reserve(c, D("0.004")))
    assert as_worker(lambda c: s.release(c, rid)) is True
    assert ledger(books) == start
    assert books.execute("select status from scoring_reservations where id = %s", (rid,)).fetchone()[0] == "released"


def test_spend_settle_and_release_apply_once(books):
    s = spend()
    rid = as_worker(lambda c: s.reserve(c, D("0.004")))
    assert as_worker(lambda c: s.settle(c, rid, D("0.001"))) is True
    assert as_worker(lambda c: s.release(c, rid)) is False, "a settled reservation can't be released"
    assert as_worker(lambda c: s.settle(c, rid, D("0.001"))) is False, "nor settled twice"
    assert ledger(books) == (D("0.001"), D("0"))


def test_spend_ledger_check_is_the_absolute_ceiling(books):
    with pytest.raises(psycopg.errors.CheckViolation):
        set_spent(books, "9.99", "0.01")


# AC-15-14 -------------------------------------------------------------------------------------------------------------


def test_spend_sweep_releases_reservations_older_than_10_minutes(books):
    s = spend()
    old, recent = (books.execute(
        "insert into scoring_reservations (tenant_id, worst_usd, status, created_at) "
        "values (%s, 0.003, 'open', clock_timestamp() - %s) returning id", (tenant, age)).fetchone()[0]
        for tenant, age in (("carbon_bank", "11 minutes"), ("silico", "9 minutes")))
    set_spent(books, "0", "0.006")
    assert as_worker(s.sweep) == 1
    status = dict(books.execute("select id, status from scoring_reservations where id in (%s, %s)", (old, recent)))
    assert status == {old: "swept", recent: "open"}
    assert ledger(books) == (D("0"), D("0.003"))
    swept = events_named(books, "scoring_reservation_swept", reservation_id=str(old))
    assert len(swept) == 1 and swept[0]["age_sec"] >= 660 and D(str(swept[0]["worst_usd"])) == D("0.003")
    tenant = books.execute("select tenant_id from events where event_name = 'scoring_reservation_swept' "
                           "and properties->>'reservation_id' = %s", (str(old),)).fetchone()[0]
    assert tenant == "carbon_bank", "the event lands in the reservation's tenant, whichever tenant the worker was on"
    assert as_worker(lambda c: s.settle(c, old, D("0.001"))) is False, "a swept reservation can't be settled"


# AC-15-12 (the ADR done test, database half) --------------------------------------------------------------------------


def test_spend_race_two_reservations_room_for_one(books):
    """Two worker connections reserve at once with room for one: the second waits on the first (shown with
    pg_blocking_pids), then gets nothing; the ledger never passes the cap."""
    s = spend()
    set_spent(books, "4.985")  # room for 0.015: one reservation of 0.01, not two
    from app.worker import set_system_context

    first = psycopg.connect(worker_dsn())
    outcome: dict = {}

    def second():
        with psycopg.connect(worker_dsn()) as conn:
            outcome["pid"] = conn.info.backend_pid
            with conn.transaction():
                set_system_context(conn, "silico")
                outcome["id"] = s.reserve(conn, D("0.01"))

    try:
        with first.transaction():
            set_system_context(first, "silico")
            assert s.reserve(first, D("0.01")) is not None
            thread = threading.Thread(target=second)
            thread.start()
            waited_on = []
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not waited_on:
                if "pid" in outcome:
                    waited_on = books.execute("select pg_blocking_pids(%s)", (outcome["pid"],)).fetchone()[0]
                time.sleep(0.05)
            assert first.info.backend_pid in waited_on, "the second reservation must wait on the first's ledger row"
        thread.join(timeout=5)
    finally:
        first.close()
    assert outcome.get("id", "not run") is None, "the second reservation must find no room once the first committed"
    spent, reserved = ledger(books)
    assert spent + reserved <= D("5.00") and reserved == D("0.01")
