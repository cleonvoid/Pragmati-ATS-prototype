# SPEC-02: Payroll-safe hand-off (CB-F9)

**Status:** Approved  <!-- Draft → Approved → Building (C-02-00X) → Proof → Done -->
**Intent:** INTENT-02 · **Mode:** fast lane (INTENT + SPEC in one STOP)

Already decided (CLAUDE.md Rules, Dec 3; reworded Dec 4 at this STOP): the outbox row stores only `hire_id`. **The core
reads the hire fresh at send time and passes it to the adapter.** Inbound adapters open the transaction and set tenant
context (Week 2: "tenant context set per transaction at the inbound port"). **Outbound adapters never receive a database
connection.** The
PeopleCore request may carry the name and national ID and is left out of the PII scan. A test proves those values appear
only in that request.

Decided Dec 4 at this STOP (Hoang): (1) keep the Record accepted offer form, with the national ID in the POST body only,
never in a URL; errors name the problem and never echo the value; a rejected form is re-shown filled in; the form is in
the PII and log checks. (2) Core reads, adapters get no DB connection (above), with a test like the no-core-branching
one. (3) `hire_handoff` in `tenants.py` means "this tenant's hand-off adapters exist", not "a Carbon Bank feature"
(see "Note for row 03"). Validation runs at once, even during the lock (reads are allowed), and runs again just
before each send. A rejected hire never reaches the outbox. CCCD = exactly 12 digits (ASSUMPTION). Lock = the 23rd,
00:00 ICT, for 48 h (ASSUMPTION), plus a demo toggle. `423` → `held`, not a failure. Retries 1 s / 2 s → `dead` after 3.

At approval (Dec 4, Hoang): (4) **HCM columns are decided now, as the Week 2 ADR says:** `hires.national_id` and
`branch_code` are **nullable** in the schema. `PeopleCoreDirectory` requires and validates them for Carbon Bank;
`NoHcmDirectory` doesn't need them. This is **ADR-2026-001 superseding ADR-2022-014 ("NOT NULL HCM keys removed")**: the
rigid HCM keys in the core schema were one root cause of CB-F9's FK rejections, and the client's own rules now live in its
adapter. (5) The adapter rule is worded as above; the test stays as written. (6) `PEOPLECORE_API_KEY` goes in
`.env.example` with a dummy value (there is no `.env.example` yet; this row adds it). The real `.env` stays out of git
(`.gitignore` already lists it).

**Change (Dec 4, before PLAN-02, Hoang): one open hire per candidate.** `hires.status` gains `cancelled` (nothing sets it in
row 02; it is reserved for a later cancel flow and is the only status that frees the candidate). A partial unique index
`hires_one_open_per_candidate` on (`tenant_id`, `candidate_id`) where status <> `cancelled` makes the database refuse a
second hire. The corrected form on the candidate page updates the existing hire through its Confirm step and never inserts
a new one: `rejected` → validated → `queued` → `held` or `sent`. The history isn't lost, because each rejection emits
`hire_rejected` with its reason code, so the console shows typo → fix → held → sent for one `hire_id`. FR-02-07, Data, the
API contract and the edge cases are changed; AC-02-20 is new.

**Change (Dec 4, before C-02-001, Hoang):** (1) **Held rows** are parked with `next_try_at = now() + HELD_RETRY_SECONDS`
(default **2 s**, an env setting listed in `.env.example`), and the try is not counted. New AC-02-21: after the lock is
turned off, the held hire is sent within 5 s. (2) **The simulators run as their own Compose service, `sims`**: the same
image, serving only the simulator routers (`uvicorn app.sims.main:app`, port **8001**; the paths stay `/sim/peoplecore/…`).
Adapters call it by URL from settings (`PEOPLECORE_URL`, default `http://sims:8001/sim/peoplecore`). The app no longer
serves simulator routes, so the confirm request no longer calls its own server. **Tests** go over real HTTP to a sims
process the test session starts from the same entry point, on `127.0.0.1:8101` with `DB_NAME=pragmati_test`. There are no
direct calls into simulator code, and the demo DB is never touched (Hoang chose this over the Compose service, which is
wired to the demo DB). The simulator page keeps the persona JWT (shared `DEV_JWT_SECRET`; the browser sends the localhost
cookie to port 8001 too). This replaces build-plan's "small FastAPI routers in the same app" for the simulators.

**Change (Dec 4, during C-02-001, Hoang): only in-progress hires block, and a failed hire has a way out.** The index
`hires_one_open_per_candidate` covers only the in-progress statuses, held in **one named constant**
`HIRE_IN_PROGRESS = ('accepted', 'rejected', 'queued', 'held', 'failed')` in `app/core/hires.py`. The migration's index
uses the same list, and a test checks they match. `sent` and `cancelled` don't block, so a candidate whose hire was sent can
get a new one (Silico's re-placement cycle in row 03). For Carbon Bank, a second hire with an ID that is already a
PeopleCore worker is still rejected by `PeopleCoreDirectory`. A `failed` hire gets two buttons on the Hires page:
**Retry** (back to `queued`, its outbox row back to `pending` with `attempts` reset to 0; emits `hire_retried`) and
**Cancel** (to `cancelled`; emits `hire_cancelled`; the candidate is then free for a new hire). Both run in the
recruiter's own tenant under RLS. Confirm is no longer allowed from `failed`. The "PeopleCore down" tests point
`PEOPLECORE_URL` at a closed port (real HTTP, no fake transport). New ACs: AC-02-22 to AC-02-26.

**Change (Dec 4, after C-02-001, Hoang):** (1) `?at=` on `GET …/api/lock` is approved, on the simulator only. No
adapter ever sends it (AC-02-29). (2) **Cancel** is allowed from `accepted`, `rejected` and `failed`. A `queued` or
`held` hire shows "Sent to PeopleCore, contact HR to reverse" instead of a Cancel button. Cancel and Retry change the hire in
**one conditional statement** (`update … where id = … and status = any(<allowed>) returning …`), so they can't race the
worker or a Confirm: if the status has moved on, nothing changes and the answer is `409`. The worker's own hire updates are
conditional on `queued` / `held` in the same way. New ACs: AC-02-27 (Cancel states and page text), AC-02-28 (the race),
AC-02-29 (no `at` from an adapter).

**Change (Dec 4, during C-02-005, Hoang): the simulator replays an Idempotency-Key** (refined the same day, see the end of this paragraph). `POST …/api/hires` with an
`Idempotency-Key` it has seen and the **same body** answers `200` with the original result and stores no second worker. The
same key with a **different body** answers `409` (a code, no value). The simulator keeps the start date too, so it can tell
(migration `007_sim_idempotency.sql`: `sim_peoplecore_workers.start_date` and a unique index on `idempotency_key`; 006 is
not edited). A new key for an already-received `hire_ref` still answers `200` (a re-confirmed round). `PeopleCoreHandoff`
already counted `200` as delivered. AC-02-08's crash case now also checks that the retry was try 2 and that PeopleCore
holds exactly one worker for the `hire_ref`.
**Refinement (Dec 4, before C-02-006a, Hoang): the `hire_ref` decides, whatever the key.** The same `hire_ref` with the same
body → `200` with the original result; with a **different body** → `409` with the code **`hire_ref_conflict`**. A key already
used for another hire → `409` `idempotency_key_reused`. `PeopleCoreHandoff` treats a `409` as `failed` with the simulator's
code as `detail` (so `hire_ref_conflict`). A `409` is a 4xx, so it is **permanent** (next paragraph): no retries, the hire is `failed` on the first attempt with the reason **`hire_ref_conflict`**, and the Hires page says
**"Already in PeopleCore with different details, contact HR"**. New reason code in the `emit()` allowlist; new AC-02-30.

**Change (Dec 4, before C-02-007, Hoang): a `Delivery` says whether a failure is worth retrying.** `Delivery` gains
`retryable: bool`, **set by the adapter** (the core never reads HTTP statuses): a timeout, an unreachable host, a `5xx` and a
`429` are **retryable**; any other failed answer (every other `4xx`, e.g. `400`, `401`, `404`, `409`, `422`) is
**permanent**. The worker retries only retryable failures (1 s, 2 s, then `dead` after 3 tries, as before). A permanent
failure **goes straight to `failed`** with its code, using **one attempt**: the outbox row is `dead` at once with
`attempts = 1`, the hire is `failed`, and `handoff_failed` is emitted. The hire's reason is the adapter's code when it is on
the fixed reason list (`hire_ref_conflict`), else `http_error`. A `423` is still a hold, not a failure, and never counts a
try. Row 03's `BenchErpEvents` sets the same flag, so a signature rejected with `401` or a malformed event with `422` is not
retried against the Bench ERP either. CLAUDE.md's "3 attempts for every outbox row" gets one exception for this (new rule,
same date). New AC-02-31; AC-02-30 now ends on the first attempt.

**Change (Dec 4, before C-02-007, Hoang): no default for `retryable`, and the core never names a client's system.**
(1) `Delivery.retryable` has no default: every adapter sets it, and a missing value fails a test (the 3xx-is-permanent
choice and the CLAUDE.md line stay). (2) Messages in `app/core/` are **templates** with a `{system}` slot and never name
PeopleCore, VN-PaySync, Bench ERP or payroll. Each tenant's config has `handoff_system_name` ("PeopleCore" for Carbon Bank,
"Bench ERP" for Silico); `hires.describe(code, system)` fills it, and the web layer and worker pass
`tenants.system_name(tenant_id)`. `tests/test_no_core_branching.py` also searches `app/core/` for those four words. What the
search found and was fixed: the messages naming PeopleCore, the reason code `payroll_locked` (now **`system_locked`**), the
conflict code `hire_with_payroll` (now `hire_handed_off`), and comments. Two texts change for that reason, for Carbon Bank:
"Sent to payroll, contact HR to reverse" → **"Sent to PeopleCore, contact HR to reverse"**. The other texts read as before.
(The held text first became "Waiting for PeopleCore to accept hand-offs again"; see the next change.) New message for a permanent
failure with no code of its own: `http_error` = "{system} refused this hand-off, contact HR".

**Change (Dec 4, before C-02-008, Hoang): the held text comes back, through config.** Each tenant's config also has
`held_reason_label` ("the payroll lock" for Carbon Bank, "the Bench ERP" for Silico), and the held message is the template
**"Waiting for {held_reason_label} to lift"**. Carbon Bank sees "Waiting for the payroll lock to lift" again, and the core
still names no client word. `tenants.message_names(tenant_id)` returns both words, and the web layer renders with
`describe(code, **message_names(tenant_id))`. "Sent to PeopleCore, contact HR to reverse" stays.

**Change (Dec 4, before C-02-009, Hoang): `held_reason_label` becomes `held_message`.** Each tenant's config holds the whole held
text, not a word to slot into a template: Carbon Bank "Waiting for the payroll lock to lift", Silico "Waiting for the Bench ERP to
accept hand-offs again". The core's message is `system_locked` = `"{held_message}"`; `message_names` returns `system` and
`held_message`. Carbon Bank's text is unchanged. (The `held_reason_label` entry above is the earlier wording.)

**Change (Dec 4, after C-02-009, Hoang): `--reset-hires` writes a `demo_reset` event, and the console starts there.** The reset
emits `demo_reset` {`hires`, `outbox_rows`, `workers`: counts removed} for `carbon_bank` (the tenant whose hand-off data it clears), in
the same transaction. `GET /events/recent` shows only events from the latest `demo_reset` of the viewer's tenant on (that event is
the first line), unless `?all=1`; the panel's "show all" checkbox (shown only once a reset exists) sends it with every poll through
`hx-include`. Nothing is deleted and stored events are unchanged. New AC-02-32. Row 03 extends the reset to Silico's placements.

CLAUDE.md Rules win over anything here.

**Change note (Dec 4, 2026): AC-02-11 and FR-02-07 superseded in part by SPEC-03 / C-03-005: Silico now has hires.**
SPEC-03 FR-03-05 turns Silico's `hire_handoff` on (its adapters, `NoHcmDirectory` and `BenchErpEvents`, now exist), so:
- AC-02-11's "Silico Pod A → `/hires` `404`, no Hires nav" no longer holds. What still holds: Silico sees no Carbon Bank
  hire (not on its own `/hires`, which answers `200`; `404` on that hire's URLs, including `/v1/hires/<CB hire>`).
  Checked by `tests/test_handoff_web.py::test_hires_access_silico_sees_no_carbon_bank_hire` and `scripts/proof_02.sh`.
- FR-02-07's "shown by the same config flag" now shows a form on Silico profiles too: "Record placement (client
  confirmed)", start date only (SPEC-03 FR-03-05, built in C-03-006, tested by
  `tests/test_placement_lock.py::test_elsewhere_placements_nav_and_form_for_silico`). Carbon Bank's form is unchanged.
The rows below keep their original text; this note says what changed.

**Change note (Dec 12, 2026, full-app only): FR-02-07 amended by FIX-10.** Carbon Bank's offers need approval (row 12), so
its profile no longer shows the "Record accepted offer" form: the Hire tab points to the offer flow, and the hire is
created when an approved, sent offer is accepted (`offers.accept` → `hires.record_offer`). Decided by the tenant's
ApprovalPort having offer steps, not by its name; Silico keeps "Record placement". Known limit KL-F10-01: the
`POST /candidates/{id}/hires` route still accepts a Carbon Bank hire (planned fix B-61). Main is unchanged.

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-02-01 | **Hires page** `/hires`: this tenant's hires (RLS) with candidate name, branch, start date, national ID **masked** (`•••••••••925`), status and reason. It is shown only for a tenant whose config has `"hire_handoff": True` in `app/config/tenants.py`. The flag means "this tenant's hand-off adapters exist" (today Carbon Bank; Silico from row 03), so the core never names a client. Header nav gains **Hires** for those tenants. Rows that are `queued` or `held` poll their status every 2 s. | OUT-02-01 |
| FR-02-02 | **Confirm hire** (`POST /hires/{id}/confirm`, form `national_id`, `branch_code`, `start_date` prefilled from the hire, so the same form fixes a rejected one). Allowed from `accepted` or `rejected` (a `failed` hire uses Retry or Cancel, FR-02-13). In **one transaction**: save the fields → ~~`ApprovalPort.is_approved` (`AutoApprove`: yes)~~ (removed by FIX-07, Dec 12: approval lives at the offer stage, row 12) → validate (FR-02-03) → either `rejected` + reason (emits `hire_rejected`; **no outbox row**) or `queued` + one outbox row `hire.handoff` with payload `{"hire_id"}` and key `handoff:<hire_id>:<round>` (emits `hire_validated`). `round` goes up by 1 on each confirm that queues. | OUT-02-01, OUT-02-02 |
| FR-02-03 | **Validation, in this order, first failure wins:** (0) required by `PeopleCoreDirectory`: national ID present → else `national_id_missing` ("National ID is required"); branch code present → else `branch_code_missing` ("Branch code is required"); (1) CCCD: trimmed, exactly 12 digits (`^[0-9]{12}$`) → else `national_id_malformed`; (2) branch code is known to PeopleCore → else `branch_code_unknown`; (3) the national ID is not on another PeopleCore worker → else `national_id_duplicate_hcm`; (4) no other hire in this tenant with that national ID is `queued` or `held` → else `national_id_duplicate_pending`. (0)–(3) are `HcmDirectoryPort.check_hire` (`PeopleCoreDirectory`, one HTTP read to the simulator, allowed during the lock). (4) is the core, enforced by a **partial unique index**, so two confirms at the same moment can't both pass (it skips a NULL ID). `NoHcmDirectory` (row 03) returns valid with or without these fields. New reason codes `national_id_missing` and `branch_code_missing` join the `emit()` allowlist. | OUT-02-02 |
| FR-02-04 | **Hand-off handler** in the core (`app/core/hires.py`, outbox kind `hire.handoff`, registered in `app/worker.py`). It runs as `system` in the hire's tenant. It **reads the hire fresh** (`hires` + the candidate's name) by the `hire_id` in the payload, **re-validates** it through the tenant's `HcmDirectoryPort` (FR-02-03 steps 1–3; its own earlier record in PeopleCore is not a duplicate), then passes the hire, in memory, to the tenant's `HiringEventsPort.send` (`PeopleCoreHandoff`). The adapter `POST`s it to the PeopleCore simulator with header `Idempotency-Key: handoff:<hire_id>:<round>` and returns a `Delivery`; it never touches the database. The core turns the `Delivery` into states and events. Results: **delivered** → hire `sent`, outbox `done`, `handoff_sent` (`attempts`, `latency_ms`), and `handoff_released` first if the hire had been held. **Re-validation fails** → hire `rejected` + reason, outbox `done`, nothing sent, `hire_rejected`. **423 Locked** → FR-02-05. **A retryable failure** (`Delivery.retryable`: timeout, unreachable, 5xx, 429) → an ordinary failed try (1 s / 2 s backoff). After 3 tries the row is `dead` and the hire `failed`, which emits `handoff_failed` (`retries_exhausted`). **A permanent failure** (any other 4xx, `retryable = false`) → no retry: the row is `dead` at once with `attempts = 1`, the hire `failed`, `handoff_failed` with the adapter's code as the reason (`hire_ref_conflict`; any other code → `http_error`); the recruiter then uses Retry or Cancel (FR-02-13). | OUT-02-01, OUT-02-03 |
| FR-02-05 | **Held:** on `423` the outbox row becomes `held` and gives its try back (`attempts` unchanged, a new client-neutral `outbox.hold()`), with `next_try_at = now() + HELD_RETRY_SECONDS` (env, default 2 s). The hire becomes `held` and `handoff_held` (`system_locked`) is emitted **once per hold**, not on every recheck. The worker claims due `held` rows like `pending` ones, so a held hire goes out by itself within 5 s of the lock lifting (AC-02-21). A held row never goes `dead` because of the lock. | OUT-02-03 |
| FR-02-06 | **PeopleCore + VN-PaySync simulator** (`app/sims/peoplecore.py`, served by its own Compose service **`sims`**: same image, `uvicorn app.sims.main:app` on port 8001, only simulator routers plus `/healthz`; DB role `sim_role`, `sim_*` tables only; the app and worker reach it over HTTP with httpx at `PEOPLECORE_URL`, default `http://sims:8001/sim/peoplecore`). API (bearer `PEOPLECORE_API_KEY`): `GET …/api/lock`, `POST …/api/directory/check` (read; works while locked), `POST …/api/hires` (write; `423` while locked; idempotent per `hire_ref`). **Lock:** `auto` = locked from the 23rd 00:00 ICT for 48 h each month; the override in `sim_settings.payroll_lock_override` is `auto` / `on` / `off`. Page `/sim/peoplecore`: the current lock state, the next window, the toggle, and the received hires (hire ref, **masked** national ID, branch, received time; no names). | OUT-02-03 |
| FR-02-07 | *(Silico part superseded Dec 4: see the change note above.)* **Record accepted offer** on the candidate profile (shown by the same config flag): form `national_id`, `branch_code` (a select from `branches`), `start_date`, sent as a **POST body only** → **one open hire per candidate**: no hire yet → creates one (`accepted`) and runs Confirm at once (validate at offer time, to-be n2); the candidate's in-progress hire is `accepted` / `rejected` → the form **updates that hire through its Confirm step** and never inserts a second; it is `queued` / `held` → `409` fragment "This candidate already has a hire that is queued or held"; it is `failed` → `409` fragment "This candidate's hire failed to send: retry or cancel it on the Hires page"; nothing changes. A candidate whose hires are all `sent` or `cancelled` gets a **new** hire (re-placement); for Carbon Bank, `PeopleCoreDirectory` still rejects an ID that is already a PeopleCore worker ("This ID is already on a PeopleCore worker"). Status path for one hire: `rejected` → validated (`hire_validated`; stored as `queued`, shown as "validated · queued") → `held` or `sent`. Valid → `303 /hires` (the redirect URL holds no ID). Rejected or a bad field → the form fragment is **re-shown in place** (`200`, or `422` for a bad date) with the fields filled in for the recruiter to fix, and a fixed message that names the problem and never repeats the value: "National ID must be 12 digits", "This branch code isn't in PeopleCore's branch list", "This ID is already on a PeopleCore worker", "This ID is already on a hire that is queued or held", "Start date must be a date". The Hires page's Confirm form uses the same messages. A rejected offer is kept as a `rejected` hire, so it appears on `/hires` too, as the same single row after it is fixed. | OUT-02-01, OUT-02-02 |
| FR-02-08 | `GET /v1/hires/{id}` returns `{"hire_id", "status", "reason", "outbox_status", "attempts"}` for curl and PROOF (no name, no national ID). | OUT-02-01 |
| FR-02-09 | Events and the console: `emit()` allowlist gains `handoff_failed` {hire_id, outbox_id, reason}, `hire_retried` {hire_id, outbox_id} and `hire_cancelled` {hire_id}. The existing `hire_validated`, `hire_rejected`, `handoff_sent`, `handoff_held` and `handoff_released` entries are used as they are. The console (FR-01-11) also shows a `hire_id` the viewer can't read as **`hidden`**. | OUT-02-01, OUT-02-02 |
| FR-02-11 | **Clinic task 2 sheet** `fixtures/clinic_task2_ids.md`: five rows, one per participant. Each row has the name of a candidate who exists after clinic task 1's three imports and has no hire, a valid 12-digit ID, and an 11-digit typo of that same ID (one digit dropped). The IDs are obviously fake and never collide with seeded PeopleCore workers, seeded hires or each other. `tests/test_clinic_task2_ids.py` checks all of that: after importing the three fixtures as the CB recruiter, each name is exactly one visible `standard` candidate with no hire; each valid ID matches `^[0-9]{12}$` and is unique and unused; each typo is 11 digits. **Recruiter's task 2 (order decided Dec 4):** Record accepted offer with the typo → rejected at once → turn the payroll lock **on** in `/sim/peoplecore` → fix the ID in the re-shown form → validated, then `held` → turn the lock **off** → released and `sent`. One candidate, one ID, and every state appears once. The three seeded hires stay for Hoang's own walkthrough, and the duplicate-during-lock demo (flow 4) goes in Hoang's script, not the recruiters' task. | OUT-02-02, OUT-02-03 |
| FR-02-12 | **Scoped reset** `python -m app.seed --reset-hires`: in one transaction, as the migration superuser like `--reset`, delete every `hires` row and every `hire.handoff` outbox row; in the simulator, delete the received workers (`hire_ref` not null) and set `payroll_lock_override` back to `auto`; then re-insert the three seeded hires as `accepted`. Candidates, imports, notes, submittals, seeded PeopleCore workers and stored `events` are untouched, so task 1's imports survive between participants. Prints counts only. | OUT-02-01 |
| FR-02-13 | **Retry and Cancel** (Hires page buttons, `POST /hires/{id}/retry`, `POST /hires/{id}/cancel`, under the recruiter's tenant RLS). **Retry**, only from `failed`: hire → `queued`; its dead outbox row → `pending`, `attempts = 0`, `last_error` cleared, `next_try_at = now()` (same key: the simulator dedupes by `hire_ref`); emits `hire_retried` {hire_id, outbox_id}. The worker re-validates before sending, as always. **Cancel**, from `accepted`, `rejected` or `failed`: hire → `cancelled` (frees the candidate); emits `hire_cancelled` {hire_id}. A `queued` or `held` row shows **"Sent to PeopleCore, contact HR to reverse"** and no Cancel button; a `sent` or `cancelled` row shows neither. Each is **one conditional statement** (`update hires set status = … where id = %s and status = any(%s) returning id`): if a Confirm or the worker moved the hire first, it waits for that row lock, re-reads the status, changes nothing and answers `409`. The `emit()` allowlist gains both events. | OUT-02-01, OUT-02-03 |
| FR-02-10 | Ports refined (allowed by `app/ports/__init__.py`): `HcmDirectoryPort.check_hire(national_id, branch_code, hire_ref)` (`hire_ref` lets re-validation recognise its own record). `HiringEventsPort.send(event_type, payload, idempotency_key)` keeps its signature and returns `Delivery(status, latency_ms, detail, retryable)`, where `retryable` is set by the adapter for a `failed` delivery (Dec 4: timeout, unreachable, 5xx, 429 → true; other 4xx → false). `retryable` has **no default**: every adapter sets it on every `Delivery` (`False` for delivered and held), a missing value is a `TypeError`, and `tests/test_adapters_no_db.py` reads the adapters' source for it; for `hire.handoff` the payload is the hire the core just read (`hire_id`, `candidate_id`, `full_name`, `national_id`, `branch_code`, `start_date`), in memory only. Built here: `PeopleCoreDirectory`, `PeopleCoreHandoff` (`app/adapters/carbon_bank/`), `AutoApprove` (`app/adapters/auto_approve.py`). `NoHcmDirectory` and `BenchErpEvents` are not built here. New test `tests/test_adapters_no_db.py`, like the no-core-branching test: it fails if any **outbound** adapter module (everything under `app/adapters/` except `inbound/`) imports `psycopg` or `app.db`, or has a parameter named `conn`. Inbound adapters (REST API, unified import) own their transactions by design and are not scanned. | OUT-02-01 |

## Data (migration `db/migrations/006_payroll_handoff.sql`)
| Table / change | Columns | RLS |
| --- | --- | --- |
| `hires` | `status` check ∈ `accepted` / `rejected` / `queued` / `held` / `sent` / `failed` / `cancelled` (seeded rows stay `accepted`; Cancel sets `cancelled`); **partial unique index `hires_one_open_per_candidate`** (`tenant_id`, `candidate_id`) where status in `HIRE_IN_PROGRESS` (`accepted`, `rejected`, `queued`, `held`, `failed`): one in-progress hire per candidate; `sent` and `cancelled` don't block. The list lives once in `app/core/hires.py`; the migration repeats it and a test compares the index definition with the constant; **`national_id` and `branch_code` become nullable** (`drop not null`; ADR-2026-001 supersedes ADR-2022-014: NOT NULL HCM keys removed; the client's adapter decides what it requires); new `reason` (a reason code), `round` int default 0, `validated_at`, `sent_at`, `updated_at`; **partial unique index** (`tenant_id`, `national_id`) where status ∈ (`queued`, `held`). `branch_code` keeps no FK, so a bad code comes back as a rejection, not a DB error. | **tightened:** tenant AND the candidate is visible (`exists (select 1 from candidates c where c.id = candidate_id)`), the same pattern as `candidate_sources`. So a recruiter can't read an `exec_band_L9` candidate's hire or national ID. |
| `outbox` | new kind `hire.handoff`; payload `{"hire_id"}` only; status `held` (already allowed) is now used | tenant (unchanged) |
| `sim_peoplecore_workers` | new `hire_ref` uuid (null for seeded workers), `idempotency_key`, `received_at`; from migration 007 (Dec 4): `start_date`, and `idempotency_key` unique | none (sim table; `sim_role` only) |
| `sim_settings` | `payroll_lock_override` ∈ `auto` / `on` / `off` (seeded `auto`); new key `peoplecore_branches` = the 42 seeded branch codes (PeopleCore's own list, since `sim_role` can't read `branches`) | none |
| grants | no new ATS tables; `pragmati_app` / `pragmati_worker` still have none on `sim_*` | |
| `app/config/tenants.py` | `"hire_handoff": True` (Carbon Bank) / `False` (Silico until row 03). Meaning: this tenant's hand-off adapters exist. | |

**Note for row 03 (and PLAN-02 risk 8):** Silico placements go through the **same** hires core, outbox and
`HiringEventsPort` (with `BenchErpEvents` and `NoHcmDirectory`), and Silico's `hire_handoff` flips to `True`. There is no
separate placement path. Row 02 must therefore keep `app/core/hires.py` client-neutral. The HCM columns are already
nullable (decision 4), so row 03 needs no schema change to `hires` for Silico.

## Flows
1. **Confirm a seeded hire (clinic task 2):** `/hires` → the valid hire → **Confirm** → `queued` → (worker, ≤ 1 s) re-validate →
   `POST` to PeopleCore → `sent` → the row stops polling. `/sim/peoplecore` lists it.
2. **Rejected (failure path):** the 11-digit hire → **Confirm** → `rejected` "National ID must be 12 digits". The form stays
   open with the fields → the recruiter fixes the ID → **Confirm** → flow 1.
3. **Payroll lock (failure path):** `/sim/peoplecore` → lock **on** → `/hires` → lock-demo hire → **Confirm** → validated
   (the read works while locked) → `queued` → worker gets `423` → `held` "Waiting for the payroll lock to lift". Every `HELD_RETRY_SECONDS` (2 s) it
   rechecks; `attempts` stays 0 → lock **off** (or `auto` outside the 23rd–24th) → re-validate → send → `sent`,
   `handoff_released` + `handoff_sent`.
4. **Duplicate of a waiting hire:** while flow 3's hire is held → profile of another candidate → **Record accepted offer**
   with the same national ID → `rejected` `national_id_duplicate_pending`.
5. **PeopleCore down:** 3 failed tries (1 s, 2 s) → outbox `dead`, hire `failed` "PeopleCore didn't answer" → **Retry**
   (same outbox row back to `pending`, `attempts` 0, `hire_retried`) → `sent` once PeopleCore answers; or **Cancel** →
   `cancelled` (`hire_cancelled`), and the candidate can get a new hire.

## API contract
| Method + path | Auth | Request | Responses |
| --- | --- | --- | --- |
| `GET /hires` | JWT, tenant with `hire_handoff` | – | `200` page; other tenant → `404` |
| `GET /hires/{id}/status` | JWT | – | `200` row fragment (polls while `queued` / `held`); invisible or unknown → `404` |
| `POST /hires/{id}/confirm` | JWT | form `national_id`, `branch_code`, `start_date` (ISO date) | `200` row fragment (`queued` or `rejected` + reason); status `queued` / `held` / `sent` / `failed` / `cancelled` → `409`; bad date → `422`; PeopleCore unreachable at check time → `503` fragment "can't check with PeopleCore right now", hire stays as it was; invisible or unknown → `404`; no persona → `401` |
| `POST /hires/{id}/retry` · `POST /hires/{id}/cancel` | JWT | – | `200` row fragment (`queued` / `cancelled`); Retry not from `failed`, or Cancel not from `accepted` / `rejected` / `failed` (including a status that changed a moment earlier) → `409`; invisible or unknown → `404`; no persona → `401` |
| `POST /candidates/{id}/hires` | JWT, tenant with `hire_handoff` | form body as above (never query parameters) | valid (new hire, or the candidate's existing hire corrected) → `303 → /hires` (`Location` holds no ID); rejected → `200` form fragment re-shown filled in, with the fixed message (the hire is kept as `rejected`); bad date → `422` form fragment; the candidate's hire is `queued` / `held` / `sent` (or a second offer at the same moment loses on the index) → `409` fragment, nothing changes; PeopleCore unreachable → `503` form fragment, nothing created; invisible candidate → `404` |
| `GET /v1/hires/{id}` | JWT | – | `200 {"hire_id","status","reason","outbox_status","attempts"}`; invisible or unknown → `404` |
| `GET /sim/peoplecore` · `POST /sim/peoplecore/lock` (on the **sims** service, :8001) | JWT (any persona, verified with the shared `DEV_JWT_SECRET`; it's the outside system's own page) | form `mode` ∈ `auto` / `on` / `off` | `200` page / `303 → page`; bad mode → `422` |
| `GET /sim/peoplecore/api/lock` | Bearer `PEOPLECORE_API_KEY` | optional query `at` (ISO 8601 with offset; default now): the state at that instant, read-only, **simulator only** (approved Dec 4 so AC-02-06's edges are tested over HTTP; no adapter sends it, AC-02-29) | `200 {"locked","mode","window_start","window_end"}`; bad `at` → `422` |
| `POST /sim/peoplecore/api/directory/check` | Bearer | JSON `{national_id, branch_code, hire_ref}` | `200 {"branch_known": bool, "national_id_taken": bool}` (`taken` is false when the record's `hire_ref` is this hire); works while locked; no or wrong key → `401` |
| `POST /sim/peoplecore/api/hires` | Bearer + `Idempotency-Key` | JSON `{hire_ref, national_id, full_name, branch_code, start_date}` | `201` created; the same `hire_ref` with the same body (any key) → `200` and the original result (one record); the same `hire_ref` with a different body (any key) → `409` `hire_ref_conflict`; a key already used for another hire → `409` `idempotency_key_reused`; national ID on another worker → `409` `national_id_taken`; bad fields → `422`; locked → `423`; no key → `401` |

Every HTML error fragment is returned deliberately (htmx 4 swaps 4xx/5xx by default). Simulator error bodies hold a code,
never the values sent.

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| CCCD not 12 digits (11 digits, letters, inner spaces) | now (Rules) | `rejected` `national_id_malformed`; surrounding spaces are trimmed first |
| National ID already a PeopleCore worker | now (Rules) | `rejected` `national_id_duplicate_hcm` |
| Same national ID as a hire `queued` or `held` | now (Rules) | `rejected` `national_id_duplicate_pending` (partial unique index) |
| Two hires with one national ID confirmed at the same moment | now | the index lets one through; the other is `rejected` `national_id_duplicate_pending` |
| Unknown branch code (direct POST; the form is a select) | now (Rules) | `rejected` `branch_code_unknown` |
| Double-click Confirm / two people confirm one hire | now | the hire row is locked (`for update`); the second gets `409`; one outbox row |
| Second offer for a candidate whose hire is `queued` / `held` / `failed` | now | `409` with the matching message; nothing changes |
| Corrected offer after a rejection | now | updates the same hire through Confirm (no second row); the earlier `hire_rejected` events keep the history |
| Two offers for one candidate at the same moment | now | `hires_one_open_per_candidate` lets one through; the other gets `409` |
| Confirm during the lock | now (Rules) | validated straight away (read), queued, then `held` |
| Lock lifts | now (Rules) | re-validated, then sent within 5 s (held rows recheck every `HELD_RETRY_SECONDS`, default 2 s); `handoff_released` + `handoff_sent` |
| Something changed while held (the ID was added to PeopleCore) | now (Rules) | re-validation → `rejected` `national_id_duplicate_hcm`; nothing sent; outbox `done` |
| Worker dies after PeopleCore accepted, before commit | now | retry: re-validation sees its own `hire_ref` (not a duplicate); the resend gets `200` already received; one PeopleCore record; hire `sent` |
| Two workers | now (Rules) | `SKIP LOCKED`; one send |
| PeopleCore 5xx / 429 / timeout / refused | now (tested with `PEOPLECORE_URL` pointed at a closed port, and a small real-HTTP stand-in for the 5xx and 429 answers) | retryable: 3 tries → `dead`, hire `failed`, `handoff_failed`; then Retry or Cancel |
| PeopleCore answers another 4xx (`400`, `401`, `404`, `409`, `422`) | now | permanent: `dead` after 1 attempt, hire `failed` with the code (`hire_ref_conflict`, else `http_error`), `handoff_failed`; then Retry or Cancel |
| Retry on a hire that isn't `failed`; Cancel on `queued` / `held` / `sent` / `cancelled` | now | `409`; nothing changes. `queued` / `held` rows say "Sent to PeopleCore, contact HR to reverse" |
| Cancel at the same moment as Confirm or the worker | now | one conditional statement: whichever commits first wins; the other sees the new status and gets `409` (Cancel) or finds nothing to do (worker) |
| Candidate whose hire is `sent` gets a new offer | now | a new hire (re-placement); for Carbon Bank an ID already on a PeopleCore worker is rejected `national_id_duplicate_hcm` |
| Candidate whose hire was cancelled | now | a new hire is allowed |
| PeopleCore unreachable at confirm time | now | `503` fragment; the hire is unchanged (not rejected, not queued) |
| 423 counted as a failed try | now (Rules, FIX-02) | never: `attempts` unchanged, never `dead` from the lock |
| Lock window edges (22nd 23:59:59, 23rd 00:00, 24th 23:59:59, 25th 00:00 ICT) | now | unlocked / locked / locked / unlocked under `auto` |
| Start date in the past | later | accepted as given (no rule in the case) |
| Hire of an `exec_band_L9` candidate | now | the hires policy hides it from a recruiter (`404`, not listed); the HR exec sees it; the console shows its `hire_id` as `hidden` to the recruiter |
| Silico persona opens `/hires` or a CB hire | now | `404` (config flag, then RLS) |
| Edit or cancel after `sent` | n/a | PeopleCore owns it (INTENT Out) |
| Approval says no | n/a | `AutoApprove` always says yes (stub) |
| A participant runs task 2 before task 1 | now | the sheet's names don't exist yet; the sheet says "after task 1". The clinic order is task 1 first |
| Two participants at once | n/a | the payroll lock is one global simulator switch; participants run task 2 one at a time, with `--reset-hires` between them if needed |
| Next participant after a send | now | `--reset-hires` (FR-02-12) or the next row of the sheet; never a full `--reset` (it wipes task 1's imports) |
| 2.0× SLA credits | n/a | nothing is written while locked, so there is nothing to charge |

## Security
- National ID and name are PII. They live in `hires` / `candidates` under RLS, and leave the database **only** in the body of
  the `POST /sim/peoplecore/api/hires` request (and the directory check). They never go into `events`, `outbox.payload`,
  `outbox.last_error`, worker or app logs, error messages, or the `/v1/hires` JSON. A test captures the PeopleCore request
  and proves the seeded values appear there and nowhere else (CLAUDE.md, decided Dec 3).
- The Hires page masks the national ID except in the confirm form's own field. Rejection reasons are codes plus fixed text,
  never the value entered.
- Forms: the national ID travels in a POST body only, never in a URL, query string or redirect `Location`. A rejected form is
  re-rendered in place with the field filled in (not redirected). The access log records route templates only (C-01-014).
- Inbound adapters open the transaction and set tenant context; outbound adapters never receive a database connection
  (`tests/test_adapters_no_db.py`). So the PII an outbound adapter sends is exactly what the core handed it.
- `PEOPLECORE_API_KEY`: Compose reads it from `.env` (git-ignored); `.env.example` holds a dummy value.
- The `hires` policy is tightened to "candidate visible", so `exec_band_L9` stays closed (the CB-F10 salary-band leak).
- The simulator is behind its own API key (an env var in Compose). Its page shows hire refs and masked IDs, no names, so any
  persona can open it without seeing another tenant's people. `sim_role` still touches only `sim_*`; the app and worker
  reach the simulator over HTTP only.
- Fail closed: no persona → `401`. A tenant without `hire_handoff` → `404`. Ids in URLs are checked by RLS.

## Acceptance checks
| AC | Check | ← FR |
| --- | --- | --- |
| AC-02-01 | As the CB recruiter, Confirm the seeded valid hire → `200`, hire `queued`, exactly 1 outbox row `hire.handoff` whose payload is exactly `{"hire_id": …}`, `hire_validated` emitted. Within 5 s: hire `sent`, outbox `done`, the simulator has 1 record with that `hire_ref`, `handoff_sent` with `attempts = 1` and a `latency_ms` | FR-02-02, FR-02-04 |
| AC-02-02 | Confirm the 11-digit hire → `rejected` `national_id_malformed`, 0 outbox rows for it, 0 simulator requests, `hire_rejected` emitted. The same form with a fixed, unused 12-digit ID → `queued` → `sent` | FR-02-02, FR-02-03 |
| AC-02-03 | A national ID of a seeded PeopleCore worker → `national_id_duplicate_hcm`; branch `CB-XX-99` posted directly → `branch_code_unknown`; an unused 12-digit ID with spaces around it is not `national_id_malformed` (trimmed first) | FR-02-03 |
| AC-02-04 | Lock `on` → Confirm the lock-demo hire → `queued`, then `held`. `handoff_held` (`system_locked`) emitted once across ≥ 3 rechecks, `attempts` = 0, outbox `held`, 0 simulator records. Lock `off` → within 10 s hire `sent`, `handoff_released` then `handoff_sent`, exactly 1 simulator record | FR-02-04, FR-02-05 |
| AC-02-05 | While a hire with ID X is `held` (and again while `queued`), Record accepted offer for another candidate with ID X → `rejected` `national_id_duplicate_pending`, no outbox row. Two confirms with one ID started together → exactly one `queued` | FR-02-03, FR-02-07 |
| AC-02-06 | `GET …/api/lock?at=…` under `auto` at 22nd 23:59:59 / 23rd 00:00 / 24th 23:59:59 / 25th 00:00 ICT → unlocked / locked / locked / unlocked. `on` / `off` override `auto`. While locked: `POST …/api/hires` → `423`, `POST …/api/directory/check` → `200` | FR-02-06 |
| AC-02-07 | A hire held; then its national ID is added to PeopleCore under another `hire_ref`; lock off → hire `rejected` `national_id_duplicate_hcm`, nothing sent, outbox `done`, `hire_rejected` emitted | FR-02-04 |
| AC-02-08 | Double Confirm → second `409`, 1 outbox row. The simulator accepts, then the worker is killed before `sent` is committed (crash) → the retry sends the same `Idempotency-Key`, PeopleCore answers `200` with the original result, and the hire ends `sent` with `attempts = 2` and exactly 1 simulator record for its `hire_ref`. Two worker loops over 5 queued hires → 5 records, each once | FR-02-02, FR-02-04 |
| AC-02-09 | With `PEOPLECORE_URL` pointed at a closed port (real HTTP) → tries at ~0 s, ~1 s, ~3 s → outbox `dead`, hire `failed`, `handoff_failed` (`retries_exhausted`); Retry (URL restored) → `sent` (AC-02-24). A `423` never raises `attempts` | FR-02-04, FR-02-05 |
| AC-02-10 | After the row's tests: no seeded name or national ID in `events`, `outbox.payload`, `outbox.last_error`, `GET /v1/hires/{id}`, or `docker compose logs app sims worker` (`tests/scan_logs.py` extended with national IDs, after PROOF has also submitted the Record accepted offer and Confirm forms with valid and rejected IDs). The captured PeopleCore request **does** hold the hire's name and national ID (the one allowed place) | FR-02-04, FR-02-07, FR-02-09 |
| AC-02-15 | Record accepted offer: a valid offer → `303` whose `Location` is `/hires` with no ID; an 11-digit ID → `200` form fragment with the field still filled and "National ID must be 12 digits"; an ID on a held hire → "This ID is already on a hire that is queued or held". No message text contains the ID. `tests/test_access_log.py` posts the form and finds no ID in the captured log | FR-02-07 |
| AC-02-17 | `tests/test_clinic_task2_ids.py` passes: 5 rows; after the three fixture imports each name is one visible, hire-less `standard` candidate; 5 valid 12-digit IDs, unique, none on a seeded PeopleCore worker or seeded hire; each typo is that ID with one digit dropped. Running row 1's task end to end (typo → `rejected`; lock on; fix → `held`; lock off → `sent`) gives exactly those states, with 1 simulator record | FR-02-11 |
| AC-02-18 | After task 2 has run for rows 1–2 plus a seeded-hire send: `--reset-hires` → 0 non-seeded hires, the 3 seeded hires `accepted`, 0 `hire.handoff` outbox rows, 0 simulator workers with a `hire_ref`, lock `auto`; candidate, `import_jobs`, `import_rows`, `pod_notes` and `events` counts unchanged; row 1's task runs again cleanly | FR-02-12 |
| AC-02-19 | The schema accepts a hire with `national_id` and `branch_code` NULL (an insert as `pragmati_app` succeeds). For Carbon Bank, Confirm on such a hire (or Record accepted offer with the field left empty) → `rejected` `national_id_missing` with "National ID is required" (branch empty → `branch_code_missing`), by `PeopleCoreDirectory`, with no simulator request and no outbox row | FR-02-03 |
| AC-02-20 | For one clinic-sheet candidate: Record accepted offer with the typo → `rejected`; lock on; the corrected form → `held`; lock off → `sent` (the decided task-2 order). Then the Hires list has exactly **one** row for that candidate, ending `sent`; `hires` holds exactly one row for that `candidate_id`; the console shows `hire_rejected` → `hire_validated` → `handoff_held` → `handoff_released` → `handoff_sent`, in that order, all with the same `hire_id`; while the hire was `held`, a second offer for that candidate → `409` and a direct second `insert` for that candidate as `pragmati_app` failed on `hires_one_open_per_candidate` | FR-02-07 |
| AC-02-21 | A hire is `held` with the lock `on`; the worker loop runs on its own (real time, no `make_due`); the lock is set `off` → the hire is `sent` within **5 s** of that moment, with `attempts = 1` (the held passes counted nothing). `HELD_RETRY_SECONDS` defaults to 2 and is listed in `.env.example` | FR-02-05 |
| AC-02-22 | A Carbon Bank candidate whose hire is `sent` → Record accepted offer with a new, unused 12-digit ID → a **new** hire (`hires` now has the `sent` row and a `queued` one for that candidate), sent in turn (the re-placement case) | FR-02-07 |
| AC-02-23 | A Carbon Bank candidate whose hire is `sent` → Record accepted offer with the **same** national ID (now a PeopleCore worker) → `rejected` `national_id_duplicate_hcm`, "This ID is already on a PeopleCore worker", by `PeopleCoreDirectory`; no outbox row | FR-02-03, FR-02-07 |
| AC-02-24 | A `failed` hire (3 tries against a closed port) → **Retry** → hire `queued`, the same outbox row `pending` with `attempts = 0`, `hire_retried` emitted → with the URL restored the worker sends it once (`sent`, 1 simulator record). Retry or Cancel on a hire that isn't `failed` → `409`. Silico → `404` on a CB hire's Retry/Cancel; no cookie → `401` | FR-02-13 |
| AC-02-25 | A `failed` hire → **Cancel** → `cancelled`, `hire_cancelled` emitted; then Record accepted offer for that candidate → a new hire is created | FR-02-13, FR-02-07 |
| AC-02-26 | `HIRE_IN_PROGRESS` in `app/core/hires.py` equals the status list in the live `hires_one_open_per_candidate` index definition (`pg_get_indexdef`, parsed), as a set; the test fails if either side changes alone | FR-02-07 |
| AC-02-27 | Cancel on an `accepted` hire and on a `rejected` one → `cancelled`, `hire_cancelled`, and each candidate can get a new hire. On `/hires` a `queued` and a `held` row show "Sent to PeopleCore, contact HR to reverse" and no Cancel form; `accepted`, `rejected` and `failed` rows have the Cancel form. `POST …/cancel` on a `queued` or `held` hire → `409`, status unchanged, no `hire_cancelled` | FR-02-13 |
| AC-02-28 | A transaction locks an `accepted` hire and moves it to `queued` (as Confirm does) but hasn't committed; Cancel on that hire starts meanwhile and waits; the transaction commits → Cancel answers `409`, the hire is `queued`, no `hire_cancelled`. The same with Retry on a `failed` hire whose status moves to `cancelled` first → `409` | FR-02-13 |
| AC-02-29 | Over a full hand-off (confirm, send, lock on, held, lock off, sent), no request an adapter sends to the simulator carries an `at` query parameter, and no outbound adapter's source sets one (`"at"` as a key or `at=`) | FR-02-06 |
| AC-02-30 | PeopleCore already holds a `hire_ref` with different details → the same `hire_ref` with another name, ID, branch or start date, under the same or a new key → `409` `{"error": "hire_ref_conflict"}`, the first record untouched, no value echoed; with the same body under a new key → `200` and the original result. `PeopleCoreHandoff` returns `failed` with detail `hire_ref_conflict` (and `delivered` for the `200`). A hand-off that meets it ends on the first attempt (it is a permanent failure, AC-02-31): the outbox row `dead` with `attempts = 1`, the hire `failed` with reason `hire_ref_conflict`, `handoff_failed` (`hire_ref_conflict`), and `/hires` shows "Already in PeopleCore with different details, contact HR" with no ID | FR-02-04, FR-02-06 |
| AC-02-31 | `PeopleCoreHandoff` sets `Delivery.retryable`: a timeout, an unreachable host, `500` / `502` / `503` / `504` and `429` → `retryable = true`; `400`, `401`, `403`, `404`, `409` and `422` → `false` (checked over real HTTP against a small stand-in server). In a full hand-off a `503` or `429` is tried 3 times (outbox `dead`, `attempts = 3`, hire `failed`, `handoff_failed` `retries_exhausted`); a `401` or `422` is tried **once** (outbox `dead`, `attempts = 1`, hire `failed`, `handoff_failed` `http_error`), with no backoff wait. Neither reason holds a value | FR-02-04, FR-02-10 |
| AC-02-32 | `--reset-hires` adds exactly one `demo_reset` event (`carbon_bank`, `ui_trigger` `seed_reset_hires`, properties only `hires`, `outbox_rows`, `workers`) and deletes no event. With a reset in the log, `/events/recent` shows the events from the latest `demo_reset` on and no earlier ones; `?all=1` shows all, with the box checked; a tenant with no reset sees everything and no checkbox; the stored event count is unchanged by reading | FR-02-12 |
| AC-02-16 | `tests/test_adapters_no_db.py` passes on the row-02 code, and fails on a planted `import psycopg` in `app/adapters/carbon_bank/` (mutation check, file restored from a copy) | FR-02-10 |
| AC-02-11 | *(Silico part superseded Dec 4: see the change note above.)* No cookie → `401` on every row-02 route. Silico Pod A → `/hires` `404`, no Hires nav, `/v1/hires/<CB hire>` `404`. HR exec creates a hire for the L9 candidate → the CB recruiter doesn't see it on `/hires`, gets `404` on its URLs and its row in `hires` (0 rows by SQL), and sees its `hire_id` as `hidden` in the console. The HR exec sees all of it | FR-02-01, FR-02-09 |
| AC-02-12 | Simulator API with no or a wrong key → `401`. `pragmati_app` and `pragmati_worker` have no grants on `sim_*`. `/sim/peoplecore` shows received hires with masked IDs and no names | FR-02-06 |
| AC-02-13 | `GET /v1/hires/{id}` returns the five fields and nothing else; its body holds no national ID | FR-02-08 |
| AC-02-14 | `tests/test_no_core_branching.py` still passes (`app/core/hires.py`, `outbox.py` hold no tenant names); the Hires nav and routes are chosen by `hire_handoff` in `tenants.py` | FR-02-01, FR-02-10 |

## Research (2026-12-04)
- No new library. httpx (already pinned) for the adapter → simulator calls, with a 2 s timeout; tests use
  `httpx.MockTransport` for the "PeopleCore down" case. htmx 4 usage is the same as row 01 (polling fragment that drops its
  `hx-trigger` when final; error fragments returned on purpose).
- Note for PLAN: the confirm request calls the `sims` service over HTTP (2 s timeout); the route stays a plain `def` so the
  wait runs in FastAPI's threadpool, not on the event loop.
