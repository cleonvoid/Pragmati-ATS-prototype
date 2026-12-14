# SPEC-14: Live dashboards, personal-data retention and erasure (Decree 13)

**Status:** Approved (Dec 9, Hoang; changed at PLAN-14: `ERASER_DB_PASSWORD` on app, worker, init only; KL-14-04; changed at C-14-001: board source ids nulled (FR-14-04), eraser `select (id)` on events; changed at C-14-003: eraser `update (updated_at)` on `shortlists` and `screening_results`, for `FOR UPDATE`; changed at C-14-004: migration 019 (eraser locks guest links, reads `import_jobs.board`, discards `fix_queued` rows), lock path adds guest links (2) and import rows (4), `409 busy`; dashboards move to 020; changed at C-14-007: the sweep reads due ids and tenant ids as the eraser (the worker can't see other pods' notes or shortlist items), the event context still says `system` and no pod; eraser `select (id)` on `tenants`; cut Dec 9 (D12): dashboards → row 14b, backlog B-43 (FR-14-13, 14, AC-14-09, AC-14-13's `dashboard_counts()` clause))  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** [INTENT-14](../intent/INTENT-14.md) · **Row:** 14 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **First card:** backlog
[B-11](../backlog/B-11.md) · **Branch:** `feat/14-dashboards-retention` · **Model:** Opus (personal data, deletion, roles, RLS)
**Migrations:** 017 onward; `MIGRATIONS_MAX=016` in `docker-compose.yml` until PROOF (never lower: the demo DB runs 016).

## Decisions (Hoang, Dec 9)
| Id | Question | Decision |
| --- | --- | --- |
| D1 | `candidate_id` / `hire_id` in events after erasure | **Kept.** Events are never changed; once our rows are gone the ids link to no one. |
| D2 | `erp_id` (Bench ERP maps it to a person) | **A Bench ERP candidate is not erasable here:** `409` "Managed by Bench ERP; erase there." **ASSUMPTION for Silico's decision-makers (SH-7, SH-8), not a settled rule** (A-14-01). |
| D3 | Guest comments | Delete the candidate's `shortlist_decisions` (comment included) and `shortlist_items`. Guest events keep ids only. |
| D4 | Screening rows | Delete `screening_results` and `scoring_cache` rows; remove the id from `screening_runs.candidate_ids` and lower `candidates` by 1. |
| D5 | The candidate row | **Tombstone in the database only:** same id, personal columns cleared, `erased_at` set, and hidden by RLS from every role but the eraser (FR-14-08). No page ever shows it: its URL is `404`, and dashboards show only counts ("Erasures: N"), never a row. The row exists so foreign keys (cancelled hires, submittals) stay valid. |
| D6 | Other tables | `candidate_sources`: delete. `pod_notes`: delete. `import_rows`: every personal field in `raw` and `edited` set to null, the row kept (job id, row number, status, reason) so past import counts stay true. `submittals`: kept, ids and codes only (every column checked: no free text). |
| D7 | Hires, outbox | **Refused (`409`)** while the candidate has any hire not `cancelled` (`sent` = hired; `accepted`, `rejected`, `queued`, `held`, `failed` = in progress). |
| D8 | Audit of the erasure | One `candidate_erased` event: `candidate_id`, `erasure_id`, row counts per table; `ui_trigger` says user or retention; `tenant_context` says who. |
| D9 | Who may erase | Tenant-wide roles only. Carbon Bank: `hr_exec`. Silico has **no tenant-wide persona today** (only Pod A/B/C recruiters), so this adds one: **"Silico · Delivery lead"**, role `delivery_lead`, **with no pod** (`pod_id` empty; FR-14-16, A-14-02). No pod-level erasure. `exec_band_L9`: `hr_exec` only. (Carbon Bank's personas all sit in its one pod `cb-ta`; Silico's lead can't, because a pod there is a client team.) |
| D10 | Retention rule | A consent field exists (`candidates.consent_at`; NULL for board imports, "Consent not verified"), so: **no consent, 12 months** without activity; **consent recorded, 24 months.** Days are constants; `--now` overrides the date for the demo. |
| D11 | Re-import after erasure | Allowed; a known limit (KL-14-01): a later board export recreates the person as a new candidate. No suppression list (the schema rules say "No hashes"). |
| D12 | Dashboards | Tenant-wide tiles for `hr_exec` and `delivery_lead`; own-pod tiles for recruiters; never another pod's name. First to be cut if late. **Cut Dec 9 (Hoang, D12) → row 14b, [B-43](../backlog/B-43.md).** |

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-14-01 | **`events` is append-only for the app and worker roles** (B-11): a migration revokes `update` and `delete` on `events` from `pragmati_app` and `pragmati_worker` (the integration role already has neither). A test checks the grants of every role on `events`. | OUT-14-03 |
| FR-14-02 | **Erase one candidate:** `DELETE /v1/candidates/{id}` and a button on the candidate page (allowed roles only), with a confirm step. The core function `erasure.erase(candidate_id, *, trigger, actor)` does it in **one transaction**, so it is all or nothing. | OUT-14-01 |
| FR-14-03 | **What erasure does, table by table:** `candidates` tombstone (`full_name` '', `email`, `phone`, `email_norm`, `phone_norm`, `seniority`, `available_from`, `availability` null, `cv_text` '', `skills` '{}', `erased_at` = now); `candidate_sources` deleted; `pod_notes` on the candidate deleted (every pod's); `import_rows` personal fields set to null (FR-14-04); `shortlist_decisions` on their items deleted, then those `shortlist_items`; `screening_results` and `scoring_cache` rows deleted, the id taken out of `screening_runs.candidate_ids` with `candidates` lowered (a run that would reach 0 keeps its row with `candidates` 0); a `cancelled` hire keeps its row with `national_id` set to null; `submittals` unchanged. **`events` and `outbox` rows are not touched** (ids only; see Security). | OUT-14-01 |
| FR-14-04 | **Import rows:** the rows linked to the candidate (`candidate_id`), **and** unlinked rows (`needs_review`, `discarded`) whose `raw` or `edited` email or phone normalises to one of the candidate's captured contacts. In `raw` and `edited`, every key is set to JSON null except an allowlist of non-personal keys per board: **skills and years of experience only** (TopDev `skills`, `years_experience`; ITviec `ky_nang`, `kinh_nghiem_nam`; LinkedIn `Skills`). The list is fixed in code and tested; unknown keys are nulled. **Board source ids are nulled too** (`topdev_id`, `itviec_id`, LinkedIn `Profile URL`): like `erp_id`, the board maps them back to the person. Row, job id, row number, status and reason stay, except that a `fix_queued` row becomes `discarded` (and its `import_row_status` row is deleted), so the worker never imports the cleared fix. The keep list is that of the row's own board (`import_jobs.board`). | OUT-14-01 |
| FR-14-05 | **Refusals, checked before anything changes** (`409`, a plain reason, nothing written): `hire_exists` (any hire not `cancelled`): "Has a hire: personal data stays while the hire is open or done."; `bench_managed` (a `bench_erp` source): "Managed by Bench ERP; erase there."; `screening_in_progress` (a `pending` or `running` screening result): "Screening in progress: try again in a minute."; `import_in_progress` (FIX-06, Dec 12: any import job of the tenant `queued`, or `running` and started in the last 15 minutes (FIX-08: older is a stuck job, and an erasure that goes ahead cancels it in the same transaction, `cancelled_by_erasure`, so a returning worker never reads it: FIX-09), whose file may hold this person): "Import in progress: try again in a minute." | OUT-14-01 |
| FR-14-06 | **Who:** `hr_exec` (Carbon Bank) and `delivery_lead` (Silico), from `app/config/tenants.py` (`erasure_roles` per tenant; the core gets the decision, never a tenant name). Anyone else: `403` "Only HR can erase a candidate." on a candidate they can see; `404` on one they can't (another tenant, `exec_band_L9` for a non-`hr_exec`, already erased). | OUT-14-01 |
| FR-14-07 | **Erasure runs as its own DB login role `pragmati_eraser`**, the same pattern as `pragmati_masker`. **Who connects:** two processes, each only inside `erasure.erase()`: the app process (uvicorn: `DELETE /v1/candidates/{id}` and the erase form) and the worker process (the retention sweep). **How:** `app/db/session.py` `eraser_tx(tenant_id)` opens a new connection with its own DSN (`ERASER_DB_PASSWORD`, in `.env.example` with a dummy value; **not** in the compose shared env: only the `app`, `worker` and `init` services get it, `init` only because `ensure_roles` creates the login and sets its password, and it already holds the superuser password; a test reads `docker-compose.yml` and fails if any other service has it), sets `app.tenant_id` and `app.role = 'eraser'`, runs one transaction and closes. No other module imports `eraser_tx` (a static test). **No switching in:** neither `pragmati_app` nor `pragmati_worker` (nor any other role) is a member of `pragmati_eraser`, so `SET ROLE pragmati_eraser` is refused; the eraser is `NOSUPERUSER NOCREATEROLE NOBYPASSRLS` and a member of nothing. It holds exactly the grants erasure needs (Data); the app and worker roles gain **no** delete on candidates, sources, notes or import rows. | OUT-14-01, 03 |
| FR-14-08 | **An erased candidate is gone for everyone in the database:** a restrictive RLS policy on `candidates` hides rows with `erased_at` set from every role but `pragmati_eraser`. Every page then treats the id as unknown (`404` "not found"), the event console shows it as `hidden` (as row 06 already does for an unreadable id), and no pool, search, shortlist, screening or dashboard count includes it. | OUT-14-01, 04 |
| FR-14-09 | **Audit:** one `candidate_erased` event per erasure, `{candidate_id, erasure_id, rows: {table: count}}`, `ui_trigger` `erase_button` / `erase_api` / `retention`; a refusal is `candidate_erase_refused {candidate_id, reason}`. Both added to the `emit()` allowlist (counts and codes only). | OUT-14-01, 03 |
| FR-14-10 | **Retention job:** `retention.sweep(now)` in the worker, once at start and every 24 h, per tenant as `system`. Due: not erased (`exec_band_L9` candidates are due like anyone), and **last activity** older than `RETENTION_DAYS_NO_CONSENT = 365` (`consent_at` null) or `RETENTION_DAYS_CONSENT = 730` (`consent_at` set). Each due candidate goes through `erase(trigger="retention")`; a refused one is skipped and counted by reason. One `retention_sweep` event `{erased, skipped_hire, skipped_bench, skipped_screening, failed, latency_ms}` (`failed`: FIX-05, an erasure that raised; tried again the next day). | OUT-14-02 |
| FR-14-11 | **Last activity** = the latest of: `candidates.created_at`, `updated_at`; `candidate_sources.seen_at`; `pod_notes.created_at`; `submittals.created_at`, `contacted_at`, `updated_at`; `shortlist_items.added_at`; `screening_results.updated_at`; `hires.updated_at`; since FIX-06 (migration 032), `offers.updated_at` and `interviews.updated_at`; since FIX-15 (migration 041), `shortlist_decisions.decided_at`, `screening_disagreements.created_at`, `screening_advances.created_at`, `submittal_acknowledgements.created_at`, `offer_decisions.decided_at`, and the interview's `interview_scorecards.submitted_at`, `interview_client_feedback.submitted_at`, `interview_slots.created_at` and `decided_at`. One SQL function, used by the sweep (and by the "due" tile: cut, see B-43's design note). | OUT-14-02 |
| FR-14-12 | **Demo and dry run:** `python -m app.retention [--now YYYY-MM-DD] [--dry-run]` runs one sweep (all tenants) and prints counts only. `--dry-run` erases nothing. `--now` only moves the comparison date; it is refused in the worker loop. | OUT-14-02 |
| FR-14-13 | **Cut Dec 9 (Hoang, D12) → row 14b, [B-43](../backlog/B-43.md).** ~~**Dashboards** on `/impact` (new section "Pipeline and pool", above the row 07 tiles). **Counts only, never a candidate row.** Tenant-wide for `hr_exec` / `delivery_lead`: pool size (not erased, readable), by availability (Silico), active submittals, open shortlists, requisitions by status, hires by status, screening runs in the last 7 days, "Erasures: N" (from `candidate_erased`, last 30 days), due for retention in the next 30 days. The tenant-wide figures from pod-scoped tables (shortlists, requisitions, hires, screening runs) come from one security-definer function `dashboard_counts()` that returns one number per tile for the session's tenant, never per pod, and returns nothing unless `app.role` is one of the tenant's erasure roles. Recruiters: the same figures for **their own pod only** (plain queries under their RLS), plus the tenant pool size. Live: computed on load and refreshed every 10 s (htmx 4). Never another pod's name; a Silico recruiter never sees another pod's counts.~~ | OUT-14-04 |
| FR-14-14 | **Cut Dec 9 (Hoang, D12) → row 14b, [B-43](../backlog/B-43.md).** ~~**Every tile matches a direct SQL count** (as `proof_07.sh`): the proof computes each figure with its own SQL as `postgres` under the same scope and compares.~~ | OUT-14-04 |
| FR-14-16 | **A persona with no pod** (`pod_id` empty: the Delivery lead). RLS already gives it every tenant-only table (the pool, sources, submittals, events) and **zero rows** of every pod-scoped one (notes, shortlists, hires, requisitions, screening, import status), because their policies compare with `nullif(app.pod_id, '')`. Pod actions are hidden on its pages and refused by the web layer with `403` "Pick a pod persona for this." before any query: log contact, record placement, add note, shortlists and guest links, requisitions, imports and fixes, screening, hires. It sees `/pool`, candidate pages (read only), `/blind`, `/impact`, the console, and the erase button. Its pool reads "active in N pods" (no "other"). It emits no `pod_id` property. | OUT-14-01, 04 |
| FR-14-17 | **Demo data for Silico erasure** (D2 leaves only board imports erasable): a new fixture `fixtures/silico_topdev_demo.csv` with 2 obviously fake rows, imported by Silico Pod A in the HOW-TO guide and in PROOF-14. The seed is unchanged, so the counts proofs 01–07 rely on don't move. | OUT-14-01 |
| FR-14-15 | **No personal data in events, for every event type:** a test runs the event-producing paths of rows 01–15 (the existing `test_zz_no_pii_in_events.py` set, extended), checks that every name in `events.ALLOWED` appeared at least once (or is listed as unreachable in the test with a reason), and scans every payload and `tenant_context` for every seeded name, email, phone (3 forms) and national ID: 0 hits. | OUT-14-03 |

## Data
- **017 (B-11):** `revoke update, delete on events from pragmati_app, pragmati_worker`.
- **018:** `candidates.erased_at timestamptz`; restrictive policy `candidates_not_erased` (`erased_at is null`, all commands) for every role except `pragmati_eraser`. `scoring_cache.candidate_id uuid not null` (existing cache rows are deleted first: it is a cache, the next run recomputes them; the stand-in costs 0) and an index on it. Role `pragmati_eraser` (LOGIN, own password from env like the masker) with: `select, update (listed columns)` on `candidates`; `select, delete` on `candidate_sources`, `pod_notes`, `shortlist_decisions`, `shortlist_items`, `screening_results`, `scoring_cache`; `select, update (raw, edited)` on `import_rows`; `select, update (candidate_ids, candidates)` on `screening_runs`; `select, update (national_id)` on `hires`; `select, update (updated_at)` on `shortlists` and `update (updated_at)` on `screening_results` (a `FOR UPDATE` lock needs an UPDATE grant on some column); `select` on `submittals`; `insert` and `select (id)` on `events` (`emit()` inserts with `RETURNING id`, as 009 gives the integration role). RLS: the same tenant policies (tenant only, every pod: erasure is tenant-wide), no `system` role.
- **019 (C-14-004):** for the eraser: `select (id, shortlist_id)`, `update (last_used_at)` on `guest_links` (to lock them; it never writes the column) with an `eraser_tenant` policy; `select (id, board)` on `import_jobs`; `update (status, discarded_at)` on `import_rows`; `select (row_id)`, `delete` on `import_row_status` with an `eraser_tenant` policy.
- **020:** `candidates_last_activity()` (security invoker, `execute` to `pragmati_eraser` only; FR-14-11) and `select (id)` on `tenants` for the eraser (C-14-007). ~~`dashboard_counts()` (security definer, fixed `search_path`, `execute` to `pragmati_app` only)~~ cut to row 14b (D12). No new pod: the Delivery lead persona lives in `app/config/tenants.py` with `pod_id` "" (FR-14-16). `hires.national_id` is already nullable.
- No new table: the erasure record is the event (D8 A). Seed counts for proofs 01–07 don't change (nothing is erased by the seed).

## Flows
**Erase (button or API)**
1. An allowed persona opens a candidate → "Erase personal data" → a confirm page: what goes, what stays (events, ids), "This can't be undone." → **Erase**.
2. The web layer checks the role (FR-14-06), then calls `erase()`. It opens a `pragmati_eraser` transaction with the tenant context, locks in the one order: shortlists holding the candidate's items (1) → their guest links (2) → its import rows (4, FR-14-04) → candidate (5) → hires (6, read) → screening results (8, `note_locks`), checks the refusals (FR-14-05), captures nothing (values are never read into Python except for the contact matching of FR-14-04, done in SQL), applies FR-14-03/04, emits `candidate_erased`, commits. A guest decision and an erasure queue up on the guest link row. If the import rows or shortlists found before the candidate lock changed while waiting for it, the transaction reruns (3 tries), then gives up: `409 busy`, nothing changed.
3. The page shows "Personal data erased." with the erasure id; the candidate's URL now answers `404`.
**Refused:** step 2 finds a refusal → rollback, `candidate_erase_refused`, `409` with the reason; the page shows it in place.
**Retention:** the worker's sweep lists due ids per tenant (FR-14-10/11) and erases each in its own transaction; one failure doesn't stop the batch (counted, retried next day).

## API contract
`DELETE /v1/candidates/{id}` (persona cookie; no body)
- `200` `{"erased": true, "erasure_id": "<uuid>", "rows": {"candidate_sources": 2, …}}`
- `401` signed out · `403` `{"error": "not_allowed"}` (a role that may not erase, on a candidate it can see) · `404` `{"error": "not_found"}` (unknown, another tenant, hidden, already erased) · `409` `{"error": "hire_exists" | "bench_managed" | "screening_in_progress" | "import_in_progress" | "busy", "message": "…"}` (`busy`: the candidate kept changing while erasing; nothing changed, no event)
- No name, contact or text in any response, log line or event. The id is in the path (a UUID, as everywhere).
The page route is `POST /candidates/{id}/erase` (form, htmx) calling the same core function.

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input (not a UUID) | now | `404` |
| Erased twice / double click | now | the second finds no row (RLS): `404`; one `candidate_erased` |
| Two people at once (erase + import merge, hire confirm, note, shortlist add) | now | candidate row lock (rank 5): the other waits; after erasure it finds no candidate (`404` / a new candidate for an import) |
| Erase while a guest decides on their item | now | shortlist lock (rank 1) first; the guest's insert then fails its FK → the guest sees the item gone ("not found") |
| Erase during a screening run | now | `409 screening_in_progress` (pending or running result) |
| Erase while an import of the tenant is queued or running (running: started in the last 15 minutes, FIX-08) | now (FIX-06) | `409 import_in_progress`: the worker would create the person again from the file |
| Failure mid-erasure | now | one transaction: rollback, nothing changed, `500` with no detail; retention retries next day |
| Permissions | now | FR-14-06; the core never trusts a role from the request body |
| A pod-less persona on a pod action | now | `403` "Pick a pod persona for this.", nothing queried (FR-14-16) |
| Retention vs a hire / Bench ERP candidate | now | skipped and counted, never erased |
| Time zone of "12 months" | now | days, computed in UTC on `timestamptz` |
| Re-import of an erased person | now | KL-14-01: a new candidate |
| An unlinked review row with only the name (no contact) | later | KL-14-02: not found by erasure (never match on names); listed in the PROOF |
| Erasure in PeopleCore / Bench ERP / the model provider | n/a | out (INTENT) |
| Money | n/a | the stand-in costs 0; deleting cache rows only means a re-run may cost again |

## Security
- Isolation in the database: `pragmati_eraser` is tenant-bound by RLS; the app and worker roles never delete personal rows; an erased row is invisible to every role but the eraser (FR-14-08).
- **What stays after erasure, and why it is not personal data we can link:** `events` (ids, codes, counts), `outbox` (ids; a Bench ERP `external_ref` only for Bench ERP candidates, who are refused), `submittals` (ids, status, times), `shortlists` / `guest_links` (no candidate data), the tombstone (id, tenant, consent fields, times, `confidentiality_tier`). PII scan of the AC covers every table we own (`sim_*` excluded: outside systems).
- No personal value is logged or returned; the refusal reasons are fixed codes.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-14-01 | As `pragmati_app` and `pragmati_worker`: `update events` and `delete from events` → permission denied; the grants on `events` per role match a fixed list | FR-14-01 |
| AC-14-02 | Planted candidates, one per data path (board import + merge, review row with contacts, pod notes in 2 pods, guest decision with a comment, screening result + cache, cancelled hire): values captured before; `DELETE` → `200`; the PII scan of every table we own finds 0 hits for them; their `events` rows are byte-identical before and after | FR-14-02, 03, 04 |
| AC-14-03 | After erasure: the candidate URL, `/blind` and the API → `404`; the pool, search, shortlists and screening selection don't list them; console shows `hidden`; past import job counts unchanged | FR-14-03, 08 |
| AC-14-04 | Refusals: a hire in each non-cancelled status, a Bench ERP candidate, a running screening → `409` with the reason; nothing changed (row-by-row compare); `candidate_erase_refused` written | FR-14-05 |
| AC-14-05 | Permissions: recruiter and Silico Pod A → `403` (seen) / `404` (L9, other tenant); signed out → `401`; `delivery_lead` can erase a Silico board-imported candidate; `hr_exec` can erase L9 | FR-14-06 |
| AC-14-06 | `pragmati_eraser` grants are exactly the listed set; the app and worker roles have no delete on candidates, sources, notes, import rows | FR-14-07 |
| AC-14-07 | Concurrency: erase vs import merge of the same person, and erase vs a guest decision: the second waits (`pg_blocking_pids`), end state consistent, one `candidate_erased` | FR-14-02, FR-14-08 |
| AC-14-08 | Retention with `now` fixed: due by each rule erased; inside the window kept; hire / Bench / screening skipped and counted; one `retention_sweep` event with counts only; `--dry-run` changes nothing | FR-14-10, 11, 12 |
| AC-14-09 | **Cut Dec 9 (Hoang, D12) → row 14b, [B-43](../backlog/B-43.md).** ~~Every dashboard tile equals its own SQL count, for `hr_exec`, `delivery_lead` and one recruiter per tenant, after imports, a hire and an erasure; no other pod's name or count on a recruiter page~~ | FR-14-13, 14 |
| AC-14-10 | Every event name in `ALLOWED` is produced (or listed unreachable with a reason) and every payload has 0 PII hits | FR-14-15 |
| AC-14-11 | The full suite and every proof script pass; `MIGRATIONS_MAX` line deleted at PROOF | all |
| AC-14-12 | As `pragmati_app` and as `pragmati_worker`: `set role pragmati_eraser` → permission denied; `pg_has_role(r, 'pragmati_eraser', 'MEMBER')` is false for every role; the eraser has `rolsuper`, `rolcreaterole`, `rolbypassrls` false; only `app/core/erasure.py` imports `eraser_tx`; in `docker-compose.yml` only `app`, `worker` and `init` have `ERASER_DB_PASSWORD` (not in the shared env) | FR-14-07 |
| AC-14-13 | As the Delivery lead: `/pool` lists the Silico pool; `pod_notes`, `shortlists`, `hires`, `requisitions` and screening return 0 rows through its connection; every pod action route → `403` with nothing written; no page or event shows a pod name; ~~`dashboard_counts()` returns tenant totals for it and nothing for a recruiter~~ (cut: B-43) | FR-14-13, 16 |
| AC-14-14 | Erasure as the Delivery lead of a candidate imported from `silico_topdev_demo.csv` → `200`; of a Bench ERP engineer → `409 bench_managed` | FR-14-05, 17 |

## Known limits
- KL-14-01: re-import after erasure recreates the person (D11). This includes a file whose import an erasure cancelled
  (FIX-09): its stored copy is dropped with the cancel, but the recruiter still has the file, and uploading it again by hand
  (a human choice) creates everyone in it again, the erased person included. The job page says so. Planned fix: B-60 (a
  salted hash of the erased contacts in the tombstone; import skips matching rows).
- KL-14-02: an unlinked import review row holding the person's name but no contact is not found by erasure.
- KL-14-03: erasure doesn't reach outside systems (PeopleCore, Bench ERP, the model provider).
- KL-14-04: the eraser login is in the app and worker environments; separation from normal requests is by code path
  (only `erasure.erase()` uses `eraser_tx`, checked by a static test), not by a separate process.

## Assumptions (ASSUMPTION; for the client's decision-makers)
- **A-14-01 (D2):** Bench ERP engineers are Silico staff whose master record is in the ERP; erasure there is Silico's process.
  Today every seeded Silico candidate comes from Bench ERP, so **in the demo Silico can only erase board-imported candidates**.
- A-14-02 (D9): "Silico · Delivery lead" (`delivery_lead`, no pod) stands for SH-8's delivery review and SH-7's audits; a
  new persona in the header picker. Chosen over a pod `silico-hq` because with no pod the database already gives it zero
  pod-private rows, and nothing that counts or routes by pod (active-in-N, pool coverage, seat routing, the withdrawn
  banner, `events.POD_IDS`, the proofs) has a new pod to leave out.
- A-14-03 (D10): 12 / 24 months; Decree 13 sets no fixed period.

## Assumptions the tests add beyond this
- T-1: the PII scan for AC-14-02 searches every `text`, `text[]` and `jsonb` column of every non-`sim_` table in `public`
  for each captured value (name, email, phone in 3 forms, national ID, CV text lines over 20 characters), case-insensitively.
- T-2: "byte-identical events" = the same `(id, event_name, ui_trigger, tenant_context, properties, ts)` rows before and after.
- T-3: the import allowlist keys are fixed per fixture board shape (ITviec JSON, TopDev CSV, LinkedIn CSV, `cv_pii_board.py`);
  a test fails if a fixture has a key in neither the allowlist nor the personal list, so a new board field must be classified.
- T-4: the retention tests fix `now` and backdate timestamps as the owner in the test DB; no clock is mocked in the app.
- T-5: the race tests use two connections and `pg_blocking_pids`, like `tests/test_placement_lock.py`.
- T-7: the pod-action routes for FR-14-16 are listed in the test from the app's route table (every route that writes a
  pod-scoped table), so a new pod action without the guard fails the test.
- T-6: "unreachable" event names in AC-14-10 are listed in the test with a one-line reason each, and the list is shown at PROOF.
