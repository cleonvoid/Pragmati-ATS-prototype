# PLAN-03: Bench ERP both ways (SI-F2 + SI-F9 + SI-F6)

**Status:** Building (C-03-008) — cards 001-008 done; next: Hoang runs the browser checks on the fresh stack (H-03-004-1, H-03-006-1 to -3, H-03-007-1, H-03-008-1), then PROOF  <!-- Draft → Approved → Building (C-03-00X) — next: <one line> → Proof → Done -->
**Spec:** SPEC-03 (approved Dec 4, `c8ee499`, 19 ACs) · **Branch:** `feat/03-bench-erp` · **Roadmap row:** 03 (slot Fri 16:30–19:00; planning at ~14:45, so ahead)

## Context
Row 03 closes Silico's two availability gaps and its re-keying. A Bench ERP roll-off reaches every pod's search within seconds (SI-F2, clinic task 3). Recording the client's confirmation sends an HMAC-signed placement webhook (SI-F9). The same confirmation withdraws the engineer from the other pods and blocks them while the engineer is `placed` (SI-F6).

It reuses row 01's outbox and worker loop, and row 02's hires core, `HiringEventsPort`, Retry/Cancel, sims service and test harness. Carbon Bank's flow must behave exactly as in PROOF-02: the placement side effects run only behind `placement_locks_candidate`.

PLAN approved Dec 4 by Hoang (plan mode).

## Decided while planning (small, no SPEC change)
- **The core never reads tenant config.** The web layer passes `locks_candidate=…` to `hires.record_offer` / `confirm` (from `placement_locks_candidate`), and `event_names={"sent","failed"}` to `run_handoff` / `on_dead` (the worker's `HireHandoff` reads them with a new `tenants.handoff_events(tenant_id)`). This matches how `message_names` already works.
- **Lock order:** with `locks_candidate=True`, `confirm` locks the **candidate row first, then the hire** (`select … from candidates … for update`, then the hire's `for update`). `record_offer` and `log_contact` also lock the candidate first. One order everywhere means no deadlock. With `False`, `confirm` runs exactly as today.
- **Blocked results commit their event:** a block is returned as `Result(status="blocked", reason=code)`, not raised. `record_offer` inserts the new hire inside a savepoint and rolls back only that savepoint, so `submittal_collision_blocked` commits while nothing else changes. The web layer maps `blocked` to `409` with the fixed text.
- **"In progress in another pod":** `record_offer` catches the `hires_one_open_per_candidate` violation, rolls back the savepoint and re-reads the in-progress hire under RLS. Found → `hire_in_progress` (row 02, unchanged). Not found → `hire_in_progress_elsewhere`. This check comes before the `placed` check.
- **Inbound tenant context:** a new `integration_tx(tenant_id)` in `app/db/session.py` (as `pragmati_app`, `app.pod_id = ''`, `app.role = 'integration'`) enqueues the roll-off. The route is `async def`: it does `await request.body()`, verifies, then runs the enqueue with `run_in_threadpool`.
- **Per-attempt latency in the worker log:** `outbox.Retry(code, latency_ms=None)` and `outbox.Permanent(code, latency_ms=None)` gain the field, and a new `outbox.Done(latency_ms)` return value is treated like `None` (finish). The worker logs `latency_ms` on every attempt line. Import handlers still return `None`.
- **`hires.pod_id`:** column default `nullif(current_setting('app.pod_id', true), '')` (SPEC), plus `seed.insert_seed_hires` passes `'cb-ta'` explicitly, because the seed runs as superuser with no pod set. Migration 008 backfills existing rows.
- **The one signature helper** for the ATS is `app/adapters/signing.py` (`sign(secret, ts, key, body) -> str`, `verify(...) -> code | None`). It's shared by the outbound `BenchErpEvents` and the inbound `erp_events`, with no DB. The simulator has its own copy (SPEC decision).
- `handoff_failed` gains `attempts` for every tenant (FR-03-13). Row-02 tests read only `reason` and `outbox_id`, so they don't change.

**Changed Dec 4, after C-03-003 (Hoang):** the FORCE RLS backfill rule is decided, with three additions: (1) a test that every
tenant table has `relforcerowsecurity = true` after all migrations (`tests/test_tenant_guard.py`; mutation-checked); (2) every
future backfill ends with a check that raises if any row is still unfilled; (3) `schema_migrations.checksum`: the runner
(`app/db/migrate.py`) stores each file's SHA-256 on apply, backfilled 001–008 once from their current files, and refuses to start
if an applied file's hash no longer matches or the file is gone (`MigrationChanged`; `tests/test_migration_checksums.py`).
CLAUDE.md's "never edit a migration" rule now says it is enforced. No new AC: this guards the migrations every row uses.

**Changed Dec 4, at the C-03-004 STOP (Hoang):** (1) the worker passes the outbox row's id to a handler that asks for it
(`outbox_id=`; rows 01–02 unchanged), and `run_release` finds its row by id, not by payload (test: two identical payloads,
each names its own row; mutation-checked against the payload lookup); (2) `availability.on_dead` emits `rolloff_failed`
{`erp_id`, `outbox_id`, `reason`}, shown in the console; `erp_id` is a new allowlist type (`EXTERNAL_REF_PATTERN`), and the
inbound route now refuses an `erp_id` that doesn't match it (`422`); (3) a test that `integration_tx` reads no exec_band_L9
candidate, no pod note and no hire, and can't insert a pod note; (4) Resend recovers a dead roll-off: `availability.receive`
answers `accepted` / `duplicate` / `requeued` (a dead row with the same body: `outbox.reset` on that row, `rolloff_requeued`)
/ `409 event_mismatch` (dead, another body). `latency_ms` counts from the latest receipt and is left out past the
allowlist's 1 h bound instead of failing the work.

**Added Dec 4, after the C-03-004 commit (Hoang): card C-03-004b.** The roll-off route gets its own DB role,
`pragmati_integration`, instead of `pragmati_app` with `app.role = 'integration'`. Beyond the asked grants (insert outbox and
events, select outbox) it needs `update` on the five columns `outbox.reset` writes (the Resend requeue, and `select … for
update` needs an UPDATE grant) and `select (id)` on `events` (`emit()` returns the id).
Then (Hoang, before the commit): migration 010, a **restrictive** RLS policy on `outbox` `to pragmati_integration` only,
`kind = 'availability.released'` in both USING and WITH CHECK (plus the tenant clause), so the role can't see, requeue or
insert any other kind. The app and the worker are untouched.

**Noted Dec 4, at C-03-005:** (1) Silico's `hire_handoff` turning on supersedes two row-02 checks that pinned "Silico has
no hires" (AC-02-11, FR-02-07): `test_hires_access_silico_sees_no_carbon_bank_hire` and `proof_02.sh` now check that Silico's
own `/hires` answers 200 and doesn't list the Carbon Bank hire (its URLs stay 404); the Silico half of the FR-02-07 form test
moves to C-03-006's `test_elsewhere_placements_nav_and_form_for_silico`. Until C-03-006, Silico's profile shows the Carbon
Bank form wording (feature branch only). (2) `BenchErpEvents` treats a `423` as held (CLAUDE.md: a 423 is a hold, never a
failure), matching Silico's `held_message`. (3) `MESSAGES` gains `bad_signature` and `clock_skew` (a permanent webhook
failure's hire reason). (4) The worker's failure log line now names the try that failed (`attempt 1/2/3`; it said the count
before that try).

**Noted Dec 4, at C-03-006:** (1) `hire_ui` gains `submit` (the button: "Record offer" / "Record placement"), and the
Hires page's rows and Confirm form use `hire_ui` fields too (Silico rows show no national ID or branch). (2) `cancel` and
`log_contact` take the candidate's row lock first for every tenant (the one lock order; Carbon Bank never has a `placed`
candidate, so it is never blocked; `proof_02.sh` still passes). (3) Mutation check: without `for update` in
`placements.lock_candidate`, `test_race_contact_waits_for_an_open_placement_then_is_blocked` fails (the two-pods race is
also held by the unique index). (4) AC-03-09 said Log contact "answers `200`"; it answers `303` to the profile, as in row 01,
and the test checks `303`: SPEC-03 wording fixed in this card. (5) One lock order, everywhere: outbox row → candidate row →
hire row → submittals (CLAUDE.md Rules). Retry took the hire before its dead outbox row (the worker's order is the
reverse); it now locks the outbox row first. (6) The Cancel-vs-worker test was replaced (Hoang, after a side-agent note): the two act on different statuses, so they never wait on each other. The race tests are now pairs that really collide, each proving the second waited on the first's lock (`pg_blocking_pids`, `wait_event_type = 'Lock'`) under `lock_timeout = 3s`: Retry/Cancel on a failed placement, Confirm/Cancel on an accepted one, placement/Log contact, each both ways, plus two pods placing at once. Mutation check: without `for update` in `lock_candidate`, Pod B's Log contact still waits (on the shared submittal) but then succeeds beside the placement (303), and the test fails. (7) The lock order made structural (Hoang, after a second side-agent note: holding one side to
the end can't show a deadlock): `app/core/locks.py` `lock_for_update` is the only place candidate and hire rows are locked
(candidate first); confirm, record_offer, cancel, retry, log_contact, `run_handoff` and `on_dead` use it, and
`placements.lock_candidate` is gone. `tests/test_lock_order.py`: a source scan (planted-violation check), and Retry vs the
worker truly interleaved through the test-only `locks.before_locking` hook (`lock_timeout = 3s`, no deadlock; with Retry's
old order restored in a copy: `DeadlockDetected`, test fails). Retry now locks its outbox row whatever its status, so it
waits for a worker still recording that row's failure, then succeeds; with the old status-filtered read it could not
have waited (or deadlocked) at all. Trade-off: the worker now holds the candidate row during the hand-off call (≤ 2 s),
so Log contact or a placement on that candidate waits for the send. (8) Known limits KL-03-01 and KL-03-02 accepted (Hoang) and recorded in
SPEC-03, CLAUDE.md and the PROOF log. To make KL-03-02's rule true today, the two candidate UPDATEs that didn't follow the
helper now do: the roll-off (`availability.run_release`) and the import merge (`pool._merge`) call `lock_for_update` first
(both after the worker's outbox row, so the order was already right).

**Noted Dec 4, at C-03-007:** no product code changed. `run_worker()` (tests) stopped when nothing was due, so it never
waited out the 1 s / 2 s backoff; it gains an opt-in `wait_backoff=True` (real sleeps, pending rows only). The three-tries
test also checks each try's arrival time in `sim_webhook_log` (mutation-checked with a swapped backoff).

**Noted Dec 4, at C-03-008 (Hoang's requirements for the proof run):** `proof_03.sh` runs `proof_02.sh` inside the same run (one command, one
verdict) and the scans at its end; it reports measured numbers, not only pass/fail: the roll-off reply time (n, median, p95, **max**; each must be under 500 ms)
and the webhook `latency_ms` over at least 10 deliveries (p95 gated at 500 ms, max reported), and it covers the full bench cycle on ERP-ENG-111 (roll off →
search shows "Available from" → Pod A places → Pod B sees "Placed by another pod" → roll off again → available again). The clean-volume run is
`down -v`, `up --build -d`, the full suite, then `proof_03.sh`, which leaves the stack freshly seeded. The page scans are the simulator page and
both consoles; the Placements page is only a control (it shows a pod its own hires by name). README: "Bench ERP both ways".

## Files that change
- `db/migrations/008_bench_erp.sql` (new): `candidates.availability` check adds `placed`; `hires.pod_id` (default, backfill, not null, FK to `pods`) and the hires policy recreated with the pod clause (worker-system excepted); `submittals` status adds `ended`, plus `hire_id`, `availability_before`, `available_from_before`, `updated_at`, and the index `submittals_one_placed_per_candidate`; `sim_bench_engineers` gains `rolloff_event_id` and `rolled_off_at`; new `sim_webhook_log`; `sim_settings.bench_fail_next = 0`; grants (`sim_role` only on the sim tables).
- `app/config/tenants.py`: Silico `hire_handoff: True`, `placement_locks_candidate`, `availability_source`, `erp_events_secret_env`; both tenants get `hire_ui` and `handoff_events`; helpers `handoff_events()`, `hire_ui()`, `locks_candidate()`, `erp_event_tenants()`.
- `app/settings.py`, `docker-compose.yml`, `.env.example`: `BENCH_ERP_URL`, `ATS_URL`, `BENCH_ERP_WEBHOOK_SECRET`, `BENCH_ERP_EVENTS_SECRET`.
- `app/core/placements.py` (new, client-neutral): `lock_candidate`, `is_placed`, `place` (withdraw, placed submittal, availability), `release` (restore on Cancel), `block` (emit `submittal_collision_blocked`, return blocked).
- `app/core/availability.py` (new): `run_release(conn, payload)` / `on_dead`, the roll-off handler.
- `app/core/hires.py`: `locks_candidate` and `event_names` arguments; payload gains `pod_id` and `external_refs`; the blocked and elsewhere results; Cancel calls `placements.release`; new message codes.
- `app/core/outbox.py`: `Done`, and `latency_ms` on `Retry` / `Permanent`.
- `app/core/pool.py`: `log_contact` locks the candidate and refuses `placed`; `get_profile` adds `placed_by_my_pod` and `my_submittal_withdrawn`.
- `app/core/events.py`: the allowlist changes in FR-03-13.
- `app/worker.py`: registers `availability.released`; `HireHandoff` passes `event_names`; latency in the log lines.
- `app/adapters/signing.py`, `app/adapters/silico/__init__.py`, `app/adapters/silico/bench_erp.py` (`NoHcmDirectory`, `BenchErpEvents`): new.
- `app/adapters/inbound/erp_events.py` (new) + `app/main.py` include; `app/db/session.py` gets `integration_tx`.
- `app/sims/bench_erp.py` + `app/sims/templates/sim_bench_erp.html` (new); `app/sims/main.py` includes the router.
- `app/web/hires.py`, `app/web/pool.py`, `app/web/routes.py` (nav label global), `templates/_offer_form.html`, `candidate.html`, `base.html`: flag passing, `hire_ui` fields and titles, profile labels, buttons hidden while `placed`, `409` fragments.
- `app/seed.py`: pass `pod_id` for seeded hires (and in `reset_hires`).
- `tests/conftest.py`: an `ats_server` fixture (real `uvicorn app.main:app` on `127.0.0.1:8100`, `pragmati_test`); the sims process starts with `ATS_URL` pointed at it; env defaults for the secrets; `bench_requests` recorder; `sign()` and `bench_api()` helpers.
- New tests: `tests/test_bench_erp_sim.py`, `test_erp_events_inbound.py`, `test_bench_erp_placement.py`, `test_placement_lock.py`, `test_carbon_bank_unchanged.py`. Extended: `test_adapters_no_db.py` (expects `bench_erp.py`), `tests/scan_logs.py` (Silico seed values).
- `scripts/proof_03.sh` (new), `README.md`; CLAUDE.md `## Commands` gets nothing new (reset unchanged).

## Order and risks
1. Tests first (C-03-001). **Risk:** an extra real ATS process on 8100 next to sims on 8101, with startup ordering. The sims process needs `ATS_URL` at start, so `ats_server` starts first.
2. Schema and config (002). **Risk:** pod RLS on hires could hide Carbon Bank hires, or break the worker and the console. Covered by AC-03-13's visibility test plus the full row-02 suite and `proof_02.sh` in this card. Migration 008 must also run on the demo DB (`docker compose up -d` reruns `init`), or `proof_02.sh` fails.
3. Simulator (003), then inbound (004), then outbound (005), then the lock (006). **Risk:** signing bytes. The adapter must sign exactly the bytes it sends (`content=`, never `json=`), and the route must verify the raw body before parsing.
4. The lock (006) is the riskiest change to row-02 code: the lock order, savepoint blocks, Cancel restore. Every branch runs only with `locks_candidate=True`, or depends on data Carbon Bank never has (`placed`).
5. **Process (SPEC item 6):** every card's done-check also runs `docker compose exec app pytest` (full suite) and `scripts/proof_02.sh` against the running stack, and reports both counts at the card's STOP.
6. Time: 8 cards in roughly a 2.5 h slot plus the 2 h head start. If a card runs more than 1 h over, I'll say so at its STOP and propose C-03-007 (the fail toggle, cut list item 3) as the cut.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-03-001 | Acceptance tests from SPEC-03, fail first: the conftest pieces (`ats_server`, recorders, `sign`), the five new test files, `scan_logs` extended | all except 17, 18 (human), 19 (PROOF run) | new tests collected and failing for the right reason (404 / missing module / missing column); the old suite still green | done | – |
| C-03-002 | Migration 008, seed `pod_id`, `--reset-hires` limited to Carbon Bank (AC-03-21), `tenants.py` keys and helpers, settings/env, OpenAPI stubs (`/v1/erp/events`, sim routes → 501) | 13 (visibility), 15 (config part), 16 (grants), 21 | migration applies on the test DB and on `docker compose up`; AC-03-13 visibility and grants tests pass; full suite + `proof_02.sh` green | done | – |
| C-03-003 | Bench ERP simulator: page, Roll off / Resend (signs, calls `ATS_URL`), placements API (own HMAC, skew, idempotency, `201` marks the engineer assigned), log | 05, 01 (sim side), 16 | `test_bench_erp_sim.py` passes over real HTTP (including the changed-key replay → `401 bad_signature`); full suite + `proof_02.sh` | done | – |
| C-03-004 | Roll-off in (and "Available from {date}" in results and profile, AC-03-20): `signing.py`, `erp_events.py` (`202` < 500 ms, reply before the work), `integration_tx`, `availability.run_release` (available, `ended`, event), worker registration | 01, 02, 09 (roll-off part), 14, 20 | `test_erp_events_inbound.py` passes: 10 timed calls < 500 ms, `pending` at reply time; the clinic task 3 search returns `ERP-ENG-111`; full suite + `proof_02.sh` | done | – |
| C-03-004b | `pragmati_integration`: a DB role for `POST /v1/erp/events` only (migration 009: `outbox` select/insert + the reset columns, `events` insert + `select (id)`); `integration_tx` uses it; `INTEGRATION_DB_PASSWORD`; migration 010: a restrictive outbox policy for that role, roll-off rows only | 02, 16 | `test_integration_role.py` passes (no select/insert on candidates, submittals, hires, pod_notes; grants exactly as listed; can't see, requeue or insert a `hire.handoff` row, even a dead one in its tenant; both mutation-checked); inbound tests still pass; full suite + `proof_02.sh` | done | opus |
| C-03-005 | Placement out: `NoHcmDirectory`, `BenchErpEvents` (signed key, retryable map), payload `pod_id`/`external_refs`, events from config, `Done`/latency in worker logs, Silico `hire_handoff` on | 03 (delivery), 04, 07, 15, 19 (log lines) | `test_bench_erp_placement.py` delivery, signature, replay and retryable tests pass; no `handoff_sent` for Silico; full suite + `proof_02.sh` | done | opus |
| C-03-006 | The lock: `placements.py`, `confirm`/`record_offer`/`log_contact`/`cancel` changes, profile labels, hidden buttons, `409` fragments, Silico form (start date only), nav "Placements" | 03 (same transaction), 08, 09, 10, 11, 12, 13 | `test_placement_lock.py` and `test_carbon_bank_unchanged.py` pass, including the races; Silico's profile shows its own placement form (start date only, no national ID or branch field; `test_elsewhere_placements_nav_and_form_for_silico`); full suite + `proof_02.sh` | done | opus |
| C-03-007 | The webhook failure path through the worker (the toggle itself was built in C-03-003). **Cuttable** (cut list item 3) | 06, 05 (toggle part), 10 (failed variant) | failure-path tests pass: tries ≈0/1/3 s, `dead`, `webhook_alert`, 3 latency log lines, Retry → delivered; full suite + `proof_02.sh` | done | opus |
| C-03-008 | README (simulator, signature with a worked `openssl` example, `/v1/erp/events`, env, flag); `scripts/proof_03.sh` (real stack: flows 1–7, 20 placements → count/median/**p95** of attempt `latency_ms`, `scan_logs` on `docker compose logs`; `--reset` before and after, as Silico reset is parked); clean-volume run | 14, 17, 19 | clean `docker compose down -v && up --build`; full suite; `proof_02.sh`; `proof_03.sh` all PASS with p95 printed | done | sonnet |

**Model (decided Dec 4, Hoang):** opus for a card touching signatures, concurrency, RLS, migrations, the outbox or a
500 ms path; sonnet for pages, templates, fixtures, README, and cards whose tests are already written. Opus wins when both
apply: 005–007 have their tests from C-03-001 but touch signing (005), the lock races and pod RLS (006) and the outbox
failure path (007). 008 is README plus `proof_03.sh`, which only drives the running stack. Cards already done: –.

Then **PROOF**: Status `Proof`, all checks, every AC in the PROOF log, break-it attempts (unsigned, changed key, Pod B on Pod A's hire ids, Carbon Bank persona on Silico routes), human checks.

## Human checks
<!-- Hoang runs a check and reports it; the result is recorded on its line with the date. At PROOF every result is copied into the PROOF log. -->
- **H-03-006-1** As Pod A, open `ERP-ENG-136` → "Record placement (client confirmed)" asks for the start date only; the nav says Placements; submitting lands on /hires, and the row goes to `sent`. ACs: AC-03-03.
  Result:
- **H-03-006-2** As Pod B, then Pod C, open 136 → "Placed by another pod" (Pod B also "Your pod's submittal was withdrawn"), no Log contact, no Record placement, and no "Pod A" anywhere. Pod A sees "Placed by your pod". ACs: AC-03-08.
  Result:
- **H-03-004-1** Clinic task 3 in the browser: Pod B searches Go / senior / available → nothing; `/sim/bench-erp` → Roll off `ERP-ENG-111` → "ATS answered 202 in N ms"; the search shows the engineer with "Available from <date>" within 5 s; the console shows `bench_rolloff_received`. ACs: AC-03-01.
  Result:
- **H-03-006-3** Full cycle in the browser: place 136 → Pod B blocked → roll off 136 → Pod B sees Log contact again and it works. ACs: AC-03-09.
  Result:
- **H-03-007-1** Failure path in the browser: `/sim/bench-erp` → Fail the next 3 → Pod A records a placement → within ~4 s the hire is `failed`, the console shows `webhook_alert` (`retries_exhausted`, no name, no pod), the toggle shows 0 left → Retry → `sent` and `webhook_delivered`. ACs: AC-03-06.
  Result:
- **H-03-008-1** (SPEC item 5, end of row) From a clean start (`--reset`, then task 1's three imports), clinic task 2 with sheet row 1: typo → rejected; lock on; fix → held; lock off → sent; 1 PeopleCore record. ACs: AC-03-18, AC-03-13.
  Result:

## Trace check
- [x] Every AC has at least one card (01: 001/003/004 · 02: 004 · 03: 005/006 · 04: 005 · 05: 003/007 · 06: 007 · 07: 005 · 08–12: 006 · 13: 002/006 · 14: 004/008 · 15: 002/005 · 16: 002/003 · 17: 008 · 18: human H-03-008-1 · 19: 005/008 · 20: 004 · 21: 002).
- [x] Every card names its ACs. C-03-001 is the acceptance tests; C-03-002 updates the OpenAPI before any handler.
- [x] Follows CLAUDE.md: no new dependency; Postgres outbox; adapters get no DB; the core gets flags and names as arguments and never reads config; no tenant or system names in `app/core/`; pod names never shown; PII scan covers the webhook.
- [x] `tests/test_no_core_branching.py` stays green (it's in every card's full-suite run).

## Verification (end to end)
- After every card: the card's tests, `docker compose exec app pytest`, `scripts/proof_02.sh`, all reported.
- C-03-008 / PROOF: `docker compose down -v && docker compose up --build -d`, then `scripts/proof_03.sh` (prints PASS/FAIL per check, the 202 latencies, and the webhook p95), `tests/scan_logs.py` over `docker compose logs app sims worker`, and the human checks above (Hoang reports, I record).

## PROOF log
(Results of the Human checks are copied in here with their dates.)

**Known limits (accepted Dec 4 at the C-03-006 STOP; SPEC-03 "Known limits", CLAUDE.md Rules). State both in the PROOF STOP:**
- **KL-03-01** The worker holds the candidate and hire locks during the placement send (up to the 2 s timeout). After the clinic: hold only the outbox row during HTTP, and lock candidate and hire just for the final status update.
- **KL-03-02** The lock-order scan checks FOR UPDATE only. Rule: an UPDATE on candidates or hires happens only after lock_for_update in the same transaction.

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-03-01 | | |
| AC-03-02 | | |
| AC-03-03 | | |
| AC-03-04 | | |
| AC-03-05 | | |
| AC-03-06 | | |
| AC-03-07 | | |
| AC-03-08 | | |
| AC-03-09 | | |
| AC-03-10 | | |
| AC-03-11 | | |
| AC-03-12 | | |
| AC-03-13 | | |
| AC-03-14 | | |
| AC-03-15 | | |
| AC-03-16 | | |
| AC-03-17 | | |
| AC-03-18 | | |
| AC-03-19 | | |
| AC-03-20 | | |
| AC-03-21 | | |
