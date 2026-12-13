"""C-22-001: guarded live AI on the hosted demo (SPEC-22; AC-22-01 … 10 and 14, the parts a test can reach).

The contract these tests pin (built by C-22-002 … 006):
- app.adapters.scoring.check_mode(worker: bool = False) -> "standin" | "sim" | "live". Prod (DEPLOY_ENV=prod) with
  AI_SCORING_LIVE unset or 0: no key and no caps needed; a key left in the env is unused, and the gate prints one line
  naming OPENROUTER_API_KEY (never its value). With AI_SCORING_LIVE=1: SCORING_CAP_USD and SCORING_DAILY_CAP_USD must
  be set (in prod explicitly), > 0, total <= 5.00, daily <= total; worker=True also needs OPENROUTER_API_KEY, not a
  placeholder. A refusal raises RuntimeError naming the variable, never a value. The SIM_AND_LIVE refusal is gone.
- app.adapters.scoring.fallback() -> SimScorer; for_run(model_code, in_fallback) -> the scorer a run is scored with.
- OpenRouterScorer(url, api_key=None): build() works (the app plans a live run with no key); send() refuses, no request.
- app.core.spend.daily_cap(): SCORING_DAILY_CAP_USD, else cap(). scoring_ledger.day_ict (ICT date), day_usd;
  scoring_reservations.day_ict; reserve() checks both caps in one conditional UPDATE and rolls the day.
- seed.run(reset=True) keeps the ledger: spent + reserved -> spent, reserved 0, day_ict and day_usd kept.
- screening_runs.live_failed_cvs (uuid[]), fallback_at. 3 DIFFERENT CVs in a row with a provider-level failure (timeout,
  5xx; never malformed) on a live run -> fallback_at, scoring_fallback_engaged {run_id, failures, code}; every try left in
  the run is scored by fallback(). A success empties the streak. A CV that uses its 3 tries still ends failed (as today).
- scoring_cap_reached gains cap (daily | total); cap_reached rows are retried by Retry.
- Pages: data-banner="ai-cap" (no amounts) when live and a cap has no room left; data-fallback on a fallback card;
  data-run-fallback on the run page; the spend pill carries data-day-usd and data-day-cap-usd; the confirm panel's
  data-remaining-usd is the smaller of what is left today and in total.
The fake endpoint and the test sims share one URL: a request's model tells them apart (sim-v1 = the fallback).

Name keywords for `pytest -k`: start, key, switch_back, daily, reset, cap, fallback, pause, prerun, label, pill.
"""

import html
import json
import re
import threading
import time
from decimal import Decimal

import psycopg
import pytest

from conftest import (FAKE_KEY, PINNED_MODEL, SIM_FAKE, FakeOpenRouter, admin_dsn, clear_faults, events_named, fake_scorer,
                      ledger, login, need, pinned_body_problems, retry_run, run_page, run_results, run_with, run_worker,
                      screen, set_fault, set_spent, switch_ai, worker_dsn)
from test_deploy_prod import strong
from test_standin_scorer import worker_output

D = Decimal
TODAY = "(now() at time zone 'Asia/Ho_Chi_Minh')::date"
LIVE_ENV = ("AI_SCORING", "AI_SCORING_LIVE", "OPENROUTER_API_KEY", "DEPLOY_ENV", "SCORING_CAP_USD", "SCORING_DAILY_CAP_USD")


def scoring():
    return need("app.adapters.scoring", "C-22-002")


def spend():
    return need("app.core.spend", "C-22-003")


def admin():
    return psycopg.connect(admin_dsn(), autocommit=True)


def env(monkeypatch, **values):
    for key in LIVE_ENV:
        monkeypatch.delenv(key, raising=False)
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def prod(monkeypatch, **values):
    for name, value in strong().items():
        monkeypatch.setenv(name, value)
    env(monkeypatch, DEPLOY_ENV="prod", AI_SCORING="sim", **values)


LIVE_OK = {"AI_SCORING_LIVE": "1", "SCORING_CAP_USD": "3.00", "SCORING_DAILY_CAP_USD": "0.50"}


# AC-22-01: the start rule ---------------------------------------------------------------------------------------------


def test_start_prod_sim_needs_no_key_and_no_caps(monkeypatch):
    prod(monkeypatch, AI_SCORING_LIVE="0")
    assert scoring().check_mode() == "sim"
    assert scoring().check_mode(worker=True) == "sim"


@pytest.mark.parametrize("missing, changes", [
    ("SCORING_CAP_USD", {"SCORING_CAP_USD": None}),
    ("SCORING_DAILY_CAP_USD", {"SCORING_DAILY_CAP_USD": None}),
    ("SCORING_DAILY_CAP_USD", {"SCORING_DAILY_CAP_USD": "4.00"}),   # daily above total
    ("SCORING_CAP_USD", {"SCORING_CAP_USD": "6.00"}),               # total above the $5.00 hard cap
    ("SCORING_CAP_USD", {"SCORING_CAP_USD": "0"}),
], ids=["no_total", "no_daily", "daily_over_total", "total_over_hard_cap", "total_zero"])
def test_start_prod_live_refuses_without_good_caps(monkeypatch, missing, changes):
    values = {**LIVE_OK, "OPENROUTER_API_KEY": FAKE_KEY, **changes}
    prod(monkeypatch, **{k: v for k, v in values.items() if v is not None})
    for worker in (False, True):
        with pytest.raises(RuntimeError, match=missing) as refused:
            scoring().check_mode(worker=worker)
        assert FAKE_KEY not in str(refused.value)


@pytest.mark.parametrize("key", [None, "", "dummy", "change-me", "placeholder-openrouter-key"], ids=["absent", "empty", "dummy", "change_me", "placeholder"])
def test_start_prod_live_worker_refuses_without_a_real_key(monkeypatch, key):
    prod(monkeypatch, **LIVE_OK, **({} if key is None else {"OPENROUTER_API_KEY": key}))
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY") as refused:
        scoring().check_mode(worker=True)
    assert not key or key not in str(refused.value)
    assert scoring().check_mode() == "live", "the app never needs the key"


def test_start_prod_live_with_caps_and_key_starts(monkeypatch):
    prod(monkeypatch, **LIVE_OK, OPENROUTER_API_KEY=FAKE_KEY)
    assert scoring().check_mode() == "live"
    assert scoring().check_mode(worker=True) == "live"
    assert spend().cap() == D("3.00") and spend().daily_cap() == D("0.50")


def test_start_prod_live_worker_process_refuses_and_names_the_variable(fresh_db):
    code, out = worker_output({**strong(), "DEPLOY_ENV": "prod", "AI_SCORING": "sim", "AI_SCORING_LIVE": "1",
                               "OPENROUTER_API_KEY": FAKE_KEY, "SCORING_CAP_USD": "3.00"}, drop=("SCORING_DAILY_CAP_USD",))
    assert code == 2, f"exit {code}: {out[-300:]}"
    assert "refusing to start" in out and "SCORING_DAILY_CAP_USD" in out
    assert FAKE_KEY not in out


def test_start_dev_live_daily_cap_defaults_to_the_total(monkeypatch):
    env(monkeypatch, AI_SCORING_LIVE="1", OPENROUTER_API_KEY=FAKE_KEY)
    assert scoring().check_mode(worker=True) == "live"
    assert spend().daily_cap() == spend().cap() == D("5.00")


def test_start_sim_and_live_together_is_live_with_the_sim_fallback(monkeypatch):
    env(monkeypatch, AI_SCORING="sim", AI_SCORING_LIVE="1", OPENROUTER_API_KEY=FAKE_KEY)
    assert scoring().check_mode(worker=True) == "live"
    assert type(scoring().fallback()).__name__ == "SimScorer"


# AC-22-02 (unit part): the app plans a live run without a key -------------------------------------------------------


def test_key_app_scorer_builds_without_a_key_and_never_sends(openrouter):
    from app.adapters.scoring.openrouter import OpenRouterScorer

    keyless = OpenRouterScorer(url=SIM_FAKE, api_key=None)
    body = keyless.build("Summary: Go developer.", ["Go"])
    assert json.loads(body)["model"] == PINNED_MODEL
    with pytest.raises(Exception):
        keyless.send(body)
    assert openrouter.count() == 0, "no request without a key"


# AC-22-14 (unit part): switching back is an env change ----------------------------------------------------------------


def test_switch_back_prod_flag_off_with_the_key_left_in_is_sim(monkeypatch, capsys):
    prod(monkeypatch, AI_SCORING_LIVE="0", OPENROUTER_API_KEY=FAKE_KEY)
    capsys.readouterr()
    assert scoring().check_mode(worker=True) == "sim"
    out = capsys.readouterr().out
    assert "OPENROUTER_API_KEY" in out and "unused" in out and FAKE_KEY not in out
    assert type(scoring().select()).__name__ == "SimScorer"


# AC-22-03: the daily cap in the ledger --------------------------------------------------------------------------------


@pytest.fixture
def books(fresh_db, monkeypatch):
    monkeypatch.setenv("SCORING_CAP_USD", "3.00")
    monkeypatch.setenv("SCORING_DAILY_CAP_USD", "0.50")
    with admin() as a:
        set_spent(a, "0")
        set_day(a, "0")
        yield a


def set_day(a, day_usd: str, days_ago: int = 0) -> None:
    a.execute(f"update scoring_ledger set day_usd = %s, day_ict = {TODAY} - %s where id = 1", (day_usd, days_ago))


def day_row(a) -> tuple:
    return a.execute(f"select day_ict = {TODAY}, day_usd from scoring_ledger where id = 1").fetchone()


def as_worker(fn, tenant: str = "silico"):
    from app.worker import set_system_context

    with psycopg.connect(worker_dsn()) as conn:
        with conn.transaction():
            set_system_context(conn, tenant)
            return fn(conn)


def test_daily_cap_refuses_a_reservation_past_it(books):
    s = spend()
    set_day(books, "0.495")
    assert as_worker(lambda c: s.reserve(c, D("0.01"))) is None
    assert day_row(books) == (True, D("0.495"))
    assert as_worker(lambda c: s.reserve(c, D("0.005"))) is not None
    assert day_row(books) == (True, D("0.500"))


def test_daily_cap_rolls_over_at_midnight_ict(books):
    s = spend()
    set_day(books, "0.50", days_ago=1)
    assert as_worker(lambda c: s.reserve(c, D("0.01"))) is not None
    assert day_row(books) == (True, D("0.01"))


def test_daily_settle_and_release_adjust_today_only(books):
    s = spend()
    rid = as_worker(lambda c: s.reserve(c, D("0.02")))
    as_worker(lambda c: s.settle(c, rid, D("0.005")))
    assert day_row(books) == (True, D("0.005"))
    rid = as_worker(lambda c: s.reserve(c, D("0.02")))
    as_worker(lambda c: s.release(c, rid))
    assert day_row(books) == (True, D("0.005"))
    rid = as_worker(lambda c: s.reserve(c, D("0.02")))   # made "yesterday": settling it leaves today's figure alone
    books.execute(f"update scoring_reservations set day_ict = {TODAY} - 1 where id = %s", (rid,))
    as_worker(lambda c: s.settle(c, rid, D("0.001")))
    spent, reserved = ledger(books)
    assert day_row(books) == (True, D("0.025")) and spent == D("0.006") and reserved == 0


def test_daily_race_two_reservations_room_for_one(books):
    s = spend()
    set_day(books, "0.485")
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
    assert outcome.get("id", "not run") is None
    assert day_row(books) == (True, D("0.495"))


def test_daily_total_cap_still_holds(books):
    s = spend()
    set_spent(books, "2.995")
    assert as_worker(lambda c: s.reserve(c, D("0.01"))) is None, "the $3.00 total refuses even with room today"


# AC-22-04: the ledger survives seed --reset ---------------------------------------------------------------------------


def test_reset_keeps_the_ledger(fresh_db):
    from app import seed

    with admin() as a:
        set_spent(a, "1.23", "0.02")
        set_day(a, "0.40")
    try:
        seed.run(reset=True)
        with admin() as a:
            assert ledger(a) == (D("1.25"), D("0")), "open holds come back as spent (fail closed)"
            assert day_row(a) == (True, D("0.40"))
    finally:
        with admin() as a:
            set_spent(a, "0")
            set_day(a, "0")


# AC-22-05: over a cap = paused ----------------------------------------------------------------------------------------


@pytest.fixture
def live_fb(monkeypatch, fresh_db, sims_server):
    """Live scoring against the fake endpoint, the fallback against the test sims (the same URL: told apart by model)."""
    sim_module = need("app.adapters.scoring.sim", "C-16-003")
    s = scoring()
    clear_faults()
    fake = FakeOpenRouter()
    fake.mode("ok")
    live_scorer = fake_scorer(timeout=1.0)
    monkeypatch.setattr(s, "select", lambda: live_scorer)
    monkeypatch.setattr(s, "fallback", lambda: sim_module.SimScorer(url=SIM_FAKE))
    monkeypatch.setenv("AI_SCORING_LIVE", "1")
    yield fake
    problems = [p for body in live_bodies(fake) for p in pinned_body_problems(body)]
    clear_faults()
    fake.mode("ok")
    assert problems == [], f"live request bodies not pinned: {problems[:3]}"


def model_of(body: str) -> str:
    try:
        return json.loads(body).get("model", "")
    except ValueError:
        return ""


def live_bodies(fake) -> list[str]:
    return [b for b in fake.raw() if model_of(b) != "sim-v1"]


def sim_bodies(fake) -> list[str]:
    return [b for b in fake.raw() if model_of(b) == "sim-v1"]


def test_cap_daily_pauses_with_a_banner_and_retries_later(client, live_fb, monkeypatch):
    monkeypatch.setenv("SCORING_DAILY_CAP_USD", "0.50")
    with admin() as a:
        set_spent(a, "0")
        set_day(a, "0.50")
    rid, run_id, ids = run_with(client, 1)
    run_worker(skip_backoff=True)
    assert live_fb.count() == 0, "nothing is sent over a cap"
    with admin() as a:
        assert run_results(a, run_id)[ids[0]]["status"] == "cap_reached"
        assert [e["cap"] for e in events_named(a, "scoring_cap_reached", run_id=run_id)] == ["daily"]
    for persona in ("cb_recruiter", "silico_pod_a"):
        login(client, persona)
        page = client.get("/").text
        banner = re.search(r'data-banner="ai-cap"[^>]*>([^<]*)<', page)
        assert banner, f"{persona} must see the ai-cap banner"
        assert "$" not in banner.group(1), "no amounts in the banner (Silico FinOps rule)"
    with admin() as a:
        set_day(a, "0.50", days_ago=1)   # the day turned over
    login(client, "silico_pod_a")
    assert retry_run(client, rid, run_id).status_code == 303, "cap_reached rows are retryable"
    run_worker(skip_backoff=True)
    with admin() as a:
        assert run_results(a, run_id)[ids[0]]["status"] in ("scored", "insufficient_evidence")
    assert len(live_bodies(live_fb)) == 1


def test_cap_total_names_the_cap_and_no_banner_with_room(client, live_fb, monkeypatch):
    monkeypatch.setenv("SCORING_CAP_USD", "3.00")
    login(client, "silico_pod_a")
    assert 'data-banner="ai-cap"' not in client.get("/").text, "no banner while there is room"
    with admin() as a:
        set_spent(a, "3.00")
        set_day(a, "0")
    rid, run_id, ids = run_with(client, 1)
    run_worker(skip_backoff=True)
    with admin() as a:
        assert [e["cap"] for e in events_named(a, "scoring_cap_reached", run_id=run_id)] == ["total"]
        set_spent(a, "0")


# AC-22-06, 08: fallback after 3 different CVs fail at the provider in a row -------------------------------------------


def fallback_state(run_id: str) -> tuple:
    with admin() as a:
        row = a.execute("select fallback_at, coalesce(cardinality(live_failed_cvs), 0) from screening_runs where id = %s",
                        (run_id,)).fetchone()
        return row[0], row[1], events_named(a, "scoring_fallback_engaged", run_id=run_id)


def test_fallback_one_stubborn_cv_fails_as_today(client, live_fb):
    live_fb.mode("500")
    rid, run_id, ids = run_with(client, 1)
    run_worker(skip_backoff=True)
    with admin() as a:
        result = run_results(a, run_id)[ids[0]]
    fallback_at, streak, engaged = fallback_state(run_id)
    assert (result["status"], result["reason_code"]) == ("failed", "http_500")
    assert len(live_bodies(live_fb)) == 3 and sim_bodies(live_fb) == []
    assert fallback_at is None and engaged == [] and streak == 1, "one CV counts once, however many tries"


def test_fallback_three_different_cvs_in_a_row(client, live_fb):
    # Deterministic: one in-process worker claims the oldest due row (outbox order by created_at), so CV 1, 2, 3 each fail
    # once (the fault plan: exactly 3 answers of 500), the third trips the fallback, then all three retry on the simulator.
    rid, run_id, ids = run_with(client, 3)
    set_fault("http_500", 3)
    run_worker(skip_backoff=True)
    with admin() as a:
        results = run_results(a, run_id)
        finished = a.execute("select finished_at from screening_runs where id = %s", (run_id,)).fetchone()[0]
        paid_sim = a.execute("select count(*) from screening_results where run_id = %s and model_code = 'sim-v1' "
                             "and cost_usd > 0", (run_id,)).fetchone()[0]
    fallback_at, streak, engaged = fallback_state(run_id)
    assert fallback_at is not None and finished is not None
    assert len(engaged) == 1 and engaged[0]["failures"] == 3 and engaged[0]["code"] == "http_500"
    assert len(live_bodies(live_fb)) == 3 and len(sim_bodies(live_fb)) == 3
    assert {r["model_code"] for r in results.values()} == {"sim-v1"}, "no request with the live model after the switch"
    assert {r["status"] for r in results.values()} <= {"scored", "insufficient_evidence"} and paid_sim == 0
    with admin() as a:
        assert ledger(a) == (D("0"), D("0")), "500s are released and the simulator reserves nothing"


def test_fallback_fail_success_fail_does_not_switch(client, live_fb):
    from app import worker

    rid, run_id, ids = run_with(client, 3)
    live_fb.mode("500")
    assert worker.run_once() == 1          # CV A: a provider failure (streak 1), now waiting to retry
    live_fb.mode("ok")
    assert worker.run_once() == 1          # CV B: a usable live answer (streak emptied)
    live_fb.mode("500")
    run_worker(skip_backoff=True)          # CV C fails, and A goes on failing: 2 different CVs at most
    with admin() as a:
        results = run_results(a, run_id)
    fallback_at, streak, engaged = fallback_state(run_id)
    statuses = sorted((r["status"], r["model_code"]) for r in results.values())
    assert fallback_at is None and engaged == []
    assert sum(1 for st, m in statuses if st in ("scored", "insufficient_evidence") and m == PINNED_MODEL) == 1
    assert sum(1 for r in results.values() if (r["status"], r["reason_code"]) == ("failed", "http_500")) == 2
    assert sim_bodies(live_fb) == []


def test_fallback_malformed_answers_never_switch(client, live_fb):
    live_fb.mode("malformed")
    rid, run_id, ids = run_with(client, 3)
    run_worker(skip_backoff=True)
    with admin() as a:
        results = run_results(a, run_id)
    fallback_at, streak, engaged = fallback_state(run_id)
    assert fallback_at is None and engaged == [] and sim_bodies(live_fb) == []
    assert {(r["status"], r["reason_code"]) for r in results.values()} == {("failed", "malformed_output")}


def test_fallback_never_on_a_halt(client, live_fb):
    live_fb.mode("401")
    rid, run_id, ids = run_with(client, 3)
    run_worker(skip_backoff=True)
    with admin() as a:
        halted, fallback_at = a.execute("select halted_reason, fallback_at from screening_runs where id = %s", (run_id,)).fetchone()
    assert halted == "provider_auth" and fallback_at is None and sim_bodies(live_fb) == []


def test_pause_kill_switch_stops_a_fallback_run(client, live_fb):
    rid, run_id, ids = run_with(client, 2)
    with admin() as a:
        a.execute("update screening_runs set fallback_at = clock_timestamp() where id = %s", (run_id,))
    assert switch_ai(client, "silico_delivery_lead", False).status_code in (200, 303)
    try:
        run_worker(skip_backoff=True)
        with admin() as a:
            results = run_results(a, run_id)
        assert live_fb.count() == 0, "0 requests to either model"
        assert {(r["status"], r["reason_code"]) for r in results.values()} == {("not_screened", "ai_paused")}
    finally:
        switch_ai(client, "silico_delivery_lead", True)


# AC-22-10: pre-runs stay on the simulator -----------------------------------------------------------------------------


def test_prerun_demo_pack_runs_use_the_simulator_when_live(fresh_db, request, monkeypatch, sims_server):
    from conftest import reset_database
    from app import seed
    sim_module = need("app.adapters.scoring.sim", "C-16-003")
    s = scoring()

    def no_live():
        raise AssertionError("a pre-run must never use the live scorer")

    request.addfinalizer(lambda: reset_database(request.node.nodeid))
    monkeypatch.setenv("AI_SCORING_LIVE", "1")
    monkeypatch.setattr(s, "select", no_live)
    monkeypatch.setattr(s, "fallback", lambda: sim_module.SimScorer(url=SIM_FAKE))
    seed.load_demo_pack(start_runs=True)
    with admin() as a:
        models = {r[0] for r in a.execute("select model_code from screening_runs")}
    assert models == {"sim-v1"}


# AC-22-07: labels -------------------------------------------------------------------------------------------------------


def test_label_fallback_cards_and_run_banner(client, live_fb):
    rid, run_id, ids = run_with(client, 3)
    set_fault("http_500", 3)  # deterministic, as test_fallback_three_different_cvs_in_a_row
    run_worker(skip_backoff=True)
    page = html.unescape(run_page(client, rid, run_id).text)
    assert "data-run-fallback" in page
    assert page.count("data-fallback") == 3 and "Scored by fallback model" in page


def test_label_absent_on_a_normal_live_run(client, live_fb):
    rid, run_id, ids = run_with(client, 2)
    run_worker(skip_backoff=True)
    page = run_page(client, rid, run_id).text
    assert "data-run-fallback" not in page and "data-fallback" not in page


# AC-22-09: spend pill, Inspector and the confirm panel -----------------------------------------------------------------


def test_pill_shows_today_and_total(client, fresh_db, inspector, monkeypatch):
    monkeypatch.setenv("SCORING_CAP_USD", "3.00")
    monkeypatch.setenv("SCORING_DAILY_CAP_USD", "0.50")
    with admin() as a:
        set_spent(a, "1.20")
        set_day(a, "0.30")
    try:
        login(client, "cb_hr_exec")
        page = client.get("/").text
        for hook in ('data-day-usd="0.30"', 'data-day-cap-usd="0.50"', 'data-spent-usd="1.20"', 'data-cap-usd="3.00"'):
            assert hook in page, hook
    finally:
        with admin() as a:
            set_spent(a, "0")
            set_day(a, "0")


def test_pill_confirm_remaining_is_the_smaller_one(client, live_fb, monkeypatch):
    from conftest import add_candidates, new_requisition
    monkeypatch.setenv("SCORING_CAP_USD", "3.00")
    monkeypatch.setenv("SCORING_DAILY_CAP_USD", "0.50")
    with admin() as a:
        set_spent(a, "1.00")
        set_day(a, "0.45")
    rid = new_requisition(client)
    with admin() as a:
        add_candidates(a, "silico", 1)
    r = screen(client, rid, preview=True)
    assert 'data-remaining-usd="0.05"' in r.text, r.text[:400]
    with admin() as a:
        set_spent(a, "0")
        set_day(a, "0")


# AC-22-15: demo faults on a live run (DEMO_INSPECTOR=1) never reach the provider ----------------------------------------


def test_demo_fault_on_live_makes_no_provider_call_and_spends_nothing(client, live_fb, monkeypatch):
    # Hoang, Dec 13: an injected fault short-circuits before any provider request: no call, no reservation, no spend,
    # and the same failure the provider would give, so the fallback and its banner can be shown on stage.
    monkeypatch.setenv("DEMO_INSPECTOR", "1")
    with admin() as a:
        before = ledger(a), a.execute("select count(*) from scoring_reservations").fetchone()[0]
    rid, run_id, ids = run_with(client, 3)
    set_fault("http_500", 3)
    run_worker(skip_backoff=True)
    assert live_bodies(live_fb) == [], "no request with the live model: the faults were answered by the simulator"
    with admin() as a:
        assert (ledger(a), a.execute("select count(*) from scoring_reservations").fetchone()[0]) == before, \
            "the ledger doesn't move and nothing is reserved"
    fallback_at, streak, engaged = fallback_state(run_id)
    assert fallback_at is not None and len(engaged) == 1 and engaged[0]["code"] == "http_500", "counts as the provider's 500"
    assert "data-run-fallback" in run_page(client, rid, run_id).text


def test_demo_fault_off_without_the_inspector(client, live_fb):
    # DEMO_INSPECTOR off: the live path is unchanged (the fault plan is the fake provider's own, as in the tests above)
    rid, run_id, ids = run_with(client, 1)
    set_fault("http_500", 1)
    run_worker(skip_backoff=True)
    assert len(live_bodies(live_fb)) == 2, "one 500 from the provider, then the retry"


def test_inspector_fault_form_in_live_mode(fresh_db, client, inspector, monkeypatch):
    monkeypatch.setenv("AI_SCORING", "sim")
    monkeypatch.setenv("AI_SCORING_LIVE", "1")
    login(client, "cb_hr_exec")
    page = client.get("/").text
    assert 'data-scorer="live"' in page and 'data-form="faults"' in page


# Key only in the worker, in dev Compose as in prod (Hoang, Dec 13) ---------------------------------------------------


def test_dev_compose_key_goes_to_the_worker_only():
    from test_fix06_privacy import ROOT, _env_keys

    has_key = {s: "OPENROUTER_API_KEY" in _env_keys(ROOT / "docker-compose.yml", s) for s in ("app", "init", "sims", "worker")}
    assert has_key == {"app": False, "init": False, "sims": False, "worker": True}
