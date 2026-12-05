# SPEC-05: Edit and import a needs-review row

**Status:** Approved  <!-- Draft → Approved → Building (C-05-00X) → Proof → Done -->
**Intent:** INTENT-05 · **Mode:** fast lane

Decided by Hoang on Dec 5 (the request, plus the Heads-up after the side-agent review): the fix runs **through the
worker**, never inside the request. The recruiter's poll reads a pod-private status table, never the review row. The
items once marked PROPOSED (FR-05-13, 14, 15) were approved at the same STOP (Dec 5), on three conditions:
dated change notes in SPEC-01, and row 01's tests rerun; the import-row lock goes through `lock_for_update`; and the
`boards.row_from_raw` refactor gets its own card (see Lock order and Data).

**Change note (Dec 5, FIX-03, Hoang, found in Human check H-05-006-1):** the fix form accepted a phone the app can't read
(`09012333210`) and stored it unread. FR-05-11 now also refuses an unreadable phone (`422` "Phone not recognised: check the
number"), and phone reading accepts Vietnamese landlines and `+` country-code numbers (CLAUDE.md Dedupe rule). Imports and
core-level validation are unchanged (backlog B-07).

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-05-01 | On the import job page, the **uploading pod** sees **Edit and import** on a row that is `needs_review` with reason `missing_name`, `missing_name_and_contact` or `matches_two_candidates`. The form is prefilled from the row's raw fields (from its last edit, if it has one). Editable: the board's name, email, phone and skills fields. Every other raw field (board id, years, CV text) is shown read-only and carried over unchanged. | OUT-05-01 |
| FR-05-02 | Never editable: `restricted_match` rows (still HR-only; the recruiter still sees only "N rows held for HR review"), `discarded` rows, rows already imported (`imported`, `merged`, `imported_after_edit`) and rows in `fix_queued`. | OUT-05-02 |
| FR-05-03 | Only the uploading pod, in its own tenant, can fix a row, and RLS enforces it (see Data). Another pod, another tenant, an unknown id and a row RLS hides from the viewer all get the same `404`. | OUT-05-02 |
| FR-05-04 | Submit **does not import**. In one transaction it: saves the edited values on the row (`import_rows.edited`, status `fix_queued`); writes `import_row_status` = `fix_queued`; and enqueues `import.fix_row` with the payload `{job_id, row_id}` (ids only). It answers with the row fragment, which polls every 1 s like an upload. | OUT-05-01 |
| FR-05-05 | The worker runs **`core/pool.import_row` with role `system`, exactly as an import does** (same matching, same order of rules, same merge rules). It is one code path: `import_row` gains a `fix_of=row_id` argument that changes only where the result is recorded (it updates the existing row instead of inserting one). The restricted check uses the role of the person who fixed the row (`fixed_by_role`), as an import uses the uploader's. | OUT-05-01, OUT-05-02 |
| FR-05-06 | Outcomes: **created** or **merged** (row → `imported_after_edit`, `candidate_id` set, `fix_outcome` = created/merged); **still needs review** (row → `needs_review` with the new reason, re-shown in place with the reason and the edited values); **`matches_two_candidates`** (stays in review, never auto-merged); **held for HR** (`restricted_match`: row → `needs_review`/`restricted_match`, so RLS hides it from the recruiter; nothing else is written). | OUT-05-01, OUT-05-02 |
| FR-05-07 | Audit: `import_rows.raw` is never changed. The edited values are kept separately in `import_rows.edited`. The job's original counts (`rows`, `created`, `merged`, `needs_review`, `held_for_hr`) are never changed. The job page adds **"Fixed later: N (M held for HR review)"**, computed from `import_row_status`. | OUT-05-01 |
| FR-05-08 | `import_row_status` (pod-private, no personal data) is what the row's poll reads. `fix_queued` keeps polling. `imported_after_edit` and `still_needs_review` render the review row again, now from `import_rows`. `held_for_hr` renders **"Held for HR review"**, and polling stops. The worker writes this table in the same transaction as the fix. | OUT-05-02 |
| FR-05-09 | Personal data: the edited values travel only in the POST body. They never appear in a URL, a redirect, an error message, a log line, an event or the outbox. The event is `import_row_fixed` with `{job_id, row_id, outcome}`; `outcome` is a code from the fixed list `created`, `merged`, `still_needs_review`, `matches_two_candidates`, `held_for_hr`, `fix_failed` (added to the allowlist). `consent_at` stays NULL and `consent_source` stays `board_export_unverified`. | OUT-05-02 |
| FR-05-10 | Concurrency: the move to `fix_queued` is **one conditional update** (`… where status = 'needs_review' and reason = any(EDITABLE)`). If two people submit, or one person submits twice, one wins. The other gets `409` with the row as it now is, and no second outbox row is created. | OUT-05-01 |
| FR-05-11 | Validation follows the import rules: `import_row` decides. A name is required only when the row matches no one. Email and phone are normalized by `normalize_email` / `normalize_phone_vn`. The form checks length (each field ≤ 200 characters, skills ≤ 500) and, since FIX-03, that a phone it was given can be read (else "Phone not recognised: check the number"). An error names the field and never repeats the value, and the form is re-shown in place, filled in. | OUT-05-01 |
| FR-05-12 | If the worker gives up (3 failed attempts, `on_dead`), the row goes back to `needs_review` (same reason, edited values kept), `import_row_status` = `still_needs_review`, and `import_row_fixed` is emitted with outcome `fix_failed`. The recruiter can submit again. | OUT-05-01 |
| FR-05-13 *(approved Dec 5)* | **Discard follows the same pod rule.** The RLS policy for the uploading pod covers every UPDATE on `import_rows` by the app role, so another pod's Discard gets `404` too. Today any pod in the tenant can discard. | OUT-05-02 |
| FR-05-14 *(approved Dec 5)* | **Only the uploading pod sees a job's review rows.** Other pods see the job's counts only. Otherwise another pod could watch a fixed row vanish (held for HR) and link it to that row's raw contact details. It also stops another pod's file contacts from showing to every pod. This is a small change to row 01's job page; Carbon Bank has one pod, so it changes nothing there. | OUT-05-02 |
| FR-05-15 *(approved Dec 5)* | **The event console redacts `row_id`** (in `import_row_fixed` and `import_row_discarded`) to `hidden` for any viewer whose pod didn't upload that row's job, as it already does for `candidate_id`. | OUT-05-02 |

## Data (new migration `db/migrations/011_review_row_fix.sql`; 001–010 are not edited)
- `import_rows`:
  - The status check gains `fix_queued` and `imported_after_edit`. The old constraint is dropped and recreated.
  - New columns:
    - `edited jsonb`: the board-shaped row after the edit (PII; under the same RLS as `raw`)
    - `edited_at timestamptz`
    - `fix_round int not null default 0`: bumped on every submit; part of the outbox key
    - `fixed_by_role text`
    - `fix_outcome text check (fix_outcome in ('created', 'merged'))`
  - No backfill: every new column is nullable or has a default.
- `import_rows` RLS: a new **restrictive** policy `uploading_pod_updates`, `for update to pragmati_app`. It passes only
  when `exists (select 1 from import_jobs j where j.id = job_id and j.uploaded_by_pod = nullif(current_setting('app.pod_id', true), ''))`.
  The worker is not under it, and the select policy `tenant_and_restricted` is unchanged.
- **`import_row_status`** (new):
  - Columns: `row_id uuid primary key references import_rows (id) on delete cascade`, `tenant_id`, `pod_id`, `job_id`,
    `status`, `updated_at`.
  - `status` is one of `fix_queued`, `imported_after_edit`, `still_needs_review`, `held_for_hr`.
  - It holds **no personal data, no reason detail and no candidate id**.
  - Foreign keys: `tenant_id` → `tenants`, `(tenant_id, pod_id)` → `pods`, `job_id` → `import_jobs`.
  - RLS, enable + **force**: `tenant_id = nullif(current_setting('app.tenant_id', true), '')` and
    (`pod_id = nullif(current_setting('app.pod_id', true), '')` or worker-system), with the same `with check`.
  - Grants: `select, insert, update` to `pragmati_app`, `pragmati_worker`. Nothing to `pragmati_integration` or `sim_role`.
- `outbox`: new kind `import.fix_row`. The idempotency key is `import-fix:<row_id>:<fix_round>`, and the payload holds
  ids only. The integration role's restrictive policy (010) already shuts it out.
- `app/adapters/inbound/boards.py`:
  - `row_from_raw(board, row_no, raw)`: the per-row mapping the three parsers already do, moved into one function.
    The parsers and the fix both call it, so there is no second mapping. It is a refactor with no change in behaviour,
    built in **its own card** (approved Dec 5). That card's done-check is the parser tests plus a fresh-seed import of
    the three exports giving **42 new / 21 merged / 2 review**.
  - `EDITABLE_FIELDS[board]`:
    - TopDev: `full_name`, `email`, `phone`, `skills`
    - ITviec: `ho_ten`, `email`, `so_dien_thoai`, `ky_nang` (a list; edited as comma-separated text)
    - LinkedIn: `First Name`, `Last Name`, `Email Address`, `Phone Number`, `Skills`

## Lock order (approved Dec 5; CLAUDE.md Rules)
**Outbox row → import row → candidate row → hire row → submittals.** Import rows are locked **only** through
`app/core/locks.py`:
- `lock_for_update(conn, candidate_id=None, hire_id=None, *, import_row_id=None)` locks, in this order, the import row
  (if given), then the candidate (if given), then the hire (if given).
- It returns the candidate as today, or None when no candidate was asked for or the viewer can't see it. The caller
  reads its import row itself, after the lock.
- These paths call it before they touch the row:
  - the fix POST (before its conditional update);
  - Discard (it replaces Discard's own `select … for update`);
  - the worker's `import.fix_row` (after its outbox row; the candidate is then locked later, inside `_merge`, which is
    still forward in the order);
  - `on_dead`.
- `tests/test_lock_order.py` adds `import_rows` to the tables its scan checks, and the planted-violation check gets an
  `import_rows` line.
- The rule that an UPDATE comes only after `lock_for_update` in the same transaction (KL-03-02) now covers `import_rows` too.

## Flows
**Fix (happy path)**
1. Recruiter (uploading pod) opens `/imports/{job_id}`. A review row with an editable reason shows **Edit and import**,
   a `<details>` holding the form, prefilled.
2. Submit → `POST /imports/{job_id}/rows/{row_id}/fix` (url-encoded body). In one `tenant_tx`:
   - `lock_for_update(conn, import_row_id=row_id)`;
   - a conditional `update import_rows set edited, edited_at, fix_round = fix_round + 1, fixed_by_role, status = 'fix_queued'
     where id and job_id and status = 'needs_review' and reason = any(EDITABLE) returning fix_round`. RLS adds the
     pod rule;
   - upsert `import_row_status` (`fix_queued`);
   - `outbox.enqueue('import.fix_row', 'import-fix:<row_id>:<fix_round>', {job_id, row_id})`.
3. The reply is the row fragment showing "Importing…", with `hx-get=/imports/{job_id}/rows/{row_id}/status`,
   `hx-trigger="every 1s"` and `hx-swap="outerHTML"`.
4. The worker claims the outbox row, then, in its work transaction:
   - `lock_for_update(conn, import_row_id=row_id)` (after its outbox row), then reads the row. Not `fix_queued` any
     more → return (idempotent).
   - maps the row with `row_from_raw(board, row_no, edited)` and calls
     `pool.import_row(conn, ImportJob(job_id, board, fixed_by_role), row, fix_of=row_id)`.
   - writes `import_row_status`, and emits `import_row_fixed` (`ui_trigger` `import_fix_worker`), all in that same transaction.
5. The next poll reads `import_row_status`:
   - `imported_after_edit` → the row shows "Imported after edit: new candidate" or "merged into an existing candidate",
     with a link to `/candidates/{id}`. Polling stops.
   - `still_needs_review` → the row is shown again with its (new) reason and Edit and import, prefilled with the edited values.
   - `held_for_hr` → "Held for HR review". Polling stops.

**Failure paths**
- 2 finds no row: it is another pod's, not visible, unknown, or not in that job → `404`. The row is visible but not
  editable (moved on, or a reason outside EDITABLE) → `409` with the row as it now is.
- 2 gets a field that's too long → `422`, with the form re-shown and filled in. Nothing is written.
- 4 raises → the outbox retries (1 s, 2 s). On the 3rd failure `on_dead` sends the row back to review (FR-05-12).

## API contract (HTML fragments; htmx 4 swaps 4xx, so every error is a deliberate fragment)
| Method, path | Body | Responses |
| --- | --- | --- |
| `GET /imports/{job_id}` (changed) | – | `200` page. The review list now includes `fix_queued` and `imported_after_edit` rows, plus "Fixed later: N (M held for HR review)". Other pods get the counts only (FR-05-14). `404` and `401` as today. |
| `POST /imports/{job_id}/rows/{row_id}/fix` | url-encoded `EDITABLE_FIELDS[board]` | `200` polling fragment · `401` no persona · `404` "This row is not available." · `409` the row fragment as it now is, plus a note ("Already being imported." / "Already imported." / "Discarded." / "This row can't be edited.") · `422` the form again, filled in, with "Name is too long (200 characters at most)" |
| `GET /imports/{job_id}/rows/{row_id}/status` | – | `200` a fragment by `import_row_status` (above) · `404` when the viewer's pod has no status row for it (another pod, unknown id, never fixed) · `401` |
| `POST /imports/{job_id}/rows/{row_id}/discard` (changed) | – | as today, plus `404` for another pod (FR-05-13) and `409` "Already being imported." for `fix_queued` |

The access log records the route templates only (`/imports/{job_id}/rows/{row_id}/fix`). Nothing in a URL is personal.

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Fix with all of name, email and phone empty | now (Rules) | `import_row` → `still_needs_review`, `missing_name_and_contact` |
| No name, contact matches one candidate | now (Rules) | merged (a name is needed only when no one matches) |
| No name, contact matches no one | now (Rules) | `still_needs_review`, `missing_name` |
| A typed phone that isn't a VN number | now (changed Dec 5, FIX-03) | a VN mobile or landline, or a `+` country-code number, is read; anything else gets `422` "Phone not recognised: check the number". Imports keep an unreadable phone as given (B-07) |
| Fix matches two candidates | now | stays `matches_two_candidates`, neither person changes |
| Fix matches the L9 candidate (current or old contact) | now (Heads-up) | `held_for_hr`; no candidate is created or changed; the recruiter sees only "Held for HR review" |
| The HR exec fixes a row whose contact is the L9 candidate's | now (Rules: the restricted check uses the fixer's role) | merges into the L9 record, as an HR exec upload would |
| Double submit / two people at once | now | conditional update: one `200`, one `409`; one outbox row |
| Submit while the row is `fix_queued` | now | `409` "Already being imported." |
| Fix again after `still_needs_review` | now | allowed; `fix_round` + 1 gives a new outbox key |
| Worker runs the same outbox row twice | now (Rules) | the second run finds the row isn't `fix_queued` and changes nothing |
| Worker fails 3 times | now | FR-05-12 |
| A merge racing a placement or Log contact on the same person | now (Rules: lock order) | `_merge` locks through `lock_for_update`, as today |
| Discard vs fix at the same moment | now | both take the row's lock through `lock_for_update`; the second sees the new status → `409` |
| Another pod, another tenant, no cookie | now | `404`, `404`, `401` |
| A row RLS hides (`restricted_match`) for a recruiter | now | `404`, the same as unknown |
| Same person fixed in two jobs | now (Rules) | the second fix merges into the first's candidate |
| Fixing a row of a job that is still running | n/a | rows exist only once the job is done (one transaction) |
| Money / time | n/a | |

## Security
- **Who can change a row:** the uploading pod only. RLS enforces it with the restrictive update policy, and the handler
  checks too. A restricted row stays invisible to recruiters (unchanged policy).
- **The held answer** lives only in `import_row_status` (pod-private, no PII, no reason, no candidate id). Other pods
  can't read it (`404`). The job-level "M held for HR review" count is shown to the uploading pod only; `import_completed`
  already carries a job-level `held_for_hr` count.
- **PII:** edited values live only in `import_rows.edited`, under tenant RLS. Outbox payloads hold ids; `import_row_fixed`
  holds `job_id`, `row_id` and `outcome` (allowlisted); errors name the field and never the value; access log records
  route templates. The fix's typed values go into the PII scans:
  - `tests/pii_scan.py` gains a scan of `import_row_status` and the `import.fix_row` outbox payloads;
  - PROOF pipes `docker compose logs` through `tests/scan_logs.py`.
- **Consent:** never touched (`_create` already writes `board_export_unverified`; `_merge` leaves consent alone).
- **Core:** `app/core/pool.py` gains `fix_of` only, with no tenant name and no client system name
  (`test_no_core_branching.py`).

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-05-01 | As the CB recruiter, after the TopDev import: the `missing_name_and_contact` row shows Edit and import with its raw fields prefilled. Rows that are `discarded`, imported, `fix_queued` and (for the HR exec) `restricted_match` show no Edit action. | FR-05-01, 02 |
| AC-05-02 | The POST answers `200` with a fragment that polls every 1 s. The row is `fix_queued`, `raw` is unchanged, there is exactly one `import.fix_row` outbox row with payload `{job_id, row_id}`, and **no candidate is written before the worker runs**. | FR-05-04, 07 |
| AC-05-03 | A fixed `missing_name` row (a new name, an email no one has) creates **exactly one** candidate (`consent_at` NULL, `consent_source` `board_export_unverified`). The row is `imported_after_edit`, linked to that candidate, `fix_outcome` = `created`. The job's original counts are unchanged. The page shows "Fixed later: 1 (0 held for HR review)". | FR-05-05, 06, 07, 09 |
| AC-05-04 | A fixed row whose phone (typed as `0…`) matches an existing candidate **merges**: the candidate count is unchanged, one new `candidate_sources` row, `fix_outcome` = `merged`, no duplicate. | FR-05-05, 06, 11 |
| AC-05-05 | A fix that still has no name and no contact comes back `still_needs_review` with reason `missing_name_and_contact`, shown in place with the edited values. A second fix of the same row is then accepted (new outbox key). | FR-05-06, 08 |
| AC-05-06 | A fix whose email is person A's and whose phone is person B's stays `needs_review` / `matches_two_candidates`. A and B are unchanged. | FR-05-06 |
| AC-05-07 | **A fix with the L9 candidate's phone** creates no candidate and leaves the L9 record unchanged. The recruiter's poll shows only **"Held for HR review"** (no trigger, so polling stops). The row is no longer in the recruiter's review list. The page shows "Fixed later: 0 (1 held for HR review)". | FR-05-06, 08 |
| AC-05-08 | **The HR exec** still sees that restricted row in full (raw, edited values, reason `restricted_match`), with no Edit action. | FR-05-02, 06 |
| AC-05-09 | **Pod B gets `404`** for Pod A's row, on the status GET (including the held row's) and on the fix POST. Another tenant also gets `404`, and no cookie gets `401`. Nothing changes. | FR-05-03, 08 |
| AC-05-10 | The recruiter's POST to fix a `restricted_match` row (id taken from the DB) → `404`. A `discarded` row → `409`. An imported row → `409`. | FR-05-02, 03 |
| AC-05-11 | **Double submit:** two POSTs for one row → exactly one `200` and one `409` (the second shows the row as it now is), and exactly one outbox row. Also run with the two truly at once (threads). **Mutation check:** with `status = 'needs_review'` removed from the update, this test fails. | FR-05-10 |
| AC-05-12 | Running the same `import.fix_row` twice changes nothing the second time. After 3 failures (`on_dead`) the row is `needs_review` again, the status is `still_needs_review`, and `import_row_fixed` has outcome `fix_failed`. | FR-05-05, 12 |
| AC-05-13 | **Personal data:** the typed name, email and phone appear in none of `events`, the outbox payloads, `import_row_status`, the access log or worker output. **The personal-data scan of `import_row_status` finds 0.** `import_row_fixed` carries only `job_id`, `row_id` and `outcome`, and an extra key raises. At PROOF, `scan_logs` over `docker compose logs` = 0. | FR-05-09 |
| AC-05-14 | A 201-character name → `422`: the form is re-shown filled in, the message names the field and doesn't repeat the value, and nothing is written. | FR-05-11 |
| AC-05-15 | Pod B gets `404` on Discard of Pod A's row. Pod B's view of Pod A's job shows the counts and no review rows. Pod B's event console shows `row_id: hidden` for Pod A's `import_row_fixed`. | FR-05-13, 14, 15 |
| AC-05-16 | **Regression:** the full `pytest` suite passes (including `test_no_core_branching`, `test_tenant_guard` (new table forced), `test_migration_checksums`, `test_lock_order`, which now also scans `import_rows` and has a planted `import_rows` violation). Row 01's tests pass after the FR-05-13/14 change. **`scripts/proof_02.sh` and `scripts/proof_03.sh` pass.** | all |
| AC-05-17 | **Human check (browser), Hoang:** during clinic task 1, as the CB recruiter, upload TopDev, open the job and fix its review row (a name plus a new phone) with Edit and import. The row turns into "Imported after edit: new candidate", and the link opens the candidate with "Consent not verified". | FR-05-01, 04, 06, 07 |
| AC-05-18 *(Dec 5, FIX-03)* | **Unreadable phone on the fix form:** a phone no rule reads (Hoang's `09012333210`, or a pre-2018 11-digit mobile such as `0162 345 6789`) → `422` with "Phone not recognised: check the number"; the value stays in the field (once, in the input), is never echoed into the message, the access log or any event, and nothing is written (no edit, no outbox row, no status row). The check runs in the server's POST handler, so a request sent around the page gets the same `422`. Valid numbers pass and are imported with their E.164 form: a 10-digit Vietnamese mobile, a Vietnamese landline, `+1 415 …`, `+49 30 …`. **Mutation check:** with the form's phone check removed, the `422` tests fail. | FR-05-11 |

## Known limits
- **KL-05-01 (accepted Dec 5, Hoang, after the side-agent Heads-up):** A fixed row held for HR keeps its edited values
  for audit. The HR exec can see them but can only discard; if needed, they update the restricted profile by hand.
  Re-uploading the board file doesn't help, because the recruiter's fix isn't in any file. Parked in ROADMAP-02: "HR
  imports or merges a held fix" (CL-8).

## Research (2026-12-05)
- No new library. The htmx 4 usage is the same as row 01's, which was checked against the vendored 4.0.2 source in
  C-01-008:
  - `hx-post` on the `<form>`, url-encoded by default;
  - `hx-target="closest .review-row"`, with `hx-swap="outerHTML"`;
  - the `every 1s` polling that stops when the reply has no `hx-trigger`;
  - 4xx swapped in.
- The `<details>` element needs no JS.
- FastAPI reads the url-encoded form with `await request.form()`, through python-multipart (approved Dec 3).
- PostgreSQL: a restrictive policy `for update to <role>` is ANDed with the permissive policies (CREATE POLICY docs, PG 18).
