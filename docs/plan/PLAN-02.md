# PLAN-02: Payroll-safe hand-off (CB-F9)

**Status:** Done (PROOF approved Dec 4 by Hoang, with H-02-008-2 to 008-5 left open)  <!-- Draft → Approved → Building (C-02-00X) — next: <one line> → Proof → Done -->
**Spec:** SPEC-02 (approved Dec 4, `375010c`; changed `66a774b`) · **Branch:** feat/02-payroll-handoff · **Roadmap row:** 02 (build-plan Fri 14:00–16:30; starting ~09:30, so ahead)

SPEC-02's "one open hire per candidate" change (Hoang, Dec 4, before this PLAN) was committed on its own as `66a774b`:
`hires_one_open_per_candidate`, `cancelled`, FR-02-07 reworded (the corrected form updates the existing hire through
Confirm), AC-02-20, and one CLAUDE.md Rules line.

## Context
Row 02 turns CB-F9's Friday CSV crunch into a continuous hand-off: Confirm (or Record accepted offer) → validate at once
through `HcmDirectoryPort` → outbox → worker → `HiringEventsPort` → PeopleCore simulator. A `423` from the payroll lock
makes the hire `held` (no try counted), and it goes out by itself when the lock lifts. Row 01 built the outbox, the worker
loop, `tenant_tx`, `emit()`, the console redaction, the access log and the PII scans. Row 02 reuses all of them and adds
the first two outbound adapters, the first simulator, and the clinic task 2 sheet with `--reset-hires`.

**Changed Dec 4, before C-02-001 (Hoang; SPEC-02 and CLAUDE.md updated in the same commit):**
- Held rows recheck every `HELD_RETRY_SECONDS` (env, default 2 s), and the try isn't counted. New AC-02-21: sent within 5 s after the lock is turned off.
- The simulators run as their own Compose service `sims` (same image, `uvicorn app.sims.main:app`, port 8001). The app serves no simulator routes. Tests start their own sims process from that entry point on `127.0.0.1:8101` with `DB_NAME=pragmati_test`, and the adapters reach it over real HTTP. There's no nested TestClient and no direct calls into simulator code. The simulator page keeps the persona JWT.

**Changed Dec 4, during C-02-001 (Hoang; SPEC-02 and CLAUDE.md updated):**
- Only in-progress hires block a new one. `HIRE_IN_PROGRESS = ('accepted','rejected','queued','held','failed')` is one constant in `app/core/hires.py`; the migration repeats the list, and a test compares it with `pg_get_indexdef`. `sent` and `cancelled` don't block (re-placement).
- A `failed` hire gets Retry (hire `queued`; the same outbox row back to `pending`, `attempts = 0`; `hire_retried`) and Cancel (`cancelled`; `hire_cancelled`). Confirm no longer works from `failed`.
- The "PeopleCore down" tests point `PEOPLECORE_URL` at a closed port (real HTTP, no fake transport).
- New ACs AC-02-22 to AC-02-26.

**Changed Dec 4, after C-02-001 (Hoang):** `?at=` is simulator-only, and a test proves no adapter sends it (AC-02-29). Cancel works from `accepted`/`rejected`/`failed`; `queued`/`held` rows say "Sent to PeopleCore, contact HR to reverse". Retry and Cancel are each one conditional `update … where status = any(…)`, and the worker's hire updates are conditional too (AC-02-27, AC-02-28).

**Changed Dec 4, after C-02-005 (Hoang; SPEC-02 updated):** the simulator replays a repeated `Idempotency-Key` (same body → `200` with the original result; different body → `409`), via the new migration `007`. AC-02-08's crash case checks `attempts = 2` and one worker for the `hire_ref`. **Refined before 006a (Hoang):** the `hire_ref` decides whatever the key: same body → `200` original result, different body → `409` `hire_ref_conflict`; `PeopleCoreHandoff` maps it to `failed` / `hire_ref_conflict`, and the hire shows "Already in PeopleCore with different details, contact HR" (new reason code, new AC-02-30).

**Changed Dec 4, before C-02-007 (Hoang; SPEC-02, C-02-007 and CLAUDE.md updated):** `Delivery` gets `retryable`, set by the adapter. Timeout, unreachable, 5xx and 429 are retried (3 tries); any other 4xx is permanent: `dead` and the hire `failed` after one attempt, with its code. So the `hire_ref_conflict` hand-off now ends on its first attempt. Row 03's `BenchErpEvents` uses the same flag. New AC-02-31. C-02-006 is split into **006a** (`confirm`, `record_offer`) and **006b** (`retry`, `cancel`, events, race guards), as C-01-007 was.

**Changed Dec 4, before C-02-007 (Hoang; SPEC-02, C-02-007 and CLAUDE.md updated):** `Delivery.retryable` has no default (every adapter sets it; a test checks). Messages in `app/core/` are `{system}` templates filled from each tenant's `handoff_system_name`, and `test_no_core_branching` also searches `app/core/` for PeopleCore, VN-PaySync, Bench ERP and payroll. Fixed: the messages, the reason code `payroll_locked` → `system_locked`, `hire_with_payroll` → `hire_handed_off`. For Carbon Bank the Cancel text is now "Sent to PeopleCore, contact HR to reverse". The held text stays "Waiting for the payroll lock to lift", through a second config word, `held_reason_label`.

**Changed Dec 4, before C-02-009 (Hoang; SPEC-02, C-02-007 and CLAUDE.md updated):** `held_reason_label` is replaced by `held_message`, the whole held text per tenant (Carbon Bank "Waiting for the payroll lock to lift", Silico "Waiting for the Bench ERP to accept hand-offs again"). The core's `system_locked` message is `{held_message}`.

**Changed Dec 4, after C-02-009 (Hoang; SPEC-02 and CLAUDE.md updated):** `--reset-hires` also writes a `demo_reset` event, and the event console starts at the latest one with a "show all" checkbox (nothing deleted). New AC-02-32, built into C-02-009's code (reopened for it). New human check H-02-009-2.

**Decided while planning (small; no SPEC change unless noted):**
- **Handler interface stays** `run_job(conn, payload)` / `on_dead(conn, payload)`, so row 01's import handler and test
  stand-ins don't change. `run_job` may **return `outbox.HELD`**: the worker then calls `outbox.hold()` instead of
  `finish()`. The hire handler finds its own outbox row (for `outbox_id` / `attempts` in events) by the key
  `handoff:<hire_id>:<round>`. The worker has locked that row in the same transaction.
- **Adapters are picked in one place:** `app/config/tenants.py` gains `adapter(tenant_id, port)`, which imports the
  dotted path already in `TENANTS`. It is called from the web routes and the worker's small `HireHandoff` wrapper. The
  core receives ports as arguments and never imports config or adapters.
- **ICT is a fixed UTC+7** (`timezone(timedelta(hours=7))`; Vietnam has no DST), so no `tzdata` dependency.
- **`.env.example`** is new. It lists `PEOPLECORE_API_KEY` and the five existing secrets with dummy values. Compose keeps
  its `${VAR:-…_dev_only}` defaults, so `docker compose up` still works without a `.env`.
- **`/v1/hires/{id}`** lives in `app/adapters/inbound/rest_api.py`, next to `/v1/imports/{id}`.

## Files that change
- `db/migrations/006_payroll_handoff.sql` (new):
  - `hires`: `national_id` / `branch_code` drop not null (ADR-2026-001 supersedes ADR-2022-014); status check
    (`accepted`/`rejected`/`queued`/`held`/`sent`/`failed`/`cancelled`); `reason`, `round`, `validated_at`, `sent_at`,
    `updated_at`; partial unique index (`tenant_id`, `national_id`) where status in (`queued`,`held`); partial unique
    index `hires_one_open_per_candidate` (`tenant_id`, `candidate_id`) where status in (`accepted`,`rejected`,`queued`,`held`,`failed`),
    the same list as `HIRE_IN_PROGRESS` (seeded hires are on 3 different candidates, so it applies cleanly); policy recreated as "tenant AND
    candidate visible" (USING + WITH CHECK).
  - `sim_peoplecore_workers` + `hire_ref`, `idempotency_key`, `received_at`.
- `app/seed.py`: writes `sim_settings.peoplecore_branches`. New `--reset-hires` (FR-02-12) re-inserts the 3 seeded hires
  by looking up their candidates by `email_norm`.
- `app/config/tenants.py`: `"hire_handoff"` flag + `adapter()`. `app/settings.py`: `peoplecore_url()`,
  `peoplecore_api_key()`. `docker-compose.yml`: new `sims` service (same image, `uvicorn app.sims.main:app --host 0.0.0.0 --port 8001 --no-access-log`, depends on `init`, port 8001); `PEOPLECORE_URL` (default `http://sims:8001/sim/peoplecore`), `PEOPLECORE_API_KEY`, `HELD_RETRY_SECONDS` (default 2); `app/settings.py` + `held_retry_seconds()`. `.env.example` (new).
- `app/ports/hcm_directory.py`: `check_hire(national_id, branch_code, hire_ref)`; `HireCheck.reason` codes.
  `app/ports/hiring_events.py`: docstring only (the payload is the hire the core read, in memory).
- `app/adapters/carbon_bank/__init__.py` + `peoplecore.py` (new): `PeopleCoreDirectory`, `PeopleCoreHandoff`,
  `http_client()` (httpx, base URL, bearer, 2 s timeout; tests swap it). `app/adapters/auto_approve.py` (new): `AutoApprove`.
- `app/sims/__init__.py`, `app/sims/main.py` (new FastAPI app: the simulator routers, `/healthz`, the route-template access log) + `app/sims/peoplecore.py` (new): router. `lock_state(now, override)` is a pure function, then
  the API (bearer) and the page + toggle (persona JWT). It connects only as `sim_role`.
- `app/core/hires.py` (new, client-neutral): `HIRE_IN_PROGRESS`, `confirm(conn, hire_id, fields, directory, approval)`,
  `record_offer(...)`, `retry(conn, hire_id)`, `cancel(conn, hire_id)`, `run_handoff(conn, payload, directory, events)`, `on_dead(conn, payload)`, `MESSAGES`
  (reason code → fixed text).
- `app/core/outbox.py`: `reset(conn, id)` (a dead row back to `pending`, `attempts = 0`, `last_error` null; used by Retry), `HELD`, `hold(conn, id, seconds)` (the worker passes `settings.held_retry_seconds()`) (status `held`, give the try back, `next_try_at`).
  `claim`, `begin_attempt` and `lock` accept `status in ('pending','held')`.
- `app/core/events.py`: reason codes `national_id_missing`, `branch_code_missing`; events `handoff_failed`, `hire_retried`, `hire_cancelled`;
  `redact_for_viewer` also hides an unreadable `hire_id`.
- `app/worker.py`: `HireHandoff` wrapper (`adapter()` per tenant → `hires.run_handoff` / `on_dead`), registered as
  `"hire.handoff"`; the `HELD` outcome → `outbox.hold`.
- `app/web/hires.py` (new router): `/hires`, `/hires/{id}/status`, `/hires/{id}/confirm`, `/hires/{id}/retry`,
  `/hires/{id}/cancel`, `/candidates/{id}/hires`.
  `app/web/routes.py`: the console asks which `hire_id`s are visible. `app/main.py` includes the hires router (not the simulator).
- Templates: `base.html` (Hires nav when the tenant has the flag), `hires.html`, `_hire_row.html`, `_hire_form.html`,
  `candidate.html` (Record accepted offer section), `sim_peoplecore.html`.
- `fixtures/clinic_task2_ids.md` (new, written by `scripts/make_fixtures.py` so it is reproducible).
- Tests: `test_handoff_core.py`, `test_handoff_web.py`, `test_peoplecore_sim.py`, `test_adapters_no_db.py`,
  `test_clinic_task2_ids.py`, `test_reset_hires.py`.
- `tests/conftest.py`: a session fixture `sims_server` starts `uvicorn app.sims.main:app` as a subprocess on `127.0.0.1:8101` with `DB_NAME=pragmati_test`, waits for `/healthz` (fails the session loudly if it never answers; no fallback), sets `PEOPLECORE_URL`, and stops it at the end. A `peoplecore_requests` fixture records each request the adapters send (an httpx event hook on the adapter's client, which still goes over real HTTP) for AC-02-10. `make_due(include_held=True)`. Helpers `confirm()`, `hire()`, `set_lock()`.
- `tests/pii_scan.py`: also loads the clinic sheet's IDs and typos; its comment is updated to "the core reads the hire".
  `scripts/proof_02.sh` (new). `README.md`, plus one line in the CLAUDE.md Telemetry list (`handoff_failed`).

## Order and risks
1. **Tests first; a real sims process for tests.** The session fixture runs the same entry point as the Compose service,
   on the test DB, and adapters call it over real HTTP. Risks: port 8101 busy, or a slow start. Mitigation: wait for
   `/healthz` up to 10 s, then fail the session with a clear message. If this proves too fiddly, I'll say so at the next
   STOP; no quiet fallback to in-process calls.
2. **Two processes, one image.** `sims` needs `SIM_DB_PASSWORD`, `DEV_JWT_SECRET`, `PEOPLECORE_API_KEY` and the DB host.
   It shares `x-app-env`. It starts after `init` (migrations), and the app and worker don't wait for it: a hand-off that
   finds it down is an ordinary failed try. The confirm route stays a plain `def`, and its 2 s timeout bounds the wait.
3. **PII.** `UniqueViolation` messages contain "Key (tenant_id, national_id)=(…)". So the duplicate-pending branch
   catches the error by class in a savepoint and never reads `str(exc)` (row 01's rule). Simulator error bodies are codes.
   Messages are fixed text from `MESSAGES`. The national ID is in POST bodies only. `test_access_log.py` posts both forms,
   and `scan_logs.py` covers PROOF.
4. **HTTP inside a DB transaction.** Confirm holds the hire's row lock while the directory check runs (≤ 2 s). That's
   fine at prototype scale. It's also what makes a double-click a clean `409`.
5. **Held vs FIX-02.** `claim`, `begin_attempt` and `lock` must accept `held`, and `hold()` must give the try back in the
   same work transaction. Tests: a `423` never raises `attempts`, and a held row is never `dead` from the lock.
   `make_due` covers `held` so tests can recheck without sleeping, except AC-02-21, which runs the loop in real time
   (a worker thread for up to 5 s) to prove the 2 s recheck.
6. **Tightened `hires` policy.** The EXISTS subquery is filtered by the candidates RLS, as intended (AC-02-11). The
   worker (`system`) still sees L9 hires. Recreating the policy must keep its `WITH CHECK`.
7. **Lock window.** The pure `lock_state()` is tested at the four edges (AC-02-06). ICT is fixed +7, and the window
   rolls over month ends (23rd 00:00 → 25th 00:00).
7b. **One in-progress hire per candidate.** `record_offer` first looks for the candidate's hire with status in
   `HIRE_IN_PROGRESS` (`for update`). `accepted`/`rejected` → corrected through `confirm()`; `queued`/`held`/`failed` → `409`;
   none (only `sent`/`cancelled`, or no hire) → a new one is inserted in a savepoint, and a `UniqueViolation` on
   `hires_one_open_per_candidate` (two creates at once) becomes the `409` (caught by class, never `str(exc)`). Two unique
   indexes can fire on a status change. The code tells them apart by `exc.diag.constraint_name` (a constraint name, not
   PII), so a national-ID clash still reads `national_id_duplicate_pending`.
8. **For row 03 (Hoang, Dec 4):** Silico placements go through the **same** hires core, outbox and `HiringEventsPort`
   (`BenchErpEvents`, `NoHcmDirectory`, which returns the same `Delivery` with `retryable` set by the same rule), and Silico's `hire_handoff` flips to `True`. There is no separate placement path.
   So `app/core/hires.py` stays client-neutral: no national-ID wording in the core beyond the reason codes the adapter
   returns, and the HCM columns are already nullable.
9. **Time.** 11 cards (C-02-006 split into 006a and 006b, Hoang Dec 4), about 4–5 h. If C-02-008 starts after 15:30, drop the Hires-page status polling (refresh by hand)
   before touching anything on the never-cut list.

## Cards
| Card | Job | ACs | Done-check | Status |
| --- | --- | --- | --- | --- |
| C-02-001 | **Acceptance tests** for AC-02-01…29 (routes called exactly as the SPEC contract says), conftest `sims_server` (own sims process, real HTTP, test DB) + `peoplecore_requests`, `make_due(include_held)`, helpers | all | the new tests run and fail for the right reason (404/501, missing table columns, missing modules), the old 332 still pass | done |
| C-02-002 | **API contract + sims service:** `web/hires.py`, `/v1/hires/{id}`, `sims/main.py` + `sims/peoplecore.py` as `501` stubs with SPEC summaries and response codes; the `sims` Compose service | 13 (shape), all routes | the app's `/openapi.json` lists its 7 new routes and `localhost:8001/openapi.json` the 5 simulator routes; `docker compose ps` shows `sims` up; the tests now fail with 501 instead of 404 | done |
| C-02-003 | **DB + config:** migration `006`; seed writes `peoplecore_branches`; `tenants.py` flag + `adapter()`; settings (`peoplecore_*`, `held_retry_seconds`); Compose env; `.env.example` | 11 (SQL), 12 (grants), 19 (schema), 20 (index), 26 | `pytest -k "schema or hires_rls or grants or one_open"` passes; `docker compose up` applies 006 to the demo DB; `git status` shows `.env` untracked or absent | done |
| C-02-004 | **PeopleCore simulator:** `lock_state()`, `/api/lock`, `/api/directory/check`, `/api/hires` (201/200/409/422/423/401, idempotent per `hire_ref`), page with lock window, toggle, masked received hires | 06, 12 | `pytest tests/test_peoplecore_sim.py` passes; curl: no key → 401, lock on → 423 on write, 200 on check | done |
| C-02-005 | **Ports + outbound adapters:** `check_hire(…, hire_ref)`, `PeopleCoreDirectory` (missing → malformed → branch → hcm dup), `PeopleCoreHandoff` (→ `Delivery`), `AutoApprove`; `tests/test_adapters_no_db.py` | 03, 16, 19 (adapter), 29 | `pytest -k "adapter"` passes; the planted `import psycopg` makes it fail (copy-and-restore) | done |
| C-02-006a | **Core confirm + record offer:** `hires.confirm` / `record_offer` (lock the hire, save fields, approval, directory, savepoint + unique index → `queued` + `enqueue`, or `rejected`; `record_offer` corrects the candidate's in-progress hire, never inserts a second, `409` when it is queued/held/failed, a new hire after sent/cancelled); `MESSAGES`; the three new reason codes | 01 (queue), 02, 03, 05, 08 (double confirm), 15 (message text), 19, 20 (core), 22, 23, 30 (message + reason code) | `pytest -k "confirm or validate or duplicate or one_open"` passes for the rules; `test_no_core_branching` passes | done |
| C-02-006b | **Retry, Cancel + events:** `retry` / `cancel` as one conditional `update` each (`409` if the status moved), `outbox.reset`, events `handoff_failed`, `hire_retried`, `hire_cancelled` in the allowlist | 24 (core), 25 (core), 27 (core), 28 | `pytest -k "retry or cancel"` passes for the core cases; `test_no_core_branching` passes | done |
| C-02-007 | **Hand-off worker:** `outbox.HELD` / `hold(seconds=HELD_RETRY_SECONDS)`, `held` claimable, worker outcome; `hires.run_handoff` (read fresh, re-validate, send, delivered / held / re-rejected / failed) and `on_dead`; `Delivery.retryable` (set by the adapter; a permanent failure goes straight to `failed` in one attempt); `HireHandoff` registered | 01, 04, 07, 08, 09, 10 (DB), 21, 30, 31 | `pytest tests/test_handoff_core.py` passes; row 01's outbox tests still pass; `smoke_00.sh` passes | done |
| C-02-008 | **Hires pages + offer form:** `/hires` (masked IDs, reasons, 2 s polling while queued/held), Confirm form, Record accepted offer on the profile (re-shown in place, fixed messages, `303 /hires` only when valid), Retry / Cancel buttons on a failed hire, Hires nav by flag, `/v1/hires/{id}`, console `hire_id` redaction | 05 (form), 10 (access log), 11, 13, 15, 20 (one row on the list, console order), 24, 25, 27 (buttons, page text) | `pytest tests/test_handoff_web.py tests/test_access_log.py` passes | done |
| C-02-009 | **Clinic task 2:** `fixtures/clinic_task2_ids.md` (5 rows from the post-import pool, made by `make_fixtures.py`), `pii_scan` includes them, `seed --reset-hires` | 17, 18, 32 | `pytest tests/test_clinic_task2_ids.py tests/test_reset_hires.py tests/test_event_console.py` passes; rerunning `make_fixtures.py` leaves `git status` clean | done (H-02-009-1 open) |
| C-02-010 | **README + full run:** the simulator API and toggle, the hand-off flow and states, `--reset-hires`, the clinic sheet, `.env.example`; `scripts/proof_02.sh`; full suite on a clean volume; `scan_logs` | 14 + all (regression), 10 (logs) | `docker compose down -v && up --build -d`; `smoke_00.sh` passes; `pytest` all green; `scan_logs.py` exits 0 | done |

## Trace check
- [x] Every AC has a card: 01→006a, 007 · 02→006a · 03→005, 006a · 04→007 · 05→006a, 008 · 06→004 · 07→007 · 08→005, 006a, 007 ·
  09→007 · 10→007, 008, 010 · 11→003, 008 · 12→003, 004 · 13→002, 008 · 14→010 · 15→006a, 008 · 16→005 · 17→009 · 18→009 ·
  19→003, 005, 006a · 20→003, 006a, 008 · 21→003, 007 · 22→006a · 23→005, 006a · 24→006b, 007, 008 ·
  25→006b, 008 · 26→003 · 27→006b, 008 · 28→006b · 29→005 · 32→009 · 30→004, 005, 006a, 007, 008 · 31→007.
- [x] Every card names its ACs.
- [x] C-02-001 is the acceptance tests; C-02-002 sets the API contract before any handler.
- [x] It follows CLAUDE.md:
  - No new dependency (httpx is already allowed, and fixed +7 avoids `tzdata`). Postgres is still the queue. One new Compose
    service, `sims`, which Hoang asked for (Dec 4).
  - Outbound adapters get no DB connection; the core reads the hire. The simulator is `sim_role`-only, reached over HTTP.
  - National ID in POST bodies only; fixed messages; PII only in the PeopleCore request.
  - Held ≠ failure; a try counts only when the handler runs and isn't held.
- [x] No tenant names in `app/core/`: `hires.py` gets ports as arguments, and the flag and adapter lookup live in
  `tenants.py`, the web layer and `worker.py`.

## Human checks
Checks only a person in a real browser can do. A card with a browser step adds its checklist here with a blank `Result:`
line; when Hoang reports a result it is recorded on that line with the date (`Result: pass / fail: what was seen (YYYY-MM-DD)`).
A fail opens a FIX or reopens the card. At PROOF every result is copied into the PROOF log against its AC ids.

### C-02-004 PeopleCore simulator (steps: `docs/plan/cards/C-02-004.md`, "Human checks")
- **H-02-004-1** `http://localhost:8001/sim/peoplecore` shows the next lock window (23rd 00:00 → 25th 00:00 ICT) and the current state; the
  toggle switches `auto` / `on` / `off`; received hires show masked IDs and no names. ACs: AC-02-06, AC-02-12.
  Result: pass (window, state and toggle; Hoang, 2026-12-04). Masked IDs in received hires: pass (Hoang, 2026-12-04, checked with H-02-008-1).

### C-02-008 Hires pages + offer form (steps: `docs/plan/cards/C-02-008.md`, "Human checks")
- **H-02-008-1** Confirm the seeded valid hire: the row polls to `sent`; the console shows `hire_validated` then
  `handoff_sent`. Then reload `http://localhost:8001/sim/peoplecore`: the received hire shows a masked ID (`•••••••••925`) and no
  name (carried over from H-02-004-1). ACs: AC-02-01, AC-02-12.
  Result: pass (Hoang, 2026-12-04)
- **H-02-008-2** Confirm the 11-digit hire: "National ID must be 12 digits", the form still filled in, no ID in the
  address bar. ACs: AC-02-02, AC-02-15.
  Result:
- **H-02-008-3** Lock on → the lock-demo hire shows `held`; lock off → `sent` by itself. ACs: AC-02-04.
  Result:
- **H-02-008-4** As Silico Pod A: no Hires nav; a CB hire URL says "not found". ACs: AC-02-11.
  Result:
- **H-02-008-5** Lock on, Confirm a hire → `held`; `docker compose stop sims`; the hire turns `failed` with Retry and
  Cancel; `docker compose start sims`, lock off, Retry → `sent`. On another failed hire, Cancel → `cancelled`, and the
  candidate's page offers Record accepted offer again. ACs: AC-02-24, AC-02-25.
  Result:

### C-02-009 Clinic task 2 (steps: `docs/plan/cards/C-02-009.md`, "Human checks")
- **H-02-009-1** Sheet row 1 end to end (typo → lock on → fix → held → lock off → sent): the Hires list shows **one** row
  for that candidate, ending `sent`; the console shows the five events for one `hire_id`. Then `--reset-hires`; row 1
  works again and task 1's imports are still there. ACs: AC-02-17, AC-02-18, AC-02-20.
  Result: pass (Hoang, 2026-12-04)
- **H-02-009-2** After `--reset-hires`: the console's first line is `demo_reset`, nothing older shows, and a "show all" box appears; ticking it
  shows the older events and the box stays ticked through the 2 s polls; unticking goes back. ACs: AC-02-32.
  Result: pass (Hoang, 2026-12-04; the htmx 4 checkbox with `hx-include` works in a real browser)

## Verification (PROOF)
- `docker compose exec app pytest` (all green, count shown). `scripts/smoke_00.sh`.
- `scripts/proof_02.sh`: live curl against the demo DB, with `--reset-hires` before and after (memory rule: no
  hand-deleting rows).
  - Confirm valid → `GET /v1/hires/{id}` until `sent`. Bad CCCD → rejected. Lock on → held → off → sent.
  - Simulator: no key → 401.
  - Break-it: no cookie on every row-02 route; Silico → CB hire 404; recruiter → L9 hire 404.
- PII: `tests/pii_scan.py` over events and outbox; `docker compose logs --no-color app sims worker | … tests/scan_logs.py`
  exits 0, after the forms have been posted with valid and rejected IDs.
- PROOF log: every AC-02-01…29 with pass/fail and evidence, plus the Human check results with dates.

## PROOF log
Run on **2026-12-04**, branch `feat/02-payroll-handoff`, on a clean volume (`docker compose down -v && up --build -d`).

**Whole-row results**
- `scripts/smoke_00.sh`: PASS (AC-00-01).
- `docker compose exec app pytest`: **520 passed, 0 failed** (re-run with `-v`: 520 PASSED lines, no FAILED or ERROR).
- `scripts/proof_02.sh` (`--reset-hires` before and after): **ALL PASS**, 62 checks, plus the PII scan and `scan_logs` (0 found).
- Mutation checks, run live and undone: AC-02-14 and AC-02-16 (see their rows).
- Human checks: H-02-004-1, H-02-008-1, H-02-009-1, H-02-009-2 **pass** (Hoang, 2026-12-04).

**Approved Dec 4 (Hoang) with these four left open.** **Open (not a fail)**: H-02-008-2, H-02-008-3, H-02-008-4, H-02-008-5 haven't been run in a browser. Every AC they touch passes on automated tests and live
checks, and the rows above name the open human check; only the browser look is missing (008-4: no Hires nav as Silico; 008-5: the `failed` state with Retry and Cancel after
`docker compose stop sims`, which only tests have exercised).

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-02-01 | pass | 5 tests (test_hires_core, test_handoff_core, test_hires_handoff, test_handoff_web): Confirm → 200, `queued`, one outbox row with only `hire_id`, `hire_validated`, then `sent` in 5 s. Live: `proof_02.sh` §1 (valid hire → `sent`, outbox `done` after 1 attempt, 1 PeopleCore record, events `hire_validated > handoff_sent`). Human: H-02-008-1 pass (Hoang, 2026-12-04) |
| AC-02-02 | pass | 3 tests (test_hires_core, test_handoff_core): 11-digit ID → `rejected` `national_id_malformed`, 0 outbox rows, 0 simulator requests; a fixed ID → `sent`. Live: `proof_02.sh` §2. Human: **H-02-008-2 not yet run** |
| AC-02-03 | pass | 4 tests (test_hires_core, test_handoff_core): duplicate worker, `CB-XX-99`, spaces around a valid ID. Live: the directory read answers 200 while locked (`proof_02.sh` §3) |
| AC-02-04 | pass | 3 tests (test_hires_core, test_handoff_core, test_hires_handoff): `held`, one `handoff_held` over ≥3 rechecks, `attempts` 0, 0 records; lock off → `sent`. Live: `proof_02.sh` §3 (held, `attempts` 0, 0 PeopleCore records, page says "Waiting for the payroll lock to lift", then `sent` with events `hire_validated > handoff_held > handoff_released > handoff_sent`). Human: H-02-009-1 pass (2026-12-04) covered held → sent in the browser; **H-02-008-3 not yet run** |
| AC-02-05 | pass | 5 tests (test_hires_core, test_handoff_core): a duplicate of a queued or held ID → `national_id_duplicate_pending`, no outbox row; two concurrent confirms with one ID → one wins. Live: `proof_02.sh` §2 (rejected hire has 0 outbox rows) |
| AC-02-06 | pass | 9 tests (test_peoplecore_sim): the four boundary instants under `auto`, `on`/`off` override, `423` while locked, directory reads work. Live: `proof_02.sh` §4 and §3. Human: H-02-004-1 pass (Hoang, 2026-12-04) |
| AC-02-07 | pass | 2 tests (test_handoff_core, test_hires_handoff): a held hire whose ID appears in PeopleCore meanwhile → `rejected` `national_id_duplicate_hcm` on release, nothing sent |
| AC-02-08 | pass | 7 tests (test_hires_core, test_handoff_core, test_hires_handoff): double Confirm → 409 with 1 outbox row; crash after the simulator accepted → retry replays the same key, 1 worker, `attempts` 2 |
| AC-02-09 | pass | 3 tests (test_handoff_core, test_hires_handoff): closed port over real HTTP → 3 tries at ~0/1/3 s → outbox `dead`, hire `failed`, `handoff_failed` `retries_exhausted`; a `423` never counts |
| AC-02-10 | pass | 3 tests (test_handoff_core, test_handoff_web, test_hires_handoff) plus the final PII scan (test_zz_no_pii_in_events). Live: `proof_02.sh` §6: 35 events and 5 outbox rows scanned against every name, email, phone and national ID in the DB, including the clinic sheet's: 0 found; `scan_logs` over `app sims worker` logs, which by then include the forms Hoang posted in the browser (rejected and valid IDs): 1088 lines, 871 values, 0 found. (An earlier run on the empty-import DB: 0 found as well) |
| AC-02-11 | pass | 3 tests (test_handoff_web). Live: `proof_02.sh` §5: no cookie → 401 on all 7 row-02 routes; Silico Pod A → 404 on `/hires`, `/v1/hires/<CB hire>`, status, retry, cancel; recruiter → 404 on an inserted L9 hire (`/v1/hires`, confirm) and the Hires page doesn't list it; HR exec → 200. Human: **H-02-008-4 (no Hires nav as Silico) not yet run** |
| AC-02-12 | pass | 8 tests (test_peoplecore_sim): wrong or no key → 401, `pragmati_app` / `pragmati_worker` have no grants on `sim_*`. Live: `proof_02.sh` §4 (no key, wrong key, no cookie, bad mode 422, no 12-digit number on the simulator page). Human: masked `•••••••••925`, no name: H-02-008-1 pass (2026-12-04) |
| AC-02-13 | pass | 1 test (test_handoff_web): exactly five keys, no national ID. Live: `proof_02.sh` §1 prints the five keys (`attempts hire_id outbox_status reason status`) |
| AC-02-14 | pass | test_no_core_branching.py: 6 tests pass (`app/core/` holds no tenant name, PeopleCore, VN-PaySync, Bench ERP or payroll). Mutation check, run live: a planted `X = "carbon_bank"` in `app/core/zz_planted.py` made `test_core_branching_none_in_app_core` fail (1 failed, 5 passed); file removed, 6 pass again. The Hires nav and routes follow `hire_handoff` in `tenants.py` (Silico → 404, `proof_02.sh` §5) |
| AC-02-15 | pass | 5 tests (test_handoff_web, test_hires_core): valid offer → 303 to `/hires` with no ID, 11 digits → 200 form with the field kept and the fixed message. Human: H-02-009-1 pass (2026-12-04): typo shown as "National ID must be 12 digits", form filled in, no ID in the address bar. **H-02-008-2 not yet run** |
| AC-02-16 | pass | test_adapters_no_db.py: 6 tests pass. Mutation check, run live: a planted `import psycopg` in `app/adapters/carbon_bank/zz_planted.py` made `test_adapters_outbound_never_touch_the_database` fail (1 failed, 5 passed); the planted file (a new one) was deleted, 12 pass again with test_no_core_branching |
| AC-02-17 | pass | test_clinic_task2_ids.py: 4 tests (5 rows, IDs unused and unique, typos drop one digit, steps in order, each name one visible `standard` candidate after the three imports). Human: H-02-009-1 pass (Hoang, 2026-12-04), sheet row 1 end to end |
| AC-02-18 | pass | test_reset_hires.py: 1 test (2 task runs + a seeded send → reset → 3 seeded hires `accepted`, 0 `hire.handoff` rows, 0 hand-off workers, lock `auto`, imports/notes/submittals unchanged, row 1 runs again). Live: `proof_02.sh` §7 after a real run: removed 4 hires, 2 outbox rows, 2 workers. Human: H-02-009-1 pass (reset, imports and row 1 intact) |
| AC-02-19 | pass | 3 tests (test_hires_core, test_handoff_core): NULL `national_id` / `branch_code` accepted by the schema; Carbon Bank rejects them (`national_id_missing`, `branch_code_missing`) with no simulator request |
| AC-02-20 | pass | 7 tests (test_handoff_web, test_hires_core): typo → lock on → fix → held → lock off → sent is one hire; a second offer while held → 409; a second insert fails on `hires_one_open_per_candidate`; console order. Human: H-02-009-1 pass (2026-12-04): one row for the candidate ending `sent`, the five events for one `hire_id` |
| AC-02-21 | pass | 2 tests (test_handoff_core, test_hires_handoff): real-time worker, lock off → `sent` within 5 s with `attempts` 1. Live: `proof_02.sh` §3 (sent within 5 s of lock off; 1 try, 1 record) |
| AC-02-22 | pass | 3 tests (test_handoff_core, test_hires_core): a `sent` hire's candidate gets a new hire with a new ID, sent in turn |
| AC-02-23 | pass | 2 tests (test_handoff_core, test_hires_core): the same ID after `sent` → `rejected` `national_id_duplicate_hcm`, no outbox row |
| AC-02-24 | pass | 12 tests (test_hires_retry_cancel, test_handoff_core, test_hires_handoff, test_handoff_web): 3 failed tries → Retry → same outbox row `pending`, `attempts` 0, `hire_retried`, then sent once; 409 when not `failed`; Silico 404; no cookie 401. Live: `proof_02.sh` §2 (Retry on rejected and sent → 409). Human: **H-02-008-5 not yet run** |
| AC-02-25 | pass | 5 tests (test_hires_retry_cancel, test_handoff_core, test_handoff_web): `failed` → Cancel → `cancelled`, `hire_cancelled`, a new hire can follow. Live: `proof_02.sh` §2 (Cancel on a rejected hire → `cancelled`). Human: **H-02-008-5 not yet run** |
| AC-02-26 | pass | 1 test (test_handoff_core): `HIRE_IN_PROGRESS` equals the status list parsed from `pg_get_indexdef` of the live index |
| AC-02-27 | pass | 9 tests (test_hires_retry_cancel, test_handoff_core, test_handoff_web): Cancel from `accepted` and `rejected`; `queued` and `held` rows say "Sent to PeopleCore, contact HR to reverse" with no Cancel button. Live: `proof_02.sh` §2 (Cancel on a sent hire → 409) |
| AC-02-28 | pass | 4 tests (test_hires_retry_cancel, test_handoff_core): Cancel waits on a row lock held by a Confirm in flight, then answers 409; the hire stays `queued` |
| AC-02-29 | pass | 1 test (test_handoff_core): over a full hand-off no adapter request carries `at`, and no outbound adapter's source sets one |
| AC-02-30 | pass | 13 tests (test_peoplecore_sim, test_handoff_core, test_hires_core, test_hires_handoff): same `hire_ref`, other details → 409 `hire_ref_conflict`, first record untouched, no value echoed; same body, new key → 200 original; ends on the first attempt |
| AC-02-31 | pass | 23 tests (test_handoff_core, test_hires_handoff): `Delivery.retryable` per status (503/429 → 3 tries, 401/422 → 1 try with no backoff), checked over real HTTP; every adapter sets it (source scan, AC-02-16) |
| AC-02-32 | pass | test_reset_hires.py (one `demo_reset`, `carbon_bank`, counts only, no event deleted) and test_event_console.py (3 tests: starts at the latest reset and `?all=1` lifts it; no toggle without a reset; `hx-include` on the panel). Live: `proof_02.sh` §7 (one event added, the console starts at `demo_reset`, "show all" offered, `?all=1` shows older events). Human: H-02-009-2 pass (Hoang, 2026-12-04) |

**Fails:** none. **Not covered by anything run so far:** the browser look at H-02-008-2 to 008-5 (above); the clinic task run for rows 2–5 of the sheet (row 1 passed by hand; every row's data is checked by `test_clinic_task2_ids.py`).
