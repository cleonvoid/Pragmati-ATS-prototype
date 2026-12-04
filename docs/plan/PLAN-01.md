# PLAN-01: Shared pool (import, dedupe, cross-pod search, pod-private notes)

**Status:** Building (C-01-012) — next: Hoang runs the browser checks H-01-008 to H-01-011 on the fresh stack and sends the results; record them in Human checks, then PROOF  <!-- Draft → Approved → Building (C-01-00X) — next: <one line> → Proof → Done -->
**Spec:** SPEC-01 · **Branch:** feat/01-shared-pool · **Roadmap row:** 01 (build-plan Fri 08:00–13:00)

## Context
Row 01 of ROADMAP-01. INTENT-01 and SPEC-01 were approved on Dec 3, including both "before PLAN" changes. Row 00 built
the schema, forced RLS, `tenant_tx`, `emit()` with its allowlist, the ports, the seed and the fixtures. Row 04 built the
event console. The fixtures already hold the 65 rows, including the email changer (commit `04a9176`). Row 01 adds the
outbox and worker loop that rows 02 and 03 reuse, the import pipeline, the cross-pod search and the profile. On approval
this went into `docs/plan/PLAN-01.md` plus `docs/plan/cards/C-01-00N.md`, with no product code before that commit.

**Decided while planning (Dec 3), approved with this PLAN:**
- **Worker password:** `WORKER_DB_PASSWORD` goes in the shared Compose env, because the `app` container runs pytest and
  `seed --reset` and already holds the superuser password. Only `settings.worker_dsn()` reads it, and only
  `app/worker.py` calls that. The real gate is the policy check `current_user = 'pragmati_worker'`, and a test proves web
  requests run as `pragmati_app`. SPEC-01 changes by one line in Data (role row) and one in Security.
- **Retries:** 3 attempts in total. Fail → wait 1 s → fail → wait 2 s → fail → `dead`. CLAUDE.md gets one Rules line,
  "Outbox retries: 3 attempts in total (waits 1 s, 2 s); the 3rd failure → `dead`", and rows 02 and 03 inherit it.
- **Seniority for imports:** not derived from `years`, because the case gives no mapping. `seniority` stays NULL for CB
  imports, and `years` stays in `import_rows.raw`.

## Files that change
- `requirements.txt`: + `python-multipart==0.0.34` (approved Dec 3; `py3-none-any` wheel).
- `docker-compose.yml`: + `WORKER_DB_PASSWORD` in `x-app-env`. `app/settings.py`: + `worker_db_password()`, `worker_dsn()`.
- `app/db/migrate.py`: `ensure_roles` adds `pragmati_worker` (LOGIN, NOSUPERUSER, NOBYPASSRLS) and grants schema usage.
- `db/migrations/004_tenant_guard.sql` (FIX-01, added Dec 4): `tenants` table, a foreign key from every `tenant_id`, and
  `nullif` in every policy. `005_pod_guard.sql` (FIX-01, pods): a `pods` table, a composite foreign key on every
  pod column and `nullif` in the pod policy.
- `db/migrations/003_shared_pool.sql`: `import_jobs`, `import_rows`, `outbox` (ENABLE + FORCE RLS, tenant policies, and
  import_rows' restricted rule); `candidates.consent_source`; the `candidates` policy recreated with worker-system;
  `candidate_sources` gains `email`, `phone`, `email_norm`, `phone_norm`, two indexes, a backfill from `candidates`, and the
  "candidate visible" policy; grants for `pragmati_app` and `pragmati_worker` (events sequence included), none for `sim_role`.
- `app/seed.py`: source rows carry their contacts (raw + norm), and seeded candidates get `consent_source = 'seed'`.
- `app/core/outbox.py` (new, client-neutral): `enqueue`, `claim`, `finish`, `record_failure`, `BACKOFF = (1, 2, 4)`,
  `MAX_ATTEMPTS = 3`.
- `app/core/pool.py` (new): `import_row(conn, job, row)` does the dedupe, restricted check, create or merge,
  `candidate_sources` and `import_rows`. Also `search(...)` and the profile queries.
- `app/core/imports.py` (new): `create_job(...)` (idempotent, job + outbox in one transaction) and `discard_row(...)`.
- `app/core/events.py`: allowlist additions (FR-01-09); `redact_for_viewer` (FR-01-11, C-01-013). `app/web/routes.py`: the console route calls it.
- `app/adapters/inbound/boards.py` (new): ITviec JSON or ZIP, TopDev CSV and LinkedIn CSV parsers return a list of row
  dicts or raise `BoardFileError(code)`.
- `app/adapters/inbound/unified_import.py` (new): the `import.parse` handler `run_job(conn, payload)` and
  `on_dead(conn, payload)`.
- `app/adapters/inbound/rest_api.py` (new): `POST /v1/candidates/import` and `GET /v1/imports/{job_id}`.
- `app/worker.py`: the outbox loop. `HANDLERS = {"import.parse": unified_import}` makes the worker the composition root,
  so core never imports an adapter.
- `app/web/imports.py`, `app/web/pool.py` (new routers): pages and fragments. `app/main.py` includes them.
- Templates: `base.html` (nav: Home · Import · Pool), `imports.html`, `_import_panel.html`, `_job_row.html`, `job.html`,
  `_review_row.html`, `pool.html`, `_pool_results.html`, `candidate.html`.
- `scripts/make_fixtures.py` writes `fixtures/itviec_export.zip` with a fixed `ZipInfo.date_time`, so the output is the same
  every run.
- Tests: `tests/test_shared_pool_import.py`, `tests/test_shared_pool_web.py`; conftest gains `worker_conn`, `fresh_db` and
  `run_worker()`.
- **New:** `tests/pii_scan.py` holds the PII scan, moved out of `test_zz_no_pii_in_events.py`. It is shared by `fresh_db`
  and by the final scan in `test_zz_no_pii_in_events.py`. It checks against the personal data **in the DB right now**:
  - every name, email, phone (all forms) and national ID in `candidates`, `candidate_sources` and `hires`;
  - the simulator names and IDs.
  
  Columns that don't exist yet are skipped.
- **C-01-014 (added Dec 4):** `app/web/access_log.py` (new), `app/main.py`, `docker-compose.yml` (`--no-access-log`), `tests/test_access_log.py`, `tests/scan_logs.py`. The README gets one line in C-01-012.
- `README.md`: 65 rows / 11 cross-board people, the ZIP, the import, search and profile flows, the worker role and the
  outbox. `docs/spec/SPEC-01.md` and `CLAUDE.md` got the two one-line changes above, committed with this PLAN.

## How the worker runs one row (FR-01-02)
For each tenant in `TENANTS`: connect as `pragmati_worker` and set `app.tenant_id` and `app.role = 'system'`.
1. **Claim transaction:** `UPDATE outbox SET attempts = attempts + 1, next_try_at = now() + backoff WHERE id =
   (SELECT id … WHERE status = 'pending' AND next_try_at <= now() ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
   RETURNING …`, then commit. If a row is claimed with `attempts > MAX` (the process crashed on its last try), it is
   marked `dead` and `on_dead` runs. Counting the attempt before the work is what makes a crash count.
2. **Work transaction:** `SELECT … FOR UPDATE SKIP LOCKED` on that id. The handler runs, then `status = 'done'` is set
   and the transaction commits. The job's rows, events and `done` commit together or not at all.
3. **On an exception:** roll back. In a new transaction, set `last_error = type(exc).__name__`; on the 3rd attempt set
   `dead` and call `on_dead`. A second worker can't take the row: it is locked during the work, and `next_try_at` is at
   least 1 s ahead during the gap.

## Order and risks
1. Tests first, then the OpenAPI stubs. Risk: the new tests share the session-seeded DB. Mitigation: tests that assert
   exact counts (AC-01-03, 05, 17, 19, 21) start from `fresh_db` (`seed.run(reset=True)`), so they don't depend on order.
   **A reset also wipes `events`** (changed Dec 3, before C-01-001), so a leak could be deleted before the final scan
   sees it. So `fresh_db` runs the PII scan twice:
   - **before every reset**, which covers whatever ran since the last scan;
   - **after its own test finishes**.

   It scans `events`, `outbox.payload` and `sim_webhook_log.payload` against the PII in the DB at that moment. A leak
   fails the run (`pytest.fail`) and names the test: either the test itself, or the tests that ran since the last scan,
   which an autouse fixture in conftest tracks. The final end-to-end scan (`test_zz_*`) stays.
2. DB before code. Risks:
   - `import_rows.reason` is NULL for imported rows, and `reason <> 'restricted_match'` would hide them. Use
     `reason IS DISTINCT FROM 'restricted_match'`.
   - Recreating the `candidates` policy must keep its `WITH CHECK`.
   - The `candidate_sources` policy's `EXISTS` subquery is itself filtered by the candidates RLS, which is what we want.
     AC-01-20 proves it.
3. Worker. **PII risk:** psycopg error messages include key values (for example "Key (email_norm)=(…)"). The worker
   never stores or prints `str(exc)` or a traceback, only the class name, ids and counts. AC-01-11 checks stdout.
4. Parsers. Risk: a ZIP bomb. Sum `ZipInfo.file_size`, refuse above 20 MB, and refuse a ZIP with more than one `.json` member (`multiple_files`; Finder's `__MACOSX/` and `._` files are not counted). A
   wrong board shape is detected from the CSV header columns or the JSON keys.
5. `pool.import_row` runs as `system`, so it sees L9. The restricted check runs **before** any write, and the match query
   covers both `candidates` and `candidate_sources`. Merging can't hit the unique indexes: a contact that belongs to
   another candidate is already a 2-candidate match, which goes to review. `needs_review` doesn't count restricted rows,
   so `rows = created + merged + needs_review + held_for_hr`.
6. Import API and pages. **htmx 4 risk:** after a 202, a fresh `Idempotency-Key` is needed for the next upload. The
   response therefore re-renders the whole upload panel (a form with a new UUID plus the job list) instead of a bare job
   row. Errors (400/409/413/422) render the same panel with a message, on purpose, because htmx 4 swaps 4xx responses
   into the page. Polling uses `hx-trigger="every 1s"` with `outerHTML` on the job row, and a finished row carries no
   trigger, so polling stops. I'll check `hx-encoding` and `hx-headers` against four.htmx.org before writing the markup.
7. Job `running` (changed in C-01-007b, noted Dec 4): the handler's `start` commits it in its own short transaction before the
   work, so it stays `running` if the worker dies and the retry finishes the job. The import itself stays all-or-nothing.
   The README says so.
8. **For SPEC-03 (note only, not built here):** Log contact creates an `active` submittal, so row 03's collision block
   must also cover Log contact. The withdrawn notice reads "withdrawn: placed by another pod" (CLAUDE.md rule, Dec 4).
9. Time: 12 cards in 5 h. If C-01-009 starts after 12:00, cut C-01-011 (cut list item 2, the contacted flag).

## Cards
| Card | Job | ACs | Done-check | Status |
| --- | --- | --- | --- | --- |
| C-01-001 | **Acceptance tests** for AC-01-01…22 (API called exactly as in the SPEC contract) + conftest `worker_conn`, `fresh_db` (with the PII scan before each reset and after its test), `run_worker()`; `tests/pii_scan.py` (current-DB PII, shared with `test_zz`) | all + AC-00-18 | `docker compose exec app pytest` collects them; each new test fails on a missing route, table, role or module, never on a harness error; row 00/04 tests still pass; a value planted in `events` before a reset makes `fresh_db` fail and name the tests since the last scan | done |
| C-01-002 | **API contract:** `rest_api.py`, `imports.py` and `pool.py` routers with every SPEC-01 route as a `501` stub; python-multipart pin; image rebuilt | 01, 02 (shape) | `/openapi.json` lists the 11 SPEC routes; the new tests fail with 501 instead of 404 | done |
| C-01-003 | **DB:** `pragmati_worker` role + env + `worker_dsn()`; migration `003`; seed writes source contacts and `consent_source` | 03 (consent), 20, 22 | `pytest -k "worker_role or sources_rls or migration"` passes; `docker compose up` applies 003 to the existing demo DB (backfill) | done |
| C-01-004 | **Outbox + worker loop:** `core/outbox.py`, handler registry and `on_dead`, the 2-transaction claim, per-tenant `system` connection; heartbeat kept | 08, 09, 16, 22 | `pytest -k "outbox or two_workers or retry"` passes; `scripts/smoke_00.sh` still passes | done |
| C-01-005 | **Import endpoint:** `core/imports.create_job` (job + outbox + `import_started` in one transaction, key/sha rules), `POST /v1/candidates/import`, `GET /v1/imports/{id}` | 01, 02, 15 (job 404) | `pytest -k "import_api"` passes; curl shows 202 + `job_id`, the repeat key, and 409 / 400 / 422 / 413 / 401 | done |
| C-01-006 | **Board parsers + ZIP fixture:** `boards.py` (3 boards, ZIP with cap), `make_fixtures.py` writes the ZIP | 04, 07 (parse) | `pytest -k "parser"` passes; rerunning `make_fixtures.py` leaves `git status` clean | done |
| C-01-007a | **Dedupe rules:** `core/pool.import_row` (the six rules, sources, consent) and `tests/test_pool_dedupe.py`, one test per rule with its AC id | 03 (rules), 05, 06, 16, 17 (DB), 19, 21 | `pytest tests/test_pool_dedupe.py` passes; `test_no_core_branching.py` passes | done |
| C-01-007b | **Import worker:** `unified_import.run_job` / `on_dead`, job counts, file bytes cleared, events allowlist, handler registered in `worker.py` | 03 (totals), 04, 05, 07, 08, 11, 17 (job count), 19, 21 | from a fresh `--reset`: 42 / 21 / 2, recruiter 57, HR exec 58; `pytest -k "import_counts or reimport or two_candidates or restricted or email_changer or failed or no_pii"` passes | done |
| C-01-008 | **Import pages:** `/imports` (htmx upload, 1 s polling), `/imports/{id}` (counts, review rows, "N rows held for HR review"), Discard | 10, 17 (page) | `pytest -k "import_page or discard"` passes; screenshots or curl of the two pages for each persona | done |
| C-01-009 | **Pool search:** `/pool` + `/pool/results`, tenant-wide under RLS, `pool_search` event; nav in `base.html` | 12, 11 (pool_search) | `pytest -k "pool_search"` passes; Pod B "Go · senior · available" → 0, `pods_covered = 3` | done |
| C-01-010 | **Profile + pod notes:** `/candidates/{id}` (fields, consent, sources with both emails, submittals, this pod's notes), add note, `pod_note_added` | 14, 15, 18, 19 (profile) | `pytest -k "profile or notes"` passes; L9 → 404 for the recruiter, 200 for the HR exec | done |
| C-01-011 | **"Contacted this week" + Log contact** (cut list item 2): flag in search and profile; `INSERT … ON CONFLICT (candidate_id, pod_id) WHERE status = 'active' DO UPDATE SET contacted_at = now()`; `contact_logged` | 13, 11 (contact_logged) | `pytest -k "contacted"` passes | done |
| C-01-013 | **Event console redaction** (added Dec 4, after C-01-003): `core/events.redact_for_viewer`, `/events/recent` redacts at read time | 24 | `pytest tests/test_event_console.py` passes: as Pod B other pods show `another-pod`; as the CB recruiter the L9 and unknown ids show `hidden`; stored events unchanged | done |
| C-01-014 | **Access log without query strings or raw paths** (added Dec 4, after C-01-009): `--no-access-log`, `access_log.py` middleware, `test_access_log.py`, `scan_logs.py`, CLAUDE.md rule | 11 (no PII in what the app prints) | `pytest tests/test_access_log.py` passes and fails when the full URL is logged; `scan_logs.py` on the live logs exits 0 | done |
| C-01-012 | **README + full run:** README sections, full suite on a clean volume (the SPEC/CLAUDE.md one-liners went in with this PLAN) | 16, 23 + all (regression) | `docker compose down -v && up --build -d`; `smoke_00.sh` passes; `pytest` all green | done |

## Trace check
- [x] Every AC has at least one card: 01→005 · 02→005 · 03→003, 007a, 007b · 04→006, 007b · 05→007a, 007b · 06→007a · 07→006, 007b ·
  08→004, 007b · 09→004 · 10→008 · 11→007b, 009, 010, 011, 014 · 12→009 · 13→011 · 14→010 · 15→005, 010 · 16→004, 007a, 012 ·
  17→007a, 007b, 008 · 18→010 · 19→007a, 007b, 010 · 20→003 · 21→007a, 007b · 22→003, 004 · 23→012 · 24→013.
- [x] Every card names its ACs.
- [x] C-01-001 is the acceptance tests; C-01-002 sets the API contract (OpenAPI) before any handler.
- [x] It follows the Stack, Architecture and Rules in CLAUDE.md:
  - The only new dependency is python-multipart, which was approved.
  - No ORM. Postgres is the queue (`SKIP LOCKED`).
  - Parsers sit in the inbound adapter, not in core. The worker wires the handlers.
  - No PII goes into events, outbox payloads or logs, and consent is never invented.
  - Deviations: the worker password scope (decided above, SPEC-01 one-liner).
- [x] No tenant names in `app/core/`. `pool_search.pods_covered` reads `TENANTS[tenant]["pods"]` in the web layer.
  `test_no_core_branching.py` covers the new `outbox.py`, `pool.py` and `imports.py`.

## Human checks
Checks only a person in a real browser can do. **A card that has a browser step adds its checklist here**, with a blank
`Result:` line per check (the steps themselves can live in the card). When Hoang runs a check he reports the result, and it is
recorded on that line with the date: `Result: pass / fail: what was seen (YYYY-MM-DD)`. A fail opens a FIX or reopens the card.
At PROOF every result here is copied into the PROOF log, against the check's AC ids. Same section in every PLAN.

### C-01-008 import pages (steps: `docs/plan/cards/C-01-008.md`, "Human checks")
- **H-01-008-1** Upload the ITviec ZIP; the job row polls to **done · 23 rows: 20 new, 3 merged, 0 to review**, the polling
  stops, the console shows `import_started` and `import_completed`. ACs: AC-01-01, AC-01-03, AC-01-04.
  Result:
- **H-01-008-2** TopDev then LinkedIn uploaded on the same page without reloading, no "different file" message: **12 / 8 / 1** and
  **10 / 10 / 1**. ACs: AC-01-02, AC-01-03.
  Result:
- **H-01-008-3** TopDev job page lists Row 5 (`missing_name_and_contact`) with its raw fields; Discard turns it into "Discarded",
  button gone. AC: AC-01-10.
  Result:
- **H-01-008-4** Upload with no file: the browser stops you. A 0-byte file: a red "the file is empty" in the panel, still usable. AC: AC-01-02.
  Result:
- **H-01-008-5** As Silico Pod A: no Carbon Bank jobs on `/imports`; a Carbon Bank job URL says "Import job not found". AC: AC-01-15.
  Result:
- **H-01-008-6** A job uploaded by Silico Pod A shows to Pod B as "another pod's upload" with no file name and no pod name; Pod A sees the name. AC: AC-01-23.
  Result:

### C-01-009 pool search (steps: `docs/plan/cards/C-01-009.md`, "Human checks")
- **H-01-009-1** As Pod B, "Go · senior · available" → "0 results" in place, no page reload. AC: AC-01-12.
  Result:
- **H-01-009-2** "Go" alone → 8 results from every pod, each with seniority, availability and the pod counts, no pod name. ACs: AC-01-12.
  Result:
- **H-01-009-3** Each search shows a `pool_search` event in the console with `pods_covered: 3`. AC: AC-01-11.
  Result:
- **H-01-009-4** CB recruiter searching the L9 candidate's name → no result; HR exec → one. AC: AC-01-12 (RLS).
  Result:

### C-01-010 profile + pod notes (steps: `docs/plan/cards/C-01-010.md`, "Human checks")
- **H-01-010-1** Pod B opens "Huỳnh Bảo An" from the search: fields, consent, active/contacted lines, the source row, no pod name. ACs: AC-01-18, AC-01-23.
  Result:
- **H-01-010-2** Pod B saves a note and sees it; Pod A on the same profile doesn't; Pod B again does. AC: AC-01-14.
  Result:
- **H-01-010-3** An empty note is stopped by the browser. AC: AC-01-14 (limits).
  Result:
- **H-01-010-4** The L9 profile: "Candidate not found" for the CB recruiter, opens for the HR exec. AC: AC-01-15.
  Result:

### C-01-011 contacted flag + Log contact (steps: `docs/plan/cards/C-01-011.md`, "Human checks")
- **H-01-011-1** Pod B: the engineer shows "by another pod" in search; Log contact on the profile adds "by your pod". AC: AC-01-13.
  Result:
- **H-01-011-2** Pod C sees "by another pod" only, then after its own Log contact both flags; no pod name. AC: AC-01-13.
  Result:
- **H-01-011-3** The console shows `contact_logged` for each press. AC: AC-01-11.
  Result:

## Verification plan (PROOF)
- **Live checks against the demo DB (decided Dec 4):** reset before, check, reset after: `docker compose exec app python -m app.seed --reset`,
  then the curl or browser check, then `--reset` again. This holds for any check that writes, and a search writes a `pool_search`
  event, so it counts. Never clean up by hand-deleting rows. Say so before the first reset of a session (a reset is deliberate only,
  CLAUDE.md). Prefer the pytest client, which uses `pragmati_test`. Human checks in the browser leave their notes and events
  behind, so reset once the human has finished a round.
- `docker compose down -v && docker compose up --build -d`, then `scripts/smoke_00.sh`, then
  `docker compose exec app pytest -v`. The real output goes in the PROOF log.
- curl against the live stack, with the real `worker` service processing:
  - log in as the CB recruiter;
  - upload the ITviec ZIP, then the TopDev and LinkedIn files: each returns 202 in under 1.2 s;
  - `GET /v1/imports/{id}` until `done`: 20/3/0, 12/8/1, 10/10/1;
  - repeat a key (same `job_id`), then send a different file under it (409);
  - upload a 150-row file;
  - run a name search, then `docker compose logs --no-color app worker | docker compose exec -T app python tests/scan_logs.py`
    must exit 0 (every name, email, phone and national ID in the DB is checked; replaces the `@` / `+84` grep); `docker compose logs app` must show no uvicorn access lines and no query strings.
- Break-it:
  - as Silico, `GET` a CB job id → 404;
  - as the recruiter, open the L9 profile → 404;
  - in psql as `pragmati_app`, `set app.role = 'system'` → L9 still invisible;
  - as `pragmati_worker` with tenant `carbon_bank` → 0 Silico rows;
  - a forged JWT with `role = system` → 401;
  - Pod B sees no Pod A note on any profile.
- Human checks: every check in the "Human checks" section, with its result and date, is copied into the PROOF log against its AC
  ids. C-01-012 adds the end-to-end ones: clinic task 1 in the UI (upload the ZIP, watch the job poll to done, see 42/21/2 across
  the three files, Discard a malformed row); clinic task 3, search half (Pod B "Go · senior · available" → none; "Go" → engineers
  from every pod with the "contacted this week by another pod" flag; open a profile, add a note, switch to Pod A and the note is
  gone); events appear in the console within 2 s for each step.

## PROOF log
(Results of the Human checks are copied in here with their dates: evidence "human checked: H-01-0NN-N, <date>: <what was seen>".)

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-01-01 … AC-01-22 | | |
