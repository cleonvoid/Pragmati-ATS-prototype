# SPEC-01: Shared pool (import, dedupe, cross-pod search, pod-private notes)

**Status:** Approved  <!-- Draft → Approved → Building (C-01-00X) → Proof → Done -->
**Intent:** INTENT-01 · **Mode:** fast lane (INTENT + SPEC in one STOP)

Decided Dec 3: python-multipart allowed; needs-review rows are show-only plus Discard; contacts are logged from the profile.
At approval (Dec 3): the worker runs as role `system`, scoped to one tenant and settable only by the worker process; rows
matching a candidate the uploader can't see → `restricted_match`, HR exec only;
consent is never invented (`consent_at` NULL, `consent_source = 'board_export_unverified'`).

**Change (Dec 3, before PLAN):** dedupe matches against **every email and phone ever seen** for a candidate, kept per
board row in `candidate_sources` (no new table). `candidates` keeps one display copy of each contact (the newest *new* one, see FR-01-04). Adds the
"email changer" fixture and AC-01-19; expected numbers updated (42 / 21 / 2; recruiter 57, HR exec 58).

**Change (Dec 3, before PLAN):** the worker runs as `system` (DB role `pragmati_worker`, one tenant), not as the
uploader. The accepted limit on old hidden contacts is removed and is now AC-01-21; AC-01-22 covers the role.
Expected numbers rechecked by simulation: unchanged (42 / 21 / 2, 0 restricted; recruiter 57, HR exec 58).

**Change (Dec 4, during C-01-001 and C-01-002):** the UI never shows another pod's name. A pod name is a client
account, and naming the pod that is working an engineer leaks that pod's demand (the SI-F3 problem). The contacted flag
reads **"contacted this week by a recruiter in your pod"** and/or **"contacted this week by a recruiter in another pod"** (one "another pod" flag
however many other pods). Results and the profile show **"in process with your pod"** and/or **"in process with N other pods"**
("1 other pod" for one). FR-01-07, FR-01-08, AC-01-13, new AC-01-23, Security, the edge cases and INTENT-01 OUT-01-02
changed. Row 03 follows the same rule: a withdrawn submittal reads "withdrawn: placed by another pod". Pod ids stored in
`events` are unchanged; the event console redacts them when it reads them (FR-01-11).

**Change (Dec 4, during C-01-006 and C-01-007a):** (1) a ZIP with two or more real `.json` files fails with
`multiple_files`; macOS Finder metadata (`__MACOSX/`, `._` files) is not counted. (2) FR-01-04 merge rule: a contact
replaces the displayed one only if it is new to that candidate (AC-01-19 needs it: LinkedIn's later row carries the old
email A and must not undo TopDev's new email B); name, skills and CV text overwrite whenever the row has them. CLAUDE.md
Rules updated to match. New "Known limits" section.

**Change (Dec 4, during C-01-014):** AC-01-11 now covers the app's access log as well as worker stdout. "Name contains" is a GET, so a name typed in the search would reach `docker compose logs` through uvicorn's access log. The search stays a GET (route and tests unchanged); the uvicorn access log is off and a middleware logs route templates only. Evidence: `tests/test_access_log.py` (real requests with seeded personal data in the query string and path; the captured log must hold none of it) and `tests/scan_logs.py` (PROOF scan of the container logs). CLAUDE.md Rules has the matching line.

CLAUDE.md Rules win over anything here.

**Change note (Dec 5, 2026): FR-01-06 and AC-01-10 tightened by SPEC-05 (FR-05-13, FR-05-14).**
- Discard (and every other change to an `import_rows` row by the app) is limited to the pod that uploaded the job, by a
  restrictive RLS update policy (migration 011). Another pod's Discard gets `404`, the same as an unknown row.
- A job's review rows (raw fields and reason) are shown only to the pod that uploaded it; other pods see the job's
  counts only. Carbon Bank has one pod (`cb-ta`), so nothing changes for it. Row 01's tests are rerun after the change.

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-01-01 | `POST /v1/candidates/import` (multipart: `board` + `file`, header `Idempotency-Key`) stores the file and one outbox row in **one transaction**, emits `import_started`, and returns `202` with `job_id` at once. It never parses inline. A repeated key with the same file returns the same `job_id`. | OUT-01-01 |
| FR-01-02 | Outbox + worker loop (`app/core/outbox.py`, `app/worker.py`). For each tenant in `tenants.py`: connect as the worker's own DB role **`pragmati_worker`** and open a transaction with `app.tenant_id` = that tenant and `app.role = 'system'`, claim one due row with `FOR UPDATE SKIP LOCKED`, run its handler, and mark it `done`. Unexpected errors retry with 1 s / 2 s / 4 s backoff; after 3 failed attempts the row is `dead`. Safe to run two workers. Rows 02 and 03 add handlers. | OUT-01-01 |
| FR-01-03 | Board parsers in the unified import adapter (`app/adapters/inbound/boards.py`): ITviec JSON **or a ZIP holding it** (stdlib `zipfile`; Finder's `__MACOSX/` and `._` files are ignored), TopDev CSV, LinkedIn CSV → a list of rows `{row_no, raw, name, email, phone, skills, years, cv_text, external_ref}`. A file that can't be read, or doesn't match the board's shape, fails the job with a code; nothing is imported. | OUT-01-01 |
| FR-01-04 | `app/core/pool.py` imports each row in order, inside the job's transaction, as **`system`** (it sees every candidate and source in this tenant, including `exec_band_L9`; never another tenant). Normalize the contacts. A row with no name and no email or phone → `needs_review` (`missing_name_and_contact`). Find candidates in the tenant whose `email_norm` **or** `phone_norm` matches **any email or phone ever seen for them**: the current ones on `candidates` and every one kept on `candidate_sources`. 0 matches → create (a row with no name → `needs_review` `missing_name`). 1 match → merge. A contact (email or phone) replaces the displayed one only if it's new to that candidate. Name, skills and CV text overwrite whenever the row has them. The old contacts stay matchable through `candidate_sources`. Contacts pointing to 2 different candidates (through either table) → `needs_review` (`matches_two_candidates`). **Restricted match first:** if any matched candidate is one the uploader couldn't see (the job stores `uploaded_by_role`; the check mirrors the candidates policy: tier `standard`, or role `hr_exec`), the row is filed as `needs_review` `restricted_match`, visible only to `hr_exec`, and nothing is created or changed. This catches a match on the hidden record's current **or old** contacts. Every imported row adds a `candidate_sources` row with the email and phone **exactly as that board gave them**, plus `email_norm` / `phone_norm`. Every row is kept in `import_rows` with its raw fields, status, reason and `candidate_id`. | OUT-01-01 |
| FR-01-05 | The job ends `done` with counts `rows`, `created`, `merged`, `needs_review`, `held_for_hr`, clears its stored file bytes (the raw rows stay in `import_rows`), and emits `import_completed`. An unreadable file → `failed` with `error_code`, and emits `import_failed`. | OUT-01-01 |
| FR-01-06 | *(Tightened Dec 5: see the change note above.)* Import pages: `/imports` (upload form + recent jobs; a queued or running job polls its status every 1 s) and `/imports/{job_id}` (counts; needs-review rows with raw fields and reason; **Discard** → status `discarded`, kept for audit, emits `import_row_discarded`). `GET /v1/imports/{job_id}` returns the status as JSON for curl. | OUT-01-01 |
| FR-01-07 | Pool search: `/pool` (form: skill, seniority, availability, name contains) → results fragment. The query runs across the whole tenant (all pods) under RLS. Each result shows skills, seniority, availability (+ from date), **"in process with your pod"** and/or **"in process with N other pods"** (an active submittal; "1 other pod" for one), and the contacted flag (any pod's `submittals.contacted_at` in the last 7 days): **"contacted this week by a recruiter in your pod"** and/or **"contacted this week by a recruiter in another pod"**, never a pod name. Emits `pool_search` (`latency_ms`, `pods_covered`, `results`). | OUT-01-02 |
| FR-01-08 | Profile `/candidates/{id}`: shared fields including email and phone (tenant-scoped by RLS), consent (**"Consent not verified"** when `consent_at` is NULL, with its `consent_source`), sources (boards and when seen), the same "in process with your pod" / "in process with N other pods" line, the contacted flag, **this pod's notes only** (RLS), an add-note form (emits `pod_note_added`), and **Log contact**, which sets `contacted_at = now()` on this pod's submittal, creating an `active` one if there isn't one (emits `contact_logged`). A candidate the persona can't see (other tenant, or `exec_band_L9` for a recruiter) → `404`, the same as a missing one. | OUT-01-02, OUT-01-03 |
| FR-01-09 | `emit()` allowlist (row 00) is extended: `import_completed` gains `created` and `held_for_hr`; new `import_failed` {job_id, reason}, `import_row_discarded` {job_id, row_id}, `pod_note_added` {candidate_id}, `contact_logged` {candidate_id, pod_id}; new reason codes `file_unreadable`, `wrong_board_format`, `multiple_files`. Events, outbox payloads and worker logs carry IDs and counts only. | OUT-01-01, OUT-01-02 |
| FR-01-11 | The event console (`GET /events/recent`, row 04) redacts at read time; stored events are never changed. In `tenant_context` and `properties`: a `pod_id` that is not the viewer's pod shows as **`another-pod`**; a `candidate_id` the viewer can't read under their own RLS (`exec_band_L9` for a recruiter, an unknown id) shows as **`hidden`**, so the console can't confirm that a hidden candidate exists. (Added Dec 4; Hoang's decision.) | OUT-01-02, OUT-01-03 |
| FR-01-10 | `scripts/make_fixtures.py` also writes `fixtures/itviec_export.zip` (deterministic) and the "email changer" person (row 01 fixture change; 65 rows) so the clinic uploads "the whole ZIP, as it comes". Header nav: Home · Import · Pool. | OUT-01-01 |

## Data (migration `db/migrations/003_shared_pool.sql`)
| Table / change | Columns | RLS |
| --- | --- | --- |
| `import_jobs` (new) | `id` uuid, `tenant_id`, `uploaded_by_pod`, `uploaded_by_role` (decides what counts as a restricted match), `idempotency_key`, `board`, `file_name`, `file_sha256`, `file_bytes` bytea (nulled when done), `status` (`queued` / `running` / `done` / `failed` / `cancelled`: FIX-09, a stale import an erasure went past), `rows`, `created`, `merged`, `needs_review`, `held_for_hr`, `error_code`, `created_at`, `started_at`, `finished_at`; unique (`tenant_id`, `idempotency_key`) | tenant |
| `import_rows` (new) | `id` uuid, `tenant_id`, `job_id`, `row_no`, `raw` jsonb (the source row, PII), `status` (`imported` / `merged` / `needs_review` / `discarded`), `reason`, `candidate_id`, `created_at`, `discarded_at` | tenant AND (reason ≠ `restricted_match` OR role = `hr_exec` OR worker-system) |
| `outbox` (new) | `id` uuid, `tenant_id`, `kind` (`import.parse`; rows 02–03 add theirs), `idempotency_key` (unique; `import:<job_id>` for imports), `payload` jsonb (**IDs only**, e.g. `{"job_id": …}`), `status` (`pending` / `done` / `held` / `dead`), `attempts`, `next_try_at`, `last_error` (a code), `created_at`, `updated_at`; index on (`status`, `next_try_at`) | tenant |
| `candidates` | policy `tenant_and_tier` gains **worker-system**: tenant AND (tier = `standard` OR role = `hr_exec` OR (role = `system` AND `current_user = 'pragmati_worker'`)). New column `consent_source` text (`board_export_unverified` for imports). Keeps one display copy of the email / phone (replaced only by a contact new to the candidate); unique indexes stay. | tenant + tier + worker-system |
| `candidate_sources` | new columns `email`, `phone` (as the board gave them), `email_norm`, `phone_norm`; non-unique indexes on (`tenant_id`, `email_norm`) and (`tenant_id`, `phone_norm`). Migration backfills seeded rows from `candidates`; the seed fills them from now on. **Policy tightened:** tenant AND the candidate is visible (`exists (select 1 from candidates c where c.id = candidate_id)`, which applies the candidates tier rule), so a recruiter can't read an `exec_band_L9` candidate's contacts through their sources. | tenant + candidate visible |
| role `pragmati_worker` (new) | LOGIN, NOSUPERUSER, NOBYPASSRLS, owns nothing; password from `WORKER_DB_PASSWORD`, in the shared Compose env (changed at PLAN, Dec 3: the `app` container runs pytest and `seed --reset` and already holds the superuser password); only `app/worker.py` connects with it. Same grants as `pragmati_app` on ATS tables; none on `sim_*`. **"worker-system"** in a policy means `current_setting('app.role', true) = 'system' AND current_user = 'pragmati_worker'`: the web app (`pragmati_app`) setting `system` gains nothing, and the tenant clause still applies, so it is never cross-tenant. | |
| grants | `pragmati_app` and `pragmati_worker`: S/I/U/D on the three new tables. `sim_role`: none. | |

Consent: the mock exports carry no consent field, so an imported candidate gets `consent_at` NULL and
`consent_source = 'board_export_unverified'`; a merge never overwrites an existing consent. `candidate_sources.seen_at`
records each board's upload time.

## Flows
1. **Upload (clinic task 1):** `/imports` → pick a board and a file → htmx posts it (`hx-encoding="multipart/form-data"`,
   `hx-headers` carrying a per-page-load UUID as `Idempotency-Key`) → `202` + a job row fragment that polls every 1 s.
2. **Worker:** claim `import.parse` → job `running` → parse → import the rows one by one (dedupe in the same transaction,
   so duplicates *within* a file merge too) → counts → job `done` → `import_completed` → outbox `done` → commit.
3. **Review:** `/imports/{job_id}` lists the needs-review rows (raw fields + reason) → **Discard** → `discarded`.
   A recruiter's job summary says only "N rows held for HR review": no name, no tier, no hint of which candidate. The HR
   exec sees those rows in full.
4. **Search (clinic task 3, half):** `/pool` → skill "Go", seniority "senior", availability "available" → results across
   every pod, with the contacted-this-week flag → open the profile.
5. **Profile:** read the shared fields and contacts → add a pod note (visible only to this pod) → **Log contact**.
6. **Failure path (build-plan):** a malformed row lands in needs review, and the batch continues. A broken file →
   job `failed` (`file_unreadable` / `wrong_board_format` / `multiple_files`), and nothing is imported.

## API contract
| Method + path | Auth | Request | Responses |
| --- | --- | --- | --- |
| `POST /v1/candidates/import` | JWT cookie | multipart `board` ∈ {itviec, topdev, linkedin}, `file`; header `Idempotency-Key` (1–100 chars) | `202 {"job_id", "status": "queued", "status_url"}` (or an HTML job fragment when `HX-Request`); repeat key + same file → `202` same `job_id`; repeat key + different file → `409`; no key → `400`; bad board / empty file → `422`; file > 10 MB → `413`; no persona → `401` |
| `GET /v1/imports/{job_id}` | JWT | – | `200 {"job_id", "board", "status", "rows", "created", "merged", "needs_review", "error_code"}`; another tenant's or unknown → `404` |
| `GET /imports` · `GET /imports/{job_id}` · `GET /imports/{job_id}/status` | JWT | – | `200` page / page / job-row fragment |
| `POST /imports/{job_id}/rows/{row_id}/discard` | JWT | – | `200` row fragment (`discarded`); not `needs_review` → `409`; unknown → `404` |
| `GET /pool` · `GET /pool/results` | JWT | query `skill`, `seniority`, `availability`, `q` | `200` page / results fragment |
| `GET /candidates/{id}` | JWT | – | `200` profile; invisible or unknown → `404` |
| `POST /candidates/{id}/notes` | JWT | form `body` (1–2000 chars) | `303 → profile`; empty → `422` |
| `POST /candidates/{id}/contact` | JWT | – | `303 → profile` |

Every HTML error fragment is returned deliberately (htmx 4 swaps 4xx/5xx by default).

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Row with no name and no email or phone | now (Rules) | `needs_review` `missing_name_and_contact`; the batch continues |
| Row with contact but no name, and no match | now | `needs_review` `missing_name` (`full_name` is required); with a match it merges, keeping the existing name |
| Row whose email matches A and phone matches B | now | `needs_review` `matches_two_candidates`; never auto-merged |
| Same person twice in one file / across boards | now (Rules) | merged into one record; one `candidate_sources` row per board row |
| A newer export changes the email (matched by phone); a later export has only the old email | now | matched through `candidate_sources` → one candidate (AC-01-19) |
| Same file uploaded again (new key) | now | all rows merge; `created = 0` |
| Same `Idempotency-Key` twice (double-click, retry) | now | same `job_id`; one job, one outbox row (unique constraints) |
| Same key, different file | now | `409`, nothing stored |
| Two workers running | now (Rules) | `SKIP LOCKED`; each job processed once |
| Worker crashes mid-job | now | the transaction rolls back; the row is retried (1/2/4 s), `dead` after 3 |
| 60-row and 150-row files | now (Rules, CB-F3) | `202` in < 1.2 s; the job finishes without errors |
| Unreadable file or wrong board shape | now | job `failed`, code shown, nothing imported |
| Import row matches a record the uploader can't see (`exec_band_L9`) | now | the worker (system) sees the match on the current or an old contact; `needs_review` `restricted_match`, visible to `hr_exec` only; the uploader sees "1 row held for HR review" and nothing else; nothing created or changed. An HR exec's own upload merges normally |
| Profile URL for another tenant / L9 as recruiter | now | `404` |
| Discard a row twice / discard a non-review row | now | `409` |
| Edit a needs-review row | later (parked) | – |
| ITviec 48 h link expiry | n/a | that's the board's download link, not our file |
| Pod notes visible to another pod | now (Rules) | RLS: never |
| Another pod's name on any page (results, profile, import pages) | now | never: "your pod", "another pod", "N other pods" |

## Known limits
- **Import order isn't data age.** The exports carry no last-updated date, so an older profile imported later can overwrite name, skills or CV text.

## Security
- Role `system` exists only for the worker: it needs the DB role `pragmati_worker` (only `app/worker.py` connects as it;
  web requests always run as `pragmati_app`, which a test checks), a persona JWT can't carry it (personas are
  whitelisted), and every policy still requires the tenant match.
- Every page and API runs in `tenant_tx` (RLS). Ids in URLs are checked by RLS, not by code: an id from another tenant
  simply isn't found (`404`).
- Uploads: max 10 MB; parsed only by the worker; never executed. ZIP: exactly one `.json` member (two or more → `multiple_files`, never a guess; macOS Finder metadata, `__MACOSX/` and `._` files, is ignored), and
  total uncompressed size is capped at 20 MB (zip-bomb guard).
- PII stays in the DB: `raw` rows and contacts live in tenant-RLS tables. Events, `outbox.payload` and worker log lines
  carry IDs and counts only. Row-00 AC-00-18 scans events and `outbox.payload` after this row's tests.
- Notes are pod-private by RLS (row 00). Note bodies never go into events.
- The UI never shows another pod's name: it says "your pod", "another pod" or "N other pods" (pod names are client accounts).
  Pod ids stay in the stored `events`, but the event console redacts them when it reads them (FR-01-11).

## Acceptance checks
| AC | Check | ← FR |
| --- | --- | --- |
| AC-01-01 | `POST /v1/candidates/import` with the 60-row and a generated 150-row file → `202` + `job_id` in < 1.2 s each; nothing parsed at reply time (job `queued`, 0 `import_rows`) | FR-01-01 |
| AC-01-02 | Same key + same file → same `job_id`, still 1 job and 1 outbox row. Same key + different file → `409`. No key → `400`. Bad board → `422`. > 10 MB → `413`. No cookie → `401` | FR-01-01 |
| AC-01-03 | Worker processes the three fixture exports (65 rows, uploaded by the CB recruiter) into seeded Carbon Bank, in order: ITviec 20/3/0, TopDev 12/8/1, LinkedIn 10/10/1 (created/merged/needs_review); totals **42 / 21 / 2**, `held_for_hr` 0. Afterwards **the CB recruiter sees 57 candidates and the HR exec sees 58** (the extra one is `exec_band_L9`). No two candidates share an `email_norm` or `phone_norm`. Every imported new candidate has `consent_at` NULL and `consent_source = 'board_export_unverified'` | FR-01-02–05 |
| AC-01-04 | The ITviec ZIP gives the same result as the ITviec JSON | FR-01-03, FR-01-10 |
| AC-01-05 | Re-importing all three files → `created = 0` | FR-01-04 |
| AC-01-06 | A planted row matching two candidates → `needs_review` `matches_two_candidates`; a nameless new row → `missing_name` | FR-01-04 |
| AC-01-07 | Unreadable file / TopDev file uploaded as LinkedIn / a ZIP with two `.json` files → job `failed` with `file_unreadable` / `wrong_board_format` / `multiple_files`; 0 candidates changed; `import_failed` emitted | FR-01-03, FR-01-05 |
| AC-01-08 | Two worker loops over 5 queued jobs → each job `done` once, counts correct, no duplicates | FR-01-02 |
| AC-01-09 | Handler raising once → retried after backoff and then `done`; raising 3 times → `dead` with `last_error` | FR-01-02 |
| AC-01-10 | *(Tightened Dec 5: see the change note above.)* Job page lists the 2 needs-review rows with raw fields and reason; Discard → `discarded`, still in `import_rows`, `import_row_discarded` emitted; second Discard → `409` | FR-01-06 |
| AC-01-11 | `import_started`, `import_completed` (rows, created, merged, needs_review, duration_sec), `pool_search`, `pod_note_added`, `contact_logged`, `import_row_discarded` emitted with allowlisted properties; outbox payloads hold only `job_id`; worker stdout for a job contains no imported name, email or phone; **the app's access log holds one line per request (method, route template, status, `latency_ms`) and never a query string, a raw path or any name, email, phone or national ID** (evidence: `tests/test_access_log.py`; PROOF: `docker compose logs app worker` piped through `tests/scan_logs.py` exits 0) | FR-01-09 |
| AC-01-12 | As Pod B, search `skill=Go&seniority=senior&availability=available` → 0 results (before row 03); `skill=Go` → every Go engineer in Silico, whichever pod (if any) has them; `pool_search` has `pods_covered = 3` | FR-01-07 |
| AC-01-13 | The collision engineer (active in Pod A, contacted 2 days ago, and Pod B, 9 days ago) shows "in process with your pod" and "in process with 1 other pod" in Pod B's search (Pod C sees "in process with 2 other pods"), and shows "contacted this week by a recruiter in another pod" and not "by your pod" in Pod B's search; Log contact as Pod C → Pod C sees "by your pod" and "by another pod"; Pod A sees "by your pod" and "by another pod" (one "another pod" flag, not one per pod); the flag text never contains a pod name | FR-01-07, FR-01-08 |
| AC-01-14 | Profile as Pod A shows Pod A's note on it, not Pod B's; a note added by Pod A is invisible to Pod B | FR-01-08 |
| AC-01-15 | `/candidates/<L9 id>` as CB recruiter → 404, as HR exec → 200; `/candidates/<silico id>` as CB → 404; `/v1/imports/<CB job>` as Silico → 404 | FR-01-08, FR-01-06 |
| AC-01-17 | CB recruiter uploads a file with a row carrying the `exec_band_L9` candidate's email → that row is `needs_review` `restricted_match`; job `held_for_hr = 1`; the recruiter's job page says exactly "1 row held for HR review" and shows no name, no field, no tier and no candidate link; the HR exec's job page shows the row and reason; the L9 record is unchanged; no candidate created. The same file uploaded by the HR exec merges into the L9 record | FR-01-04, FR-01-05 |
| AC-01-18 | An imported candidate's profile shows "Consent not verified"; a seeded one shows its consent date | FR-01-08 |
| AC-01-19 | The email changer (ITviec: email A + phone; TopDev: new email B + same phone; LinkedIn: only email A) ends as **one** candidate showing email B, with 3 `candidate_sources` rows keeping A, B and A as given. Its profile lists both emails under sources. A planted row whose old email points to one candidate and phone to another → `matches_two_candidates` | FR-01-04 |
| AC-01-20 | CB recruiter can't read the `exec_band_L9` candidate's `candidate_sources` rows (0 rows); HR exec can | FR-01-04 |
| AC-01-21 | An import row carrying **only an old contact** of the `exec_band_L9` candidate (one kept on its `candidate_sources`, no longer on `candidates`), uploaded by the CB recruiter → `restricted_match`; **no new candidate is created**; the L9 record and its sources are unchanged | FR-01-04 |
| AC-01-22 | `pragmati_worker` is not superuser, has no BYPASSRLS, owns nothing. As `pragmati_app` with `app.role = 'system'`: the L9 candidate is invisible. As `pragmati_worker` with tenant `carbon_bank` + `system`: L9 visible, 0 Silico rows in any table. A JWT whose role is `system` → `401` | FR-01-02 |
| AC-01-23 | As Pod B, no page's main content (home, import pages, pool search and results, profile) contains another pod's name or id (`Pod A`, `pod-a`, `Pod C`, `pod-c`), even for jobs, submittals and contacts that belong to those pods | FR-01-06, FR-01-07, FR-01-08 |
| AC-01-24 | As Pod B, the console shows Pod A's and Pod C's events with `pod_id` = `another-pod` and Pod B's own unchanged; no other pod's id appears anywhere in the console; as the CB recruiter an event about the L9 candidate and an event about an unknown id both show `candidate_id` = `hidden` and the L9 id appears nowhere; the HR exec sees the L9 id; the stored events keep the original values | FR-01-11 |
| AC-01-16 | `tests/test_no_core_branching.py` still passes (`app/core/pool.py`, `outbox.py` have no tenant names) | FR-01-02, FR-01-04 |

## Research (2026-12-03)
- htmx 4: file uploads need `hx-encoding="multipart/form-data"` (sent as `FormData`); `hx-headers='{"Idempotency-Key": "…"}'`
  adds the header; polling uses `hx-trigger="every 1s"`; 4xx/5xx are swapped by default. Source:
  [four.htmx.org docs](https://four.htmx.org/docs) (llms-full.txt, read Dec 3).
- FastAPI `UploadFile`/`Form` require `python-multipart` (0.0.34, pure-Python wheel, `py3-none-any`).
