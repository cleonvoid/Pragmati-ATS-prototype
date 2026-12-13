# SPEC-13: Job posting to boards

**Status:** Approved (Dec 11, Hoang)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** [INTENT-13](../intent/INTENT-13.md) (Approved Dec 11, Hoang; all leans)

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-13-01 | Define client-neutral `JobBoardPort` (`app/ports/job_boards.py`) with `publish(channel, payload, idempotency_key) -> Delivery`, `remove(channel, external_id, idempotency_key) -> Delivery`, and `list_careers(tenant_id) -> list[dict]`, backed by HTTP adapter `SimJobBoards` (`app/adapters/job_boards/sim_boards.py`, never touches DB). Per-tenant configured channels live in `app/config/tenants.py`: `carbon_bank` → `["itviec", "topdev", "linkedin", "careers"]`; `silico` → `["linkedin", "careers"]`. Zero client or board names in `app/core/`. | OUT-13-01 |
| FR-13-02 | A recruiter or HR exec in a requisition's pod publishes an `open` requisition to one or more of the tenant's configured channels (`POST /requisitions/{id}/postings`). Creates at most one `job_postings` row per `(requisition_id, channel)` with a deterministic, PII-free `source_tag` (`req-<8hex>-<channel>`), and enqueues `posting.publish` in the outbox (`idempotency_key = posting-publish:<posting_id>:<round>`). Repeating Publish for an already-queued/live channel is a no-op (no duplicate posting or outbox row). | OUT-13-01 |
| FR-13-03 | Only an `open` (approved) requisition can be posted: refused with `409` (`requisition_not_open`) in `app/core/postings.py` **and** refused in PostgreSQL by trigger `job_postings_require_open_requisition` on `job_postings`. | OUT-13-02 |
| FR-13-04 | New job board simulators in `app/sims/boards.py` (`sim_role`, `sim_board_postings` + `sim_board_faults`) serve ITviec, TopDev, LinkedIn, and Careers over HTTP (`/sim/boards/{channel}/jobs`). Both `POST` (publish) and `DELETE` (remove) are idempotent on `(channel, tenant_id, requisition_ref)` / `idempotency_key`, so re-running the worker or retrying creates exactly 1 ad per board. `/sim/boards` renders an HTML board inspector (linked from `sims /`) with fault controls and a sample tagged applicant export download. | OUT-13-01 |
| FR-13-05 | Public read-only careers page on the ATS (`GET /careers/{tenant_id}`, no login required) fetches live `careers` postings for that tenant from `sims` over HTTP via `JobBoardPort.list_careers(tenant_id)`. Shows only title, headcount, branch code (if any), source tag, and posted timestamp — zero candidate PII, zero pod names, zero DB credentials. Unknown tenant → `404`; sims down → `503`. `POST /v1/applications` remains out of scope. | OUT-13-01, OUT-13-02 |
| FR-13-06 | Add `'closed'` to `requisitions.status` and `POST /requisitions/{id}/close` (pod `recruiter`/`hr_exec` only). A PostgreSQL trigger `requisitions_check_transition` allows `pragmati_app` ONLY `open → closed` (preserving Row 10's approval boundary). Closing an `open` requisition sets `status = 'closed', closed_at = clock_timestamp()`, transitions every non-removed posting to `'removing'`, and enqueues idempotent `posting.remove` outbox rows (`posting-remove:<posting_id>:<round>`). Worker calls `JobBoardPort.remove()`, marking ads `'removed'` on the board simulators and disappearing from `GET /careers/{tenant_id}`. | OUT-13-02 |
| FR-13-07 | Transient board errors (timeout, unreachable, `5xx`, `429`) set `Delivery.retryable = True` and retry 3× via the outbox (`1s`, `2s`, then `dead`); permanent `4xx` sets `retryable = False` and fails immediately. On `dead`, `on_dead` marks `job_postings.status = 'failed'` with `last_error` code. Recruiters can click **Retry** (`POST /requisitions/{id}/postings/{posting_id}/retry`), incrementing `round` and re-queueing `posting.publish` (if requisition is still `open`) or `posting.remove` (if requisition is `closed`). | OUT-13-01, OUT-13-02 |
| FR-13-08 | `source_tag` flows back into candidate imports: `POST /v1/candidates/import` and `/imports` accept an optional `source_tag` (picker of the pod's postings on `/imports`, or form field on API), and board exports accept an optional row-level `source_tag` key/column (ITviec JSON `"source_tag"`, TopDev/LinkedIn CSV `source_tag`) without altering required columns or existing fixture counts (`42 created / 21 merged / 2 needs review`). `pool.import_row()` saves `source_tag` (row-level wins over job-level) and matched `posting_id` on `candidate_sources`, displayed on the candidate's Sources tab. | OUT-13-03 |
| FR-13-09 | All 7 new events (`posting_queued`, `posting_published`, `posting_remove_queued`, `posting_removed`, `posting_failed`, `posting_retried`, `requisition_closed`) are allowlisted in `app/core/events.py` with zero PII and zero free-text titles. Restore 1-line htmx SHA-256 in `README.md`. | OUT-13-01..03 |

## Data

### Migration `db/migrations/024_job_postings.sql`

1. **`requisitions` updates:**
   - Replace status check constraint with `status in ('pending_approval', 'open', 'rejected', 'closed')`.
   - Grant `update (status, closed_at)` on `requisitions` to `pragmati_app`.
   - Trigger `requisitions_check_transition` (`BEFORE UPDATE OF status` on `requisitions`):
     - If `current_user = 'pragmati_app'`, refuse unless `old.status = 'open' and new.status = 'closed'` (`errcode = 'insufficient_privilege'`).
     - Prevents `pragmati_app` from ever bypassing Row 10 approvals (`pending_approval → open`, etc.).

2. **`job_postings`** (pod-private, `ENABLE` + `FORCE ROW LEVEL SECURITY`):
   - `id uuid primary key default gen_random_uuid()`
   - `tenant_id text not null references tenants (id)`
   - `pod_id text not null` (composite FK `(tenant_id, pod_id) references pods (tenant_id, pod_id)`)
   - `requisition_id uuid not null` (composite FK `(requisition_id, tenant_id, pod_id) references requisitions (id, tenant_id, pod_id)`)
   - `channel text not null check (channel in ('itviec', 'topdev', 'linkedin', 'careers'))`
   - `source_tag text not null check (source_tag ~ '^[a-z0-9][a-z0-9_-]{2,47}$' and source_tag !~ '[0-9]{8,}')`
   - `status text not null default 'queued' check (status in ('queued', 'live', 'removing', 'removed', 'failed'))`
   - `external_id text`
   - `round int not null default 1 check (round >= 1)`
   - `last_error text`
   - `published_at timestamptz`
   - `removed_at timestamptz`
   - `created_at timestamptz not null default now()`
   - `updated_at timestamptz not null default now()`
   - `unique (requisition_id, channel)` — at most one posting per `(requisition, channel)`
   - `unique (tenant_id, source_tag)` — unique source tag per tenant
   - `unique (id, tenant_id)` — composite FK target for `candidate_sources`
   - Trigger `job_postings_require_open_requisition` (`BEFORE INSERT` on `job_postings`): verifies `exists (select 1 from public.requisitions r where r.id = new.requisition_id and r.status = 'open')`; raises `check_violation` otherwise.
   - Policy `tenant_and_pod` (permissive, `FOR ALL`): `tenant_id = nullif(current_setting('app.tenant_id', true), '')` AND (`pod_id = nullif(current_setting('app.pod_id', true), '')` OR `(current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')`).
   - Grants:
     - `pragmati_app`: `SELECT, INSERT`, `UPDATE (status, round, last_error, updated_at)` on `job_postings`.
     - `pragmati_worker`: `SELECT`, `UPDATE (status, external_id, last_error, published_at, removed_at, updated_at)` on `job_postings`.
     - `pragmati_approver`: **zero** grants on `job_postings`.
     - `pragmati_eraser`: **zero** grants on `job_postings`.

3. **Source attribution columns (nullable, existing rows untouched):**
   - `import_jobs.source_tag text check (source_tag is null or (source_tag ~ '^[a-z0-9][a-z0-9_-]{2,47}$' and source_tag !~ '[0-9]{8,}'))`
   - `candidate_sources.source_tag text check (source_tag is null or (source_tag ~ '^[a-z0-9][a-z0-9_-]{2,47}$' and source_tag !~ '[0-9]{8,}'))`
   - `candidate_sources.posting_id uuid` + composite FK `(posting_id, tenant_id) references job_postings (id, tenant_id)`.

4. **Simulator tables (`sim_role` only, no RLS):**
   - `sim_board_postings (id uuid primary key default gen_random_uuid(), channel text not null check (channel in ('itviec', 'topdev', 'linkedin', 'careers')), tenant_id text not null, requisition_ref text not null, source_tag text not null, title text not null, headcount int not null, branch_code text, idempotency_key text not null unique, status text not null default 'live' check (status in ('live', 'removed')), posted_at timestamptz not null default now(), removed_at timestamptz, unique (channel, tenant_id, requisition_ref))`
   - `sim_board_faults (channel text primary key check (channel in ('itviec', 'topdev', 'linkedin', 'careers')), fail_next int not null default 0 check (fail_next >= 0), status_code int not null default 503 check (status_code in (400, 429, 500, 503)))`
   - `grant select, insert, update, delete on sim_board_postings, sim_board_faults to sim_role;`

### Lock order (`app/core/locks.py`)
Insert `"job posting": 4` right after `"outbox row": 3` (shifting `"import row"`..`"screening run"` to `5..12`) and add `posting_id: str | None = None` to `lock_for_update` (and `job_postings` to `LOCKED_TABLES` in `tests/test_lock_order.py`).
- Publish: `requisition` (0) → insert `job_postings` + insert `outbox`. Monotonic!
- Close requisition: `requisition` (0) → `job posting` (4) → insert `outbox`. Monotonic!
- Retry posting: `job posting` (4) → insert `outbox` (with incremented `round`). Monotonic!
- Worker (`posting.publish` / `posting.remove`): `outbox row` (3) → `job posting` (4). Monotonic!

## Flows

### Flow 1: Publish an approved requisition (happy path)
1. Carbon Bank requisition reaches `open` (after Branch + HQ/Risk approve); Silico seat arrives `open` from Bench ERP.
2. `cb_recruiter` opens `/requisitions/{id}`, selects channels (default: all configured channels `itviec`, `topdev`, `linkedin`, `careers`) and submits `POST /requisitions/{id}/postings`.
3. Core locks `requisition` (0), verifies `status == 'open'`, inserts missing `job_postings` rows (`status = 'queued'`, `source_tag = req-<rid[:8]>-<channel>`), enqueues `posting.publish` in `outbox` (`posting-publish:<posting_id>:1`), emits `posting_queued`.
4. Worker claims each `posting.publish` row, locks `outbox` (3) → `job posting` (4), reads requisition title/headcount/branch_code, verifies requisition is still `open`, and calls `JobBoardPort.publish(channel, payload, idempotency_key)` over HTTP to `sims`.
5. `sims` inserts into `sim_board_postings` (`on conflict (channel, tenant_id, requisition_ref) do update ... returning id`), returns `201`/`200` with `external_id`. Worker updates `job_postings set status = 'live', external_id = ..., published_at = now()`, emits `posting_published`.
6. Public `GET /careers/carbon_bank` shows the live role; `/sim/boards` shows all 4 live ads. Clicking Publish again or running the worker twice creates **zero** duplicate ads.

### Flow 2: Close requisition → automatic takedown
1. `cb_recruiter` clicks **Close requisition** (`POST /requisitions/{id}/close`).
2. Core locks `requisition` (0), verifies `status == 'open'`, updates `requisitions set status = 'closed', closed_at = clock_timestamp()`, locks and updates all non-removed `job_postings` to `status = 'removing'`, enqueues `posting.remove` (`posting-remove:<posting_id>:<round>`) for each, emits `posting_remove_queued` + `requisition_closed`.
3. Worker claims each `posting.remove`, calls `JobBoardPort.remove(channel, external_id or requisition_id, idempotency_key)` → `sims` marks `sim_board_postings.status = 'removed', removed_at = now()` (idempotent if already removed).
4. Worker updates `job_postings set status = 'removed', removed_at = now()`, emits `posting_removed`. `GET /careers/carbon_bank` no longer shows the closed role; `/sim/boards` shows all 4 ads removed.

### Flow 3: Transient failure & Retry
1. Fault injected on `topdev` (`POST /sim/boards/topdev/fail-next` with `count=3, status_code=503`).
2. Worker tries `posting.publish` 3× (`1s`, `2s`, then `dead` → `on_dead` sets `job_postings.status = 'failed', last_error = 'http_503'`, emits `posting_failed`).
3. Fault exhausted (or cleared); recruiter clicks **Retry** (`POST /requisitions/{id}/postings/{posting_id}/retry`). Core increments `round`, sets `status = 'queued'` (or `'removing'` if requisition is `closed`), enqueues fresh outbox key, emits `posting_retried`. Worker completes delivery cleanly.

### Flow 4: Source tag flows back into imports
1. Recruiter uploads an ITviec/TopDev/LinkedIn export on `/imports` selecting the posted job's `source_tag` (or via `POST /v1/candidates/import` with form field `source_tag=...`, OR with a `source_tag` column/key inside the export file itself).
2. Worker parses the export (`boards.py` keeps optional row-level `source_tag`) and runs `pool.import_row()`.
3. `pool._add_source()` resolves `source_tag = row["source_tag"] or job.source_tag`, looks up `job_postings.id` in the same tenant, and writes `(source_tag, posting_id)` onto `candidate_sources`.
4. Candidate page Sources tab renders the source tag badge (`data-source-tag`); existing fixture imports with no `source_tag` keep identical counts (`42 created / 21 merged / 2 needs review`).

## API contract

### ATS routes (all classified `NONE` in `test_cv_text_paths.py`)
| Method & Path | Who | Request | Responses |
| --- | --- | --- | --- |
| `POST /requisitions/{requisition_id}/postings` | recruiter, hr_exec (owning pod) | Form: `channels` (repeated list of channel codes) | `303 → /requisitions/{id}`; `403` (approver/delivery lead); `404` (other pod/missing); `409` (`requisition_not_open`); `422` (`channel_invalid`). |
| `POST /requisitions/{requisition_id}/postings/{posting_id}/retry` | recruiter, hr_exec (owning pod) | Form: none | `303 → /requisitions/{id}`; `403`; `404`; `409` (`not_failed`). |
| `POST /requisitions/{requisition_id}/close` | recruiter, hr_exec (owning pod) | Form: none | `303 → /requisitions/{id}`; `403`; `404`; `409` (`not_open`). |
| `GET /careers/{tenant_id}` | Public (no auth) | Path: `tenant_id` | `200` HTML read-only careers listing (`data-careers-list`); `404` unknown tenant; `503` board service unavailable. |
| `POST /v1/candidates/import` | Existing (extended) | Adds optional Form `source_tag` | Existing `202`/`400`/`401`/`409`/`413`/`422`; invalid `source_tag` format → `422`. |

### Simulator routes (`app/sims/boards.py`, all `NONE` in `SIMS_CLASS`)
| Method & Path | Request | Responses |
| --- | --- | --- |
| `GET /sim/boards` | none | `200` HTML inspector of all board postings, fault controls, sample export links. |
| `POST /sim/boards/{channel}/jobs` | Header `Idempotency-Key`; JSON `{tenant_id, requisition_ref, source_tag, title, headcount, branch_code?}` | `201` (new) / `200` (idempotent repeat) JSON `{external_id, channel, source_tag, status}`; `400`/`429`/`500`/`503` on injected fault; `422` invalid channel/body. |
| `DELETE /sim/boards/{channel}/jobs/{external_id}` | Header `Idempotency-Key`; optional query `?tenant_id=&requisition_ref=` | `200` JSON `{external_id, status: "removed"}` (idempotent if already removed); `400`/`429`/`500`/`503` on injected fault. |
| `GET /sim/boards/careers/{tenant_id}` | none | `200` JSON `{tenant_id, jobs: [{external_id, source_tag, title, headcount, branch_code, posted_at}]}` (only `channel='careers'` and `status='live'`). |
| `POST /sim/boards/{channel}/fail-next` | Form/JSON `{count: 0..10, status_code: 400|429|500|503}` | `200` JSON or `303 → /sim/boards`. |
| `GET /sim/boards/{channel}/jobs/{external_id}/sample-export` | none | `200` downloadable JSON/CSV sample export (1 obviously fake applicant carrying that posting's `source_tag`, `itviec`/`topdev`/`linkedin` only). |

### Events allowlist (`app/core/events.py`, zero PII)
- `posting_queued`: `requisition_id`, `posting_id`, `channel`, `source_tag`
- `posting_published`: `requisition_id`, `posting_id`, `channel`, `source_tag`, `latency_ms`
- `posting_remove_queued`: `requisition_id`, `posting_id`, `channel`
- `posting_removed`: `requisition_id`, `posting_id`, `channel`, `latency_ms`
- `posting_failed`: `requisition_id`, `posting_id`, `channel`, `action` (`publish`\|`remove`), `reason`
- `posting_retried`: `requisition_id`, `posting_id`, `channel`, `round`
- `requisition_closed`: `requisition_id`, `postings_removed` (`0..20`)

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input | now | Unknown or unconfigured channel → `422` (`channel_invalid`); empty channel list → `422`; malformed `source_tag` (bad chars or ≥8 consecutive digits) → `422` (nothing written). |
| Duplicates | now | Repeated Publish on same `(requisition, channel)` → no duplicate `job_postings` row (`unique (requisition_id, channel)`) and no duplicate outbox row. Repeated worker delivery or `POST /sim/boards/{channel}/jobs` → idempotent `200`, 1 ad on board. |
| Two people at once | now | Concurrent Publish & Close serialize on `lock_for_update(conn, requisition_id=...)` (rank 0). Concurrent worker publish & requisition close serialize on `job posting` (rank 4); if requisition closed before send, worker marks posting `removed` without publishing. |
| Failure and retry | now | Transient `503`/`500`/`429`/timeout → 3 outbox tries (`1s`, `2s`, `dead` → `failed`), recoverable via **Retry** button (`round + 1`). Permanent `400` → `failed` after 1 attempt. `GET /careers/{tenant_id}` when `sims` is down → clean `503`. |
| Permissions | now | Approvers get `403` on publish/retry/close (and hold 0 DB grants on `job_postings`). Delivery lead gets `403` (`needs_pod`). Other pod's requisition → `404` (RLS). `pragmati_app` cannot update `requisitions.status` except `open → closed` (DB trigger). |
| Money / time | n/a (money) / now (time) | No money fields. Timestamps from DB clock (`clock_timestamp()` / `now()`), rendered in ICT (`UTC+7`). |

## Security
- **Tenant & pod isolation:** `job_postings` has `tenant_id` FK to `tenants`, composite `(tenant_id, pod_id)` FK to `pods`, composite FK to `requisitions`, `ENABLE` + `FORCE ROW LEVEL SECURITY`, `nullif(...)` policies; registered in `test_tenant_guard.py`, `test_pod_guard.py`, `test_delivery_lead.py`.
- **Approval gate preserved:** `requisitions_check_transition` blocks `pragmati_app` from moving `pending_approval → open`; `job_postings_require_open_requisition` blocks inserting postings for non-`open` requisitions even in SQL.
- **Public careers page safety:** `GET /careers/{tenant_id}` uses zero DB connections, reads only live public job postings from `sims` over HTTP, never shows candidate PII, internal pod IDs, or internal UUIDs.
- **No PII in payloads/events/logs:** outbound board payloads contain only `{tenant_id, requisition_ref, source_tag, title, headcount, branch_code}`; `source_tag` regex forbids emails/phones/national IDs (`!~ '[0-9]{8,}'`); `test_zz_no_pii_in_events.py`, `test_cv_text_paths.py`, `test_adapters_no_db.py`, `scan_logs.py` all pass.
- **Seed & reset:** `app/seed.py --reset` clears `sim_board_postings` and `sim_board_faults` cleanly alongside existing `sim_*` tables.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-13-01 | Unapproved (`pending_approval`) or `rejected` or `closed` requisition cannot be posted: `POST /requisitions/{id}/postings` → `409` (`requisition_not_open`), and direct SQL `INSERT INTO job_postings` for a non-`open` requisition is refused by PostgreSQL trigger; `pragmati_app` direct SQL `UPDATE requisitions SET status = 'open'` is refused by PostgreSQL trigger. | FR-13-03, FR-13-06 |
| AC-13-02 | Publishing an `open` Carbon Bank requisition to all 4 channels (`itviec`, `topdev`, `linkedin`, `careers`) queues 4 outbox jobs and delivers exactly 1 live posting to each simulator channel and to `GET /careers/carbon_bank`; clicking Publish twice and re-running the worker leaves **exactly 1** ad per board (`sim_board_postings` count = 4). | FR-13-01, FR-13-02, FR-13-04, FR-13-05 |
| AC-13-03 | Silico `open` requisition publishes only to Silico's configured channels (`linkedin`, `careers`); requesting `itviec` for Silico → `422` (`channel_invalid`). Zero tenant or board names in `app/core/` (`test_no_core_branching.py`); `SimJobBoards` never touches DB (`test_adapters_no_db.py`). | FR-13-01 |
| AC-13-04 | Closing an `open` requisition (`POST /requisitions/{id}/close`) sets `status = 'closed'`, queues `posting.remove` jobs, and worker removes every live ad from `/sim/boards` and `GET /careers/{tenant_id}` (0 live ads left). | FR-13-05, FR-13-06 |
| AC-13-05 | Injecting `503` ×3 on `topdev` causes 3 outbox attempts → posting `failed` (`http_503`); clicking **Retry** increments `round` and succeeds once fault clears. Injecting permanent `400` fails after 1 attempt without retrying. | FR-13-04, FR-13-07 |
| AC-13-06 | Importing an applicant via `POST /v1/candidates/import` with `source_tag` (job-level) or with a row-level `source_tag` in ITviec JSON / TopDev CSV / LinkedIn CSV records `source_tag` and matched `posting_id` on `candidate_sources` and displays `data-source-tag` on `/candidates/{id}?tab=sources`. Existing 3 fixture imports without `source_tag` keep exact counts (`42 created / 21 merged / 2 needs review`). | FR-13-08 |
| AC-13-07 | Permissions & isolation: approvers get `403` on publish/retry/close and have 0 grants on `job_postings`; `silico_delivery_lead` gets `403`; another pod gets `404`; `GET /careers/{tenant_id}` works unauthenticated with 0 PII/pod names and returns `404` for unknown tenant. | FR-13-05, FR-13-06 |
| AC-13-08 | All guard tests pass: `test_tenant_guard.py`, `test_pod_guard.py`, `test_approver_role.py`, `test_delivery_lead.py`, `test_lock_order.py`, `test_adapters_no_db.py`, `test_no_core_branching.py`, `test_cv_text_paths.py`, `test_zz_no_pii_in_events.py`, `test_foundation_web.py`, `test_sims_landing.py`. | FR-13-01..09 |
| AC-13-09 | `scripts/proof_13.sh` proves AC-13-01..AC-13-08 against the live stack with `0 FAIL`, all existing proof scripts (`proof_01`..`proof_16`, `proof_deploy`) remain `0 FAIL`, logs scan clean (`0` PII, `0` 500s), and `docs/guide/HOW-TO.md` documents Row 13. | FR-13-09 |
