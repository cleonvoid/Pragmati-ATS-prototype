# CLAUDE.md: Pragmati ATS prototype (FDE course, Artifact 10)

## What this is
A full-stack prototype of three recruiting workflows for two clients of "Pragmati", a fictional AI-ATS vendor from a course case study. Recruiters use it hands-on at a clinic on **Saturday Dec 5**. The final code is due **Sunday Dec 6, 23:59 (ICT)**.

It is a prototype, not production. Every outside system is a mock. The backend must be real: queues, RLS and signed webhooks have to actually work. A front end that only fakes them fails the brief.

Hoang (the developer) must be able to explain every line on Saturday. Prefer plain, readable code over clever code.

## Read first
- `docs/build-plan.md`: scope, the schedule blocks and each block's "Done when" test. **It is the source of truth for what to build and each block's "Done when". The build order is owned by `docs/roadmap/ROADMAP-01.md`.**
- `docs/handout.html`: the case. As-is flows CB-F3, CB-F9, SI-F2, SI-F3 and SI-F9 are in the `CARBON_FLOWS` and `SILICO_FLOWS` JSON. The `TO_BE` map holds Hoang's to-be steps for CB-F3, SI-F3, CB-F9 and SI-F9 (none for SI-F2). Use them for intent only. Where they disagree with the Rules section below, the Rules win.
- `docs/session6-deck.txt`: course slides. The Week 3 brief is on slide 11.
- `docs/WORKFLOW.md`: how every change is made. See "How we work" below.

## How we work
Follow **`docs/WORKFLOW.md`** (INTENT → SPEC → PLAN → BUILD → PROOF, with a STOP for Hoang's OK at each step). These parts of it are already done and approved, so don't redo them:
- **IDEA.md + MAP.md**: covered by "What this is" above and the Scope section of `docs/build-plan.md`. Don't create them.
- **ENGINEERING.md**: covered by the Stack, Architecture and Rules sections of this file. Don't create it.
- **This file is not a scaffold.** It already holds the decided facts. Keep growing it as WORKFLOW.md says: a new rule goes under `## Rules`.
- **ROADMAP-01**: one row per feature. Write it into `docs/roadmap/ROADMAP-01.md` in the first session and STOP for OK.

| Row | Feature | Path | Needs | Build-plan block |
|---|---|---|---|---|
| 00 | Foundation: Compose, schema, RLS, JWT stub, tenant picker, seed | Feature (access + data model) | – | Thu 21:30–00:30 |
| 01 | Shared pool: import (202), cross-pod search, pod-private notes (CB-F3 + SI-F3) | Feature | 00 | Fri 08:00–13:00 |
| 02 | Payroll-safe hand-off (CB-F9) | Feature | 00, 01 | Fri 14:00–16:30 |
| 03 | Bench ERP both ways: roll-off in, placement webhook out, multi-pod withdraw (SI-F2 + SI-F9) | Feature | 00, 01 | Fri 16:30–19:00 |
| 04 | Event console + README | Small feature (reads `events`, stores nothing new) | 00 | Right after 00 (moved from Fri 20:00–22:00) |

Feature numbers 01–03 match the plan's flows #1–#3 on purpose. **Build order: 00 → 04 → 01 → 02 → 03**, owned by `docs/roadmap/ROADMAP-01.md`. Row 00 builds the ports (interfaces only), `app/config/tenants.py` and the no-core-branching test. Each adapter is built in the row that first uses it.

**Keep the loop fast; there are about 25 build hours in total.**
- INTENT: the who, outcome and out-of-scope for each row are already in `docs/build-plan.md` (Scope table) and this file. Draft the INTENT from them and ask Hoang only about real gaps.
- SPEC: edge cases already decided in `## Rules` are pre-marked *now*. Only ask about new ones.
- Keep each STOP summary to 12 lines or fewer, as WORKFLOW.md says.
- If a feature runs more than an hour past its build-plan block, say so at the next STOP and propose an item from the build plan's cut list.
- If `docs/templates/` or `.claude/hooks/where-we-are.sh` is missing, say so at the first STOP. Don't invent them silently.
- Don't add a dependency, service or framework that isn't listed below without asking.
- If a rule here is unclear or contradicts the plan, ask. Don't guess.

## Stack (fixed; exact versions)
- **Python 3.15.2**, Docker image `python:3.15.2-slim`. FastAPI, psycopg 3 (SQL by hand or SQLAlchemy Core, no ORM), Jinja2, pytest. Pin every package in `requirements.txt`. If a package has no wheel for Python 3.15 and pip tries to build it from source, **stop and tell Hoang**. Don't change the Python version yourself.
- **htmx 4.0.2**, vendored as `app/web/static/htmx-4.0.2.min.js` (from `https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/htmx.min.js`). If that version doesn't exist, stop and ask; don't pick another version yourself. Never use an unversioned CDN URL or a plain `npm install htmx.org`: npm's `latest` tag still serves 2.x. htmx 4 is **not** htmx 2, so read the official htmx 4 docs and migration notes before writing `hx-*` markup:
  - Attribute inheritance is off by default. Put attributes on the element that fires, or use the `:inherited` suffix.
  - 4xx and 5xx responses are swapped into the page by default. Return error fragments deliberately.
  - It uses `fetch()`, history no longer snapshots the DOM, and several event names changed.
- **PostgreSQL 18.6**, image **`postgres:18.6-alpine3.24`**, which Hoang has already pulled; don't change the tag. Postgres 18 images moved the data directory, so mount the named volume at **`/var/lib/postgresql`**, not `/var/lib/postgresql/data`; check the image docs if startup fails. **Postgres is also the queue**: an `outbox` table plus a worker loop using `SELECT ... FOR UPDATE SKIP LOCKED`. No Redis, Celery or Kafka.
- Also allowed (approved Dec 3): **uvicorn** (runs FastAPI), **httpx** (FastAPI's TestClient, and adapters' HTTP calls to the simulators), **PyJWT** (dev JWT, HS256 only). **python-multipart** (approved Dec 3: FastAPI file uploads for board imports).
- The worker is a separate process in the same image (`python -m app.worker`), and is its own Compose service.
- The simulators are their own Compose service too, `sims` (decided Dec 4, SPEC-02): same image, `uvicorn app.sims.main:app` on port 8001, serving only the simulator routers. Adapters call it by URL from settings. Tests start their own sims process from the same entry point on `127.0.0.1:8101` against `pragmati_test`, and reach it over real HTTP.
- No React and no JS build step. One repo, one `docker compose up`.

## Architecture: ports and adapters (from Hoang's submitted Week 2 brief, ADR-2026-001; don't deviate)
"One shared ATS core, decoupled from HCM, with per-client adapters. A new client is a new adapter, never a change to the core."

- **The core has no branches.** Candidate pool, import, dedupe, submittals, hires and outbox are client-neutral. There is **no `if tenant == "carbon_bank"`** in `app/core/`. Which adapter a tenant uses comes from a config map (`app/config/tenants.py`). The Week 2 brief says to reopen the ADR if review finds client-specific branching in the core, so this rule is graded.
- **Five ports**, matching the Week 2 architecture diagram. Three differ in code; two differ only in config and aren't built here.

| Port | Carbon Bank adapter | Silico adapter | In this prototype |
|---|---|---|---|
| `HcmDirectoryPort` | `PeopleCoreDirectory`: validates national ID and branch code against the PeopleCore simulator; reads are allowed during the payroll lock (only hand-off writes are held) | `NoHcmDirectory`: standalone; always valid | Build |
| `HiringEventsPort` | `PeopleCoreHandoff`: hand-off through the outbox, **held during the lock** | `BenchErpEvents`: signed events to the Bench ERP, async with retries | Build |
| `ApprovalPort` | Hiring manager approves | Recruiter, then the client approves | **Stub only**: `AutoApprove` for both, so the core step "confirm to offer after the client's approval says yes" exists. Real approval flows are out of scope. |
| `ScoringPort` | Vietnam-hosted model | same | Not built (AI is out of scope) |
| `StoragePort` | Postgres + pgvector, RLS by tenant and role | same DB, RLS by pod | Plain Postgres with RLS; no pgvector |

- **Inbound adapters** (Week 2 names): recruiter workbench (the htmx UI), unified import, REST API. The guest portal is out of scope. Board parsers (ITviec, TopDev, LinkedIn) live inside the unified import adapter; they are not a port.
- The worker reads the outbox and calls `HiringEventsPort` through the tenant's configured adapter.
- **Simulator boundary:** the simulators connect to Postgres as their own role, `sim_role`, which can touch only `sim_*` tables. The app role has no grants on `sim_*`. Adapters reach the simulators over HTTP (httpx), never through the database.
- Folder layout: `app/core/`, `app/ports/`, `app/adapters/carbon_bank/`, `app/adapters/silico/`, `app/adapters/inbound/`, `app/sims/`, `app/web/`, `app/worker.py`.
- Add a test, `tests/test_no_core_branching.py`, that greps `app/core/` for tenant names and fails if it finds any.

**API paths and rules (from the Week 2 API table; use these exact paths)**
- `POST /v1/candidates/import`: requires an `Idempotency-Key` header and returns `202`.
- `POST /v1/erp/events`: Silico's ERP calls us. Verify the HMAC and **reply in under 500 ms**: reply first, then do the work in the background (Week 2 risk R6).
- `POST /v1/shortlists/{id}/approve`, `POST /v1/applications` and `DELETE /v1/candidates/{id}`: out of scope. Don't build them.

## Tenancy, RLS and the JWT stub
- The brief asks for "RLS / guest JWT stubs". The header picker (Carbon Bank recruiter / Carbon Bank HR exec / Silico Pod A / Pod B / Pod C) **issues a dev JWT** (HS256, local secret) with claims `tenant_id`, `pod_id` and `role`. It goes in a cookie. Carbon Bank's talent team is one pod, `cb-ta`; Silico's pods are `pod-a`, `pod-b`, `pod-c`. The HR exec persona has role `hr_exec`, and the others have `recruiter`.
- Middleware verifies the JWT, then opens a transaction and runs `SET LOCAL app.tenant_id`, `SET LOCAL app.pod_id` and `SET LOCAL app.role` (via `set_config(..., true)` so the values are parameterised). RLS policies read these with `current_setting('app.tenant_id', true)`.
- **The app must connect as a non-superuser role that does not own the tables.** Use `ALTER TABLE ... FORCE ROW LEVEL SECURITY`. Superusers and table owners bypass RLS silently. This is the most likely way to fail the "notes don't leak" demo.
- RLS applies to: `pod_notes` (by pod), `candidates` (by tenant), and a `confidentiality_tier` column (see `exec_band_L9` below).
- Guest review links are out of scope. Only the JWT stub is needed.

## Domain facts (from the handout; don't change them)
- **Carbon Bank**: bank, 3,400 staff, 42 branches, locked-down Citrix VDI with a 15-minute idle timeout. Core HR system is **PeopleCore**, and payroll is **VN-PaySync**. Recruiters import ITviec, TopDev and LinkedIn exports by hand, and ITviec ZIP exports expire in 48 hours. Today, uploading more than 25 CVs gives HTTP 504.
- **CB-F9 today**: accepted hires are batched into `Carbon_Matrix_Hire_Tracker_v14.xlsm` and bulk-uploaded as CSV in the **Friday 14:00–17:30 ICT** window before the **VN-PaySync 48-hour monthly payroll lock**. Rows are rejected for a duplicate national ID or a bad branch code. Disrupting the lock window costs **2.0× SLA credits**.
- **Silico**: offshore engineering firm, 1,900 engineers, **18 client pods**, 180+ placements a quarter. Its availability system is the **Bench ERP** (Bench-Allocation ERP). Today a roll-off is only DM'd to the original pod, so 17 of 18 pods never see it. Placements are re-keyed into the ERP by hand (0.5–2 days). The target is a **signed outbound webhook under 500 ms**.

## Rules (decided; marked ASSUMPTION where the case doesn't say)
Rules added during the build go at the end of this section, one line each.
- **Dedupe:** two records are the same person if the normalized email **or** normalized phone matches. Normalize email by lower-casing and trimming. Normalize VN phones to E.164 (`0xxxxxxxxx` → `+84xxxxxxxxx`). Never match on names. `candidates` keeps the email and phone **as entered** plus the normalized copies `email_norm` and `phone_norm`. Dedupe matches on `email_norm` or `phone_norm` within the tenant against **every email and phone ever seen** for a candidate: `candidate_sources` keeps each board row's contacts as given plus normalized copies (indexed), and `candidates` keeps one display copy of each contact (unique index on each). Contacts pointing to two different candidates → needs review (`matches_two_candidates`). No hashes: recruiters need to read the contact details, and VN phone hashes can be guessed back anyway. Contacts are protected by the same tenant RLS as the rest of the row. A contact (email or phone) replaces the displayed one only if it's new to that candidate; name, skills and CV text overwrite whenever the row has them. Every source board is kept in `candidate_sources`. ASSUMPTION.
- **PII never leaves the database.** No email, phone, name, national ID or CV text in `events.properties`, logs, webhook payloads or error messages. Refer to people by `candidate_id` (or `hire_id`). A test scans `events` for `@` or `+84` and fails if it finds one.
- **PeopleCore hand-off (decided Dec 3, reworded Dec 4 at SPEC-02):** the outbox stores only `hire_id`. The core reads the hire fresh at send time and passes it to the adapter. Inbound adapters open the transaction and set tenant context (Week 2: "tenant context set per transaction at the inbound port"). Outbound adapters (everything in `app/adapters/` except `inbound/`) never receive a database connection; `tests/test_adapters_no_db.py` checks it. Row 03's `BenchErpEvents` follows the same pattern. The request to the PeopleCore simulator legitimately carries the name and national ID, so it is excluded from the PII scan. Instead a test checks that those values appear only in that request, never in events, logs or the outbox. The Bench ERP webhook stays in the scan and carries IDs only.
- **Worker role `system`:** the worker connects as its own DB role `pragmati_worker` and sets `app.role = 'system'`, which RLS honours only for that DB role (the web app setting it gains nothing) and always within one tenant. A row matching a candidate the uploader can't see (e.g. `exec_band_L9`, on a current or old contact) is never merged; it becomes `needs_review` `restricted_match`, visible only to `hr_exec`, and the uploader sees only "N rows held for HR review" (no name, no tier, no hint).
- **Consent is never invented:** imported candidates get `consent_at` NULL and `consent_source = 'board_export_unverified'`; the profile says "Consent not verified".
- **`import_rows` keeps the raw row** (under tenant RLS) so a `needs_review` row can show the recruiter what to fix.
- **Import:** `POST /v1/candidates/import` (with an `Idempotency-Key` header; a repeat key returns the same `job_id`) returns **202** with `job_id` at once and never parses inline. The worker parses rows. A row missing name and also missing both email and phone goes to `needs_review`, and the batch continues. A 60-row file must import without errors (this is the ">25 CVs gives 504" problem, fixed).
- **National ID (CB-F9):** checked by `HcmDirectoryPort` (Carbon Bank's `PeopleCoreDirectory`). A Vietnamese CCCD is exactly 12 digits. Reject one that is malformed, a duplicate of an ID already in the PeopleCore simulator, or a duplicate of a hire already `pending` or `held` in our own outbox (two held hires with the same ID would both pass the PeopleCore check). The branch code must exist in the seeded branch list. Validate straight away, even during the payroll lock: the lock freezes writes to PeopleCore, not reads, so the answer can't go stale. Re-validate just before sending, after the lock lifts, as a safety net. A rejected hire goes back to the recruiter with a reason and **never** reaches the outbox. ASSUMPTION: 12-digit format.
- **Payroll lock:** the Week 2 brief puts the lock on **the 23rd** of each month, and the handout says it lasts **48 hours**. The simulator shows that window, and has a **lock toggle** that overrides it for the demo. While locked, the simulator returns `423 Locked` to hand-off writes; directory reads still work. `PeopleCoreHandoff` reports it as a `held` delivery, and the core marks the hire `held` (not a failure), keeps it in the outbox, and retries when the lock is off. ASSUMPTION: the window starts at 00:00 ICT on the 23rd.
- **Outbound webhook (SI-F9):**
  - Header `X-Pragmati-Timestamp`: unix seconds.
  - Header `X-Pragmati-Signature`: `sha256=` + hex(HMAC-SHA256(secret, f"{timestamp}.{idempotency_key}.{raw_body}")). The key is signed (decided Dec 4, SPEC-03), so a changed key fails verification.
  - Header `Idempotency-Key`: the outbox row's idempotency key (`handoff:<hire_id>:<round>`, reworded Dec 4, SPEC-03).
  - The simulator rejects a signature mismatch (including a changed key) with `401 bad_signature`, or more than 300 s of clock skew, and ignores repeat idempotency keys.
  - Retry with backoff of 1 s, 2 s, 4 s. After **3 failed attempts**, mark the row `dead` and emit `webhook_alert`. Log `latency_ms` per attempt.
- **Inbound roll-off (SI-F2):** the Bench ERP simulator sends a signed `engineer.rolled_off` event (same scheme; its `Idempotency-Key` is the ERP's event id) to `POST /v1/erp/events`. The ATS verifies the signature, replies `202` in under 500 ms, then in the background sets `candidates.availability = 'available'` with a release date, and the engineer must appear in the cross-pod search straight away.
- **Multi-pod lock:** confirming a placement for a candidate withdraws that candidate's active submittals in every other pod, in the same transaction. Emit `submittal_withdrawn` for each, and `submittal_collision_blocked` if another pod tries to submit them afterwards.
- **Idempotency everywhere:** every outbox row has a unique idempotency key, and the worker is safe to run twice.
- **Fail closed:** a request without a valid tenant context gets `401`, never a default tenant. RLS with no `app.tenant_id` set returns zero rows.
- **NEVER work on main.** Check the branch before any change. main changes only by merging after Hoang's OK.
- **The UI never shows another pod's name (decided Dec 4):** a pod name is a client account, and naming the pod that is working a candidate leaks its demand (SI-F3). Show "your pod", "another pod" or "N other pods": the contacted flag ("contacted this week by another pod"), "active in your pod" / "active in N other pods", and in row 03 "withdrawn: placed by another pod". Pod ids stay in stored `events`, but the event console redacts them at read time: other pods' ids show as `another-pod`, and a `candidate_id` the viewer can't read (exec_band_L9, unknown) shows as `hidden`. Stored events are never changed.
- **An empty tenant setting is treated as no tenant; the database refuses rows without a valid tenant (decided Dec 4, FIX-01):** every `tenant_id` column is a foreign key to `tenants`, every RLS policy compares against `nullif(current_setting('app.tenant_id', true), '')`, and `emit()` and `enqueue()` do the same. A new client needs a `tenants` row (a migration) as well as its entry in `app/config/tenants.py`. The same holds for pods: every pod column is a composite foreign key `(tenant_id, pod)` to `pods`, the pod policy compares against `nullif(current_setting('app.pod_id', true), '')`, and a new pod needs a `pods` row.
- **Outbox retries (decided Dec 3, PLAN-01):** 3 attempts in total for every outbox row: fail → wait 1 s → fail → wait 2 s → fail → `dead`. The 4 s step is unused while `MAX_ATTEMPTS = 3`. **An attempt counts only when the handler actually runs** (decided Dec 4, FIX-02): the claim is a lease, the try is counted in its own committed statement just before the handler, and a lock miss or a lock wait over 2 s leaves the row `pending` with `attempts` unchanged (not a failure).
- **Human checks (decided Dec 4):** a card with a browser step adds its checklist to the PLAN's "Human checks" section with a blank `Result:` line; when Hoang reports a result, record it there with the date (never fill one in unreported); at PROOF copy the results into the PROOF log against their AC ids. Every PLAN has the section (`docs/templates/PLAN.md`).
- **Never run `git checkout`, `git reset` or `git stash` over uncommitted work (decided Dec 4):** commit first, then do the risky step. The same goes for `git restore` and `git clean`. To read or compare an older version, use `git show <rev>:<path>` or `git diff`; to undo an experiment, save a copy of the file first. A mutation check that restores a file must restore it from a copy or a commit, never from whatever git last saw.
- **Logs record route templates, never query strings or raw paths (decided Dec 4, C-01-014):** "name contains" is a GET, so a name would reach `docker compose logs` through uvicorn's access log. That log is off (`--no-access-log`); `app/web/access_log.py` writes one line per request: method, route template (`/pool/results`, `/candidates/{candidate_id}`, or `unmatched`), status, `latency_ms`. `tests/test_access_log.py` checks it, and PROOF pipes `docker compose logs` through `tests/scan_logs.py`.
- **National ID in forms (decided Dec 4, SPEC-02):** sent in a POST body only, never in a URL, query string or redirect. Errors name the problem ("National ID must be 12 digits") and never echo the value. A rejected form is re-shown in place with the field filled in. The forms are part of the PII and log scans in PROOF.
- **`hire_handoff` in `tenants.py` (decided Dec 4, SPEC-02)** means "this tenant's hand-off adapters exist", not "a Carbon Bank feature". In row 03, Silico placements go through the same hires core, outbox and `HiringEventsPort` (`BenchErpEvents`, `NoHcmDirectory`), and Silico's flag flips to `True`. There is no separate placement path.
- **HCM keys are nullable (decided Dec 4, SPEC-02; ADR-2026-001 supersedes ADR-2022-014, "NOT NULL HCM keys removed"):** `hires.national_id` and `branch_code` may be NULL in the schema. The tenant's `HcmDirectoryPort` adapter decides what it requires: `PeopleCoreDirectory` rejects a missing one (`national_id_missing`, `branch_code_missing`); `NoHcmDirectory` doesn't need them.
- **Secrets:** each new secret goes in `.env.example` with a dummy value; the real `.env` stays out of git.
- **Held hand-offs (decided Dec 4, SPEC-02):** a `423` parks the outbox row as `held` with `next_try_at = now() + HELD_RETRY_SECONDS` (env, default 2 s, in `.env.example`) and never counts a try. After the lock lifts, the hire is sent within 5 s.
- **One in-progress hire per candidate (decided Dec 4, SPEC-02):** a partial unique index on `hires` (`tenant_id`, `candidate_id`) where status is in `HIRE_IN_PROGRESS` (`accepted`, `rejected`, `queued`, `held`, `failed`), one named constant in `app/core/hires.py` that a test compares with the index. `sent` and `cancelled` don't block (re-placement). A corrected offer updates the existing hire through Confirm and never inserts a new one. A `failed` hire has Retry (back to `queued`, attempts reset, `hire_retried`). Cancel (`cancelled`, `hire_cancelled`) works from `accepted`, `rejected` and `failed`; a `queued` or `held` hire says "Sent to PeopleCore, contact HR to reverse". Retry and Cancel are one conditional `update … where status = any(…)` each, so they never race the worker or a Confirm (`409` if the status moved).
- **Never edit a migration after it has run on any database. Add a new migration instead (decided Dec 4). This is enforced (decided Dec 4, after C-03-002):** the runner stores each file's SHA-256 in `schema_migrations.checksum` when it applies it (001–008 were backfilled once from their files), and before applying anything it refuses to start (`MigrationChanged`, so `init` fails) if an applied file's hash no longer matches or the file is gone. `tests/test_migration_checksums.py` checks it.
- **Retryable and permanent failures (decided Dec 4, before C-02-007):** `Delivery` carries `retryable`, set by the outbound adapter on every Delivery (no default; a missing value fails a test). A timeout, an unreachable host, a `5xx` and a `429` are retryable: the 3-attempt rule above applies. Any other `4xx` is permanent: the row goes `dead` at once, after the one attempt already counted, with its code (the hire is `failed`; row 03's webhook raises `webhook_alert`). `BenchErpEvents` uses the same flag. A `423` is a hold, never a failure.
- **The core never names a client's system (decided Dec 4, before C-02-007):** messages in `app/core/` are templates with a `{system}` slot, filled from the tenant's `handoff_system_name` and `held_message` in `app/config/tenants.py` ("PeopleCore" and "Waiting for the payroll lock to lift" for Carbon Bank; "Bench ERP" and "Waiting for the Bench ERP to accept hand-offs again" for Silico). `tests/test_no_core_branching.py` searches `app/core/` for PeopleCore, VN-PaySync, Bench ERP and payroll, as well as tenant names.
- **The placement lock follows availability (decided Dec 4, SPEC-03):** confirming a placement sets `candidates.availability = 'placed'`; the block holds while it is `placed`, and a verified Bench ERP roll-off (→ `available`) or a Cancel of that placement lifts it. Labels ("Placed by your pod" / "Placed by another pod") come from `availability`, never from hires; while `placed`, no pod sees Log contact or Record placement. The side effects run only when the tenant's `placement_locks_candidate` is `True` (Silico); the web layer passes it to the core as an argument. Carbon Bank's hire flow stays exactly as PROOF-02.
- **Hires are pod-private (decided Dec 4, SPEC-03):** RLS on `hires.pod_id` (worker-system excepted). When the one-open-hire index blocks a pod because another pod's hire is in progress, it sees only "In progress in another pod": no hire id, no pod.
- **A data backfill in a migration lifts FORCE RLS around that statement (decided Dec 4, C-03-002, after a failure):** migrations run as the table owner, and `FORCE ROW LEVEL SECURITY` applies RLS to the owner too, so an `update` with no tenant set silently changes nothing (008's `hires.pod_id` backfill failed this way on the demo DB). Wrap it in `alter table … no force row level security;` … `alter table … force row level security;` inside the same migration, and test a migration against a DB that already has rows. **Every backfill ends with a check that raises if any row is still unfilled**, so a silent no-op fails the migration, e.g. `do $$ begin if exists (select 1 from hires where pod_id is null) then raise exception 'backfill left hires.pod_id empty'; end if; end $$;` (008 predates this; its `set not null` right after the backfill did that job). `tests/test_tenant_guard.py` checks that every tenant table has `relforcerowsecurity = true` after all migrations.
- **Handlers may ask for their outbox row's id (decided Dec 4, C-03-004 STOP):** the worker passes `outbox_id=` to a handler's `run_job` / `on_dead` only if the method has that parameter (rows 01–02's handlers don't and are unchanged). A handler looks its row up by that id, never by its payload: two events can carry identical payloads.
- **Resend recovers a dead roll-off (decided Dec 4, C-03-004 STOP):** a signed roll-off whose event id is already known gets `202 duplicate` and changes nothing while its outbox row is pending, running or done. If that row is `dead`, the same body resets the same row (`outbox.reset`), emits `rolloff_requeued` and answers `202 requeued`; a different body answers `409 event_mismatch` and changes nothing.
- **`POST /v1/erp/events` connects as its own DB role, `pragmati_integration` (decided Dec 4, C-03-004b):** grants only `select`, `insert` on `outbox`, `update` on the columns `outbox.reset` writes, `insert` and `select (id)` on `events` (migration 009). A restrictive RLS policy for that role only (migration 010) limits it to outbox rows of kind `availability.released` (select, insert, update), so it can't see or requeue a hire hand-off. No other code uses `integration_tx`; `tests/test_integration_role.py` checks the grants exactly and that candidates, submittals, hires and pod_notes are refused.
- **One lock order for rows (decided Dec 4, C-03-006 STOP): outbox row → candidate row → hire row → submittals.** Every transaction takes only the rows it needs, in that order, and never goes back to an earlier one: Confirm, Record placement, Cancel and Log contact lock the candidate (`placements.lock_candidate`, `for update`) before the hire or a submittal; the worker holds its outbox row, then the hire (hand-off) or the candidate (roll-off); Retry locks the dead outbox row before the hire. Inserting a new outbox row locks no existing one. A new path that needs two of these follows the same order; `tests/test_placement_lock.py` has the Cancel-vs-worker test.

## Tables (from the plan)
`tenants`, `pods`, `candidates`, `candidate_sources`, `pod_notes`, `submittals`, `import_jobs`, `import_rows`, `hires`, `branches`, `outbox`, `events`, plus simulator-owned tables prefixed `sim_` (`sim_peoplecore_workers`, `sim_bench_engineers`, `sim_webhook_log`, `sim_settings`).

## Seed data (`python -m app.seed`; brief: "bilingual 4–9p CVs, duplicate board entries, bench roll-offs, exec_band_L9 & multi-pod fixtures")
- **Carbon Bank:**
  - About 60 candidates across 3 board exports in `fixtures/`: ITviec JSON, TopDev CSV and LinkedIn CSV. Field names are our own mock shapes, documented in the README.
  - About 10 people appear on more than one board, and 2 rows are malformed.
  - CV text is a bilingual VN/EN text field, 4–9 "pages" of plausible content. No real PDFs.
  - 3 accepted offers: one valid, one with a bad CCCD, and one that collides with the payroll lock.
  - One candidate has `confidentiality_tier = 'exec_band_L9'` and is visible only to role `hr_exec`. This proves the case's salary-band leak is closed.
- **Silico:**
  - 3 pods (out of 18 in the case) and about 40 engineers.
  - 5 engineers can be rolled off from the Bench ERP simulator, including one **Senior Go engineer** who is the answer to clinic task 3.
  - 1 engineer has active submittals in two pods (the collision case).
- **Both:** one confidential note per pod, with text like "CONFIDENTIAL Pod A: client budget 9k/mo".
- All names, phones, emails and IDs are fake. Make them obviously fake (e.g. `@example.vn`).

## Telemetry (Artifact 12)
- Every user action and worker step writes one row to `events` with: `event_name`, `ui_trigger`, `tenant_context` (`tenant_id`, `pod_id`, `role`), `properties` (JSON), and `ts`. **No raw PII in `properties`**: use IDs and counts only. `emit()` enforces this with an **allowlist** per `event_name` (allowed keys and types: UUID ids, bounded counts, `latency_ms`, `duration_sec`, codes from a fixed list); anything else raises. A row that adds an event extends the allowlist in `app/core/events.py`. A test searches events and stored payloads for every seeded name, email, phone (3 forms) and national ID.
- Events: `import_started`, `import_completed` (rows, merged, needs_review, `duration_sec`), `import_row_discarded`, `import_failed`, `pod_note_added`, `contact_logged`, `pool_search` (`latency_ms`, pods_covered, results), `hire_validated`, `hire_rejected` (reason), `handoff_sent`, `handoff_held`, `handoff_released`, `handoff_failed`, `hire_retried`, `hire_cancelled`, `bench_rolloff_received`, `rolloff_failed` (erp_id, outbox_id, reason: a roll-off whose outbox row went dead), `rolloff_requeued` (erp_id, outbox_id: a Resend brought that dead row back), `webhook_delivered` (`latency_ms`, attempts), `webhook_alert`, `submittal_withdrawn`, `submittal_collision_blocked`, `demo_reset` (counts only; written by `--reset-hires`).
- A side-panel **event console** on every page polls `GET /events/recent` every 2 s with htmx and shows the JSON (redacted per viewer at read time, see the pod-name rule).

## Out of scope (don't build)
AI scoring and citations, CV anonymization, guest review links and portal, approval workflows, real PDF parsing, real auth, hosting.

## Commands (keep these working)
- `docker compose up --build`: app on :8000, sims on :8001, worker, db.
- `docker compose exec app python -m app.seed --reset`: wipe and re-seed (deliberate only). Plain `python -m app.seed` (run by the `init` service on every start) applies migrations and seeds only an empty DB, so a restart never wipes data.
- `docker compose exec app python -m app.seed --reset-hires` (from row 02): clears only **Carbon Bank's** hires (never Silico's placements, availability or submittals; decided Dec 4, C-03-002), their outbox rows and the PeopleCore simulator's received hires, resets the lock to `auto`, and restores the 3 seeded hires. Imports survive, so it's safe between clinic participants. It also writes a `demo_reset` event; the event console shows only events from the latest `demo_reset` on, with a "show all" checkbox, and nothing is deleted.
- `docker compose exec app pytest`
