"""C-15-001 (built by C-15-002 and C-15-004): the spend ledger (SPEC-15 FR-15-13, 14, 16, 17, 18; AC-15-12 (DB race),
13, 14, 16, 17, 18, 37; change log A11: reservations are per-tenant rows under RLS, the cap is one shared ledger row).

The contract these tests pin (conftest "AI screening (row 15)"): app.core.spend functions take the worker's connection
and never commit; the caller's transaction does. scoring_ledger (id = 1: spent_usd, reserved_usd; no new hold above spent + reserved
9.99, FIX-19) and scoring_reservations (id, worst_usd, status open | settled | released | swept, actual_usd, created_at,
closed_at) are granted to pragmati_worker only (reservations carry tenant RLS, A11; the ledger row has none). The end-to-end halves of AC-15-12, 13, 16 and 17 (through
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


def as_worker(fn, tenant: str = "silico"):
    """Run fn(conn) in one committed transaction on a new worker connection, in the system context of one tenant (as the
    worker does: reservations are that tenant's rows; the ledger row is shared)."""
    from app.worker import set_system_context

    with psycopg.connect(worker_dsn()) as conn:
        with conn.transaction():
            set_system_context(conn, tenant)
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


def test_spend_ledger_then_reservation_breaks_the_lock_order(books):
    """Lock ranks (Hoang, C-15-004 STOP): scoring reservation (9) before scoring ledger (10). A transaction that reserved
    (the ledger row) and then settles another reservation is refused before it locks."""
    from app.core.locks import LockOrderViolation

    s = spend()
    held = as_worker(lambda c: s.reserve(c, D("0.001")))
    with pytest.raises(LockOrderViolation, match="scoring reservation row asked for after a scoring ledger row"):
        as_worker(lambda c: (s.reserve(c, D("0.001")), s.settle(c, held, D("0.001"))))
    assert ledger(books) == (D("0"), D("0.001")), "the refused transaction rolled back; the first hold is untouched"


# AC-15-14 -------------------------------------------------------------------------------------------------------------


def plant(books, tenant: str, age: str, worst: str = "0.003") -> str:
    """An open reservation of a tenant, created age ago, with its amount added to the ledger (as reserve() would)."""
    rid = books.execute("insert into scoring_reservations (tenant_id, worst_usd, status, created_at) "
                        "values (%s, %s, 'open', clock_timestamp() - %s::interval) returning id", (tenant, worst, age)).fetchone()[0]
    books.execute("update scoring_ledger set reserved_usd = reserved_usd + %s where id = 1", (worst,))
    return str(rid)


def test_spend_sweep_releases_reservations_older_than_10_minutes(books):
    s = spend()
    old, recent = plant(books, "silico", "11 minutes"), plant(books, "silico", "9 minutes")
    assert as_worker(s.sweep, "silico") == 1
    status = {str(k): v for k, v in books.execute("select id, status from scoring_reservations where id in (%s, %s)", (old, recent))}
    assert status == {old: "swept", recent: "open"}
    assert ledger(books) == (D("0.003"), D("0.003")), "the swept one counts as spent (FIX-07); the recent one stays reserved"
    swept = events_named(books, "scoring_reservation_swept", reservation_id=old)
    assert len(swept) == 1 and swept[0]["age_sec"] >= 660 and D(str(swept[0]["worst_usd"])) == D("0.003")
    assert as_worker(lambda c: s.settle(c, old, D("0.001"))) is False, "a swept reservation can't be settled"


# Change log A11 (AC-15-37): one shared cap, per-tenant reservations -----------------------------------------------------


def test_spend_cap_is_shared_across_tenants(books):
    """Carbon Bank's spend counts against Silico's next reservation: one ledger row, one cap."""
    s = spend()
    set_spent(books, "4.98")
    cb = as_worker(lambda c: s.reserve(c, D("0.015")), "carbon_bank")
    assert cb is not None
    assert as_worker(lambda c: s.reserve(c, D("0.01")), "silico") is None, "0.015 reserved by Carbon Bank leaves 0.005"
    as_worker(lambda c: s.settle(c, cb, D("0.012")), "carbon_bank")
    assert ledger(books) == (D("4.992"), D("0"))
    assert as_worker(lambda c: s.reserve(c, D("0.01")), "silico") is None, "Carbon Bank's spend still counts"
    assert as_worker(lambda c: s.reserve(c, D("0.008")), "silico") is not None


def test_spend_a_tenant_session_sees_only_its_reservations(books):
    s = spend()
    cb = as_worker(lambda c: s.reserve(c, D("0.001")), "carbon_bank")
    si = as_worker(lambda c: s.reserve(c, D("0.001")), "silico")
    seen = {t: as_worker(lambda c: [str(r[0]) for r in c.execute("select id from scoring_reservations")], t)
            for t in ("carbon_bank", "silico")}
    assert seen == {"carbon_bank": [str(cb)], "silico": [str(si)]}
    assert as_worker(lambda c: s.release(c, cb), "silico") is False, "another tenant's reservation can't be touched"
    assert as_worker(lambda c: s.release(c, cb), "carbon_bank") is True


def test_spend_sweep_reclaims_every_tenants_stale_reservations(books):
    """The worker's sweep runs the per-tenant loop of run_once (set_system_context, then the step) over every tenant,
    so each stale reservation is reclaimed and its event lands in its own tenant."""
    from app import worker

    old = {t: plant(books, t, "11 minutes") for t in ("carbon_bank", "silico")}
    recent = plant(books, "carbon_bank", "1 minute")
    if not hasattr(worker, "sweep_once"):
        pytest.fail("app.worker.sweep_once does not exist yet (built by C-15-004)", pytrace=False)
    assert worker.sweep_once() == 2
    tenants = {r[1]: r[0] for r in books.execute(
        "select tenant_id, properties->>'reservation_id' from events where event_name = 'scoring_reservation_swept'")}
    assert tenants == {old["carbon_bank"]: "carbon_bank", old["silico"]: "silico"}
    assert ledger(books) == (D("0.006"), D("0.003")), "both swept count as spent (FIX-07); only the recent one is still held"
    assert books.execute("select status from scoring_reservations where id = %s", (recent,)).fetchone()[0] == "open"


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


# The sweep must never stop the outbox (Opus review of the lifted ceiling) ------------------------------------------------


def test_spend_sweep_reclaims_a_reservation_older_than_the_events_age_bound(books):
    """age_sec is an event count (0..1,000,000 s = 11.6 days): a worker killed mid-call and stopped for two weeks must still
    sweep, not roll back on every loop."""
    old = plant(books, "silico", "12 days")
    assert as_worker(spend().sweep, "silico") == 1
    assert books.execute("select status from scoring_reservations where id = %s", (old,)).fetchone()[0] == "swept"
    assert events_named(books, "scoring_reservation_swept", reservation_id=old)[0]["age_sec"] == 1_000_000


def test_spend_sweep_with_nothing_stale_writes_nothing(books):
    """It runs every loop for every tenant: an empty pass must not take a transaction id (a WAL write and flush each time)."""
    plant(books, "silico", "1 minute")
    swept, xid = as_worker(lambda c: (spend().sweep(c), c.execute("select pg_current_xact_id_if_assigned()").fetchone()[0]))
    assert (swept, xid) == (0, None)


class Noted:
    """An outbox handler for this test only: records the tenant of every row it is given."""

    def __init__(self):
        self.tenants = []

    def run_job(self, conn, payload):
        self.tenants.append(conn.execute("select current_setting('app.tenant_id')").fetchone()[0])

    def on_dead(self, conn, payload):
        pass


def test_a_failing_sweep_does_not_stop_the_outbox_or_the_other_tenants(books, monkeypatch, capsys):
    """One tenant's sweep raising (a ledger check, a grant, a bad value) must not skip that tenant's outbox row or any later
    tenant's: the loop logs it (class and tenant, nothing else) and goes on."""
    from app import worker
    from app.core import outbox

    s = spend()
    for tenant in ("carbon_bank", "silico"):
        as_worker(lambda c: outbox.enqueue(c, "sweep.test", f"sweep-test-{tenant}", {}), tenant)
    real = s.sweep

    def sweep_that_fails_for_the_first_tenant(conn):
        if conn.execute("select current_setting('app.tenant_id')").fetchone()[0] == "carbon_bank":
            raise RuntimeError("planted")
        return real(conn)

    monkeypatch.setattr(s, "sweep", sweep_that_fails_for_the_first_tenant)
    handler = Noted()
    assert worker.run_once({"sweep.test": handler}) == 2
    assert sorted(handler.tenants) == ["carbon_bank", "silico"]
    out = capsys.readouterr().out
    assert "sweep failed for carbon_bank (RuntimeError)" in out and "planted" not in out


def test_sweep_once_goes_on_to_the_next_tenant_after_one_fails(books, monkeypatch):
    from app import worker

    s = spend()
    plant(books, "silico", "11 minutes")
    real = s.sweep

    def sweep_that_fails_for_the_first_tenant(conn):
        if conn.execute("select current_setting('app.tenant_id')").fetchone()[0] == "carbon_bank":
            raise RuntimeError("planted")
        return real(conn)

    monkeypatch.setattr(s, "sweep", sweep_that_fails_for_the_first_tenant)
    assert worker.sweep_once() == 1
