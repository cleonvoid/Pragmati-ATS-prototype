# PLAN-05: Edit and import a needs-review row

**Status:** Done  <!-- Draft → Approved → Building (C-05-00X) — next: <one line> → Proof → Done -->
**Spec:** SPEC-05 (approved Dec 5, `072f034`, 17 ACs) · **Branch:** `feat/05-review-row-edit`
**Roadmap row:** 05 (ROADMAP-02, slot Sat Dec 5 evening; planning at ~18:00 ICT)

## Context
PLAN approved Dec 5 by Hoang (plan mode).

The clinic (CL-8, 01:17) showed the Carbon Bank recruiter fixing a row that's missing details by calling the candidate.
Row 01 offers only Discard or a re-upload. Row 05 lets the uploading pod fix the row on the job page. The fix runs in
the worker, through the same `pool.import_row` as an import, so dedupe, the restricted-match rule and consent behave
exactly as they do for an import. Hoang's approval conditions are folded in:
- SPEC-01 change note (done), and row 01's tests rerun;
- the import-row lock goes through `lock_for_update`, and `test_lock_order` scans `import_rows`;
- `boards.row_from_raw` gets its own card.

## Decided while planning (small, no SPEC change)
- **Core vs adapter vs web:**
  - `app/core/imports.py` gains `queue_fix(conn, job_id, row_id, edited)`, which returns `queued` / `not_found` /
    `conflict` plus the row, and `record_fix(conn, row_id, result)`, which writes `import_row_status` and emits
    `import_row_fixed`.
  - `app/core/pool.import_row` gains `fix_of=None`. Only `_add_import_row` / `_review` branch on it: insert a new row,
    or update the existing `fix_queued` row.
  - The worker handler is a new inbound adapter, `app/adapters/inbound/review_fix.py` (`run_job`, `on_dead`), next to
    `unified_import.py`. It maps the edited values with `boards.row_from_raw`, then calls the core.
  - The web layer parses the form and renders the fragments.
- **`EDITABLE_REASONS`** = (`missing_name`, `missing_name_and_contact`, `matches_two_candidates`), one constant in
  `core/imports.py`, used by the conditional update and by the template's `editable` flag.
- **Form encoding:** the inputs are named after the raw keys (LinkedIn's have spaces, which url-encoding handles),
  read with `await request.form()`. Only the keys in `boards.EDITABLE_FIELDS[board]` are taken; anything else in the body
  is ignored. ITviec's `ky_nang` is typed as comma-separated text and stored back as a list.
- **`import_row_status.pod_id`** comes from the job's `uploaded_by_pod` (`queue_fix` inserts it under the pod policy's
  `with check`). The worker only updates it.
- **The PII scan** (`tests/pii_scan.py`):
  - `current_pii` adds the names (LinkedIn as "First Last"), emails and phones (all forms) found in `import_rows.raw`
    and `import_rows.edited`;
  - `SCANNED` adds `import_row_status` (every column);
  - the typed values are fresh fakes, so a leak can't hide behind a seeded value.

## Files that change
- `db/migrations/011_review_row_fix.sql` (new):
  - `import_rows` columns and status check (`import_rows_status_check` dropped and recreated);
  - the restrictive `uploading_pod_updates` policy, `for update to pragmati_app`;
  - the `import_row_status` table with its FKs, RLS (enable + force, tenant + pod or worker-system) and grants.
- `app/core/locks.py`: `lock_for_update(conn, candidate_id=None, hire_id=None, *, import_row_id=None)`, which locks the
  import row → the candidate → the hire. Existing callers don't change.
- `app/adapters/inbound/boards.py`: `row_from_raw(board, row_no, raw)` (the parsers call it), `EDITABLE_FIELDS`.
- `app/core/pool.py`: `fix_of`. `app/core/imports.py`: `queue_fix`, `record_fix`, `EDITABLE_REASONS`.
- `app/core/events.py`:
  - `import_row_fixed` {`job_id`: ID, `row_id`: ID, `outcome`: code};
  - `FIX_OUTCOMES` = `created`, `merged`, `still_needs_review`, `matches_two_candidates`, `held_for_hr`, `fix_failed`;
  - `redact_for_viewer(..., visible_row_ids=None)`, which hides `row_id`.
- `app/adapters/inbound/review_fix.py` (new). `app/worker.py`: `HANDLERS["import.fix_row"]`.
- `app/web/imports.py`:
  - `POST …/fix` and `GET …/rows/{row_id}/status`;
  - Discard goes through `lock_for_update`;
  - the job page: review rows for the uploading pod only, the fixed rows, and "Fixed later: N (M held for HR review)".
- `app/web/routes.py`: the event console works out which `row_id`s the viewer may see (rows of jobs their pod uploaded).
- Templates:
  - `_review_row.html`: an Edit and import `<details>` form, the fixed-row lines and the notes;
  - new `_fix_status.html` (polling / Held for HR review);
  - `job.html`: the Fixed later line, and counts only for other pods.
- Tests:
  - new `tests/test_review_row_fix.py`;
  - `tests/test_lock_order.py`: `import_rows` in the scan, plus a planted line;
  - `tests/pii_scan.py`, as above;
  - `tests/test_event_console.py`: `row_id` hidden;
  - `tests/test_shared_pool_web.py`: Pod B Discard → 404, Pod B sees counts only.
- `README.md`: a "Fixing a review row" paragraph. `scripts/proof_01.sh`: unchanged, but rerun.

## Order and risks
1. **C-05-001, the tests first.**
   - Risk: the double-submit thread test may be flaky. It uses the existing `web_in_thread` / `assert_waits_on`
     helpers (`test_placement_lock.py`), so the second request really waits on the row lock.
2. **C-05-002, `row_from_raw`.**
   - Risk: a behaviour change in the parsers. The guard is the parser tests plus the fresh-seed 42/21/2 import.
3. **C-05-003, migration and lock helper.**
   - Risk: the restrictive policy's `exists` on `import_jobs` reads `import_jobs` through its own RLS (tenant only):
     intended.
   - Risk: Discard's `409` and `404` logic must still pass row 01's tests.
   - The migration has no backfill (new nullable or default columns), so the FORCE-lift rule doesn't apply. That will be
     said in the file.
4. **C-05-004, core and worker.**
   - Risk: `import_row` must stay byte-for-byte the same path for imports. `test_shared_pool_import.py` and
     `test_pool_dedupe.py` must stay green.
   - Risk: lock order. The handler takes the outbox row, then `lock_for_update(import_row_id=…)`, then (inside
     `_merge`) the candidate: forward only.
5. **C-05-005, web.**
   - Risk: htmx 4 swaps 4xx, so every 404/409/422 must be a deliberate fragment.
   - Risk: the held row must disappear from the recruiter's list while the count still shows it.
6. **C-05-006, README and PROOF.**
   - Risk: `proof_02.sh` / `proof_03.sh` share the demo DB. They're run after a deliberate `--reset` (memory: no
     hand-deleting demo rows).
- **Time:** 6 cards in about 4 h (the final code is due Sun 23:59). If a card runs more than 1 h over, I'll say so at
  its STOP. The cut would be FR-05-15 (console `row_id` redaction) last. Row 06 is the roadmap's cut list item.

## Cards
**Model:** opus for a card touching signatures, concurrency, RLS, migrations, the outbox or a 500 ms path; sonnet for
pages, templates, fixtures, README, and cards whose tests are already written. Opus wins when both apply.

| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-05-001 | Acceptance tests from SPEC-05, failing first: `test_review_row_fix.py` (every AC except 16's script runs and 17), the `test_lock_order` scan of `import_rows` + a planted line, the `pii_scan` extension, the console `row_id` test, the row-01 web test changes | 01–15, 16 (lock scan) | the new tests are collected and fail for the right reason (404 on the new routes / missing column / missing `fix_of`); the old suite is still green | done | opus |
| C-05-002 | `boards.row_from_raw(board, row_no, raw)`: the three parsers call it; no behaviour change. `EDITABLE_FIELDS` too | 04, 05 (one mapping), 16 | `pytest tests/test_shared_pool_import.py -k parser` green; **fresh-seed import of the three exports = 42 new / 21 merged / 2 review** (`test_import_counts_three_exports_in_order` on `pragmati_test`); full suite green | done | sonnet |
| C-05-003 | Migration 011 (columns, status check, restrictive update policy, `import_row_status` + RLS + grants); `lock_for_update(..., import_row_id=)`; Discard via the helper; OpenAPI stubs for `POST …/fix` and `GET …/rows/{row_id}/status` (→ `501`) | 09 (DB side), 10 (Discard 409), 15 (Discard 404), 16 | migration applies on the test DB only, and the demo DB still has no 011 (`MIGRATIONS_MAX` = 010 for every service; `test_migration_ceiling` green); `test_tenant_guard` (new table forced), `test_migration_checksums`, `test_lock_order` (scan + planted line) green; **no `for update` left in `app/web/imports.py` (Discard locks through the helper)**; **row 01's tests rerun** (`test_shared_pool_import.py`, `test_shared_pool_web.py`, `test_pool_dedupe.py`) green; full suite | done | opus |
| C-05-004 | Core and worker: `pool.import_row(fix_of=)`, `imports.queue_fix` / `record_fix`, the `import_row_fixed` allowlist, `review_fix.py` handler (`run_job`, `on_dead`), worker registration | 02 (DB side), 03, 04, 05, 06, 07 (DB side), 08 (DB side), 12, 13 (events, outbox, `import_row_status`) | core and worker tests in `test_review_row_fix.py` green (they call `queue_fix` and `run_worker()` directly); `test_no_core_branching`, the import and dedupe tests green; full suite | done | opus |
| C-05-005 | Web: the fix POST (404/409/422 fragments), the status poll, the job page (Edit form, fixed rows, Fixed later line, review rows for the uploading pod only), the console `row_id` redaction. **Mutation check** | 01, 02, 07, 08, 09, 10, 11, 13 (access log), 14, 15 | all of `test_review_row_fix.py` green; **another pod's import-row lock finds no row and doesn't wait; Discard of a `fix_queued` row → 409 'Already being imported.' (each with a test)**; **mutation: remove `status = 'needs_review'` from the conditional update → the double-submit test fails; restore from a saved copy**; **mutation: show Edit on a restricted row → the not-shown test fails; restore from a copy**; **web tests for each outcome checked by hand at C-05-004, plus two new ones (another tenant on an unfixed row → 404; HR exec on a held row → 409)**; row 01's web tests rerun; full suite | done | opus |
| C-05-006 | README paragraph; PROOF run: curl calls for each new route, `proof_01.sh`, `proof_02.sh`, `proof_03.sh`, `scan_logs` over `docker compose logs`, the break-it attempts (another pod, changed ids, no cookie); Human check H-05-006-1 | 13 (logs), 16, 17 | delete the `MIGRATIONS_MAX` line from `docker-compose.yml`, then `docker compose down -v && up --build`; the logs show `migrations: ceiling none, applied up to 011`; full suite; `proof_01.sh`, `proof_02.sh`, `proof_03.sh` all PASS; `scan_logs` = 0; the PROOF log filled | done | sonnet |

## Trace check
- [x] Every AC has at least one card (01–15 → 001 plus a build card; 16 → 002/003/006; 17 → 006; 18 → FIX-03, added Dec 5).
- [x] Every card names its ACs.
- [x] C-05-001 is the acceptance tests. C-05-003 updates the OpenAPI (route stubs) before any handler.
- [x] It follows the Stack, Architecture and Rules in CLAUDE.md: no new dependency (`request.form()` uses python-multipart, approved Dec 3); a new migration only; FORCE RLS on the new table; the lock order through `lock_for_update`; personal data only in the POST body; events allowlisted.
- [x] No tenant names in `app/core/` (`pool.py` / `imports.py` changes are client-neutral; `test_no_core_branching.py` runs in every card).

## Human checks
### C-05-006 Clinic task 1 in the browser (steps: `docs/plan/cards/C-05-006.md`)
- **H-05-006-1** As the CB recruiter, upload `fixtures/topdev_export.csv` on /imports, then open the job. The
  `missing_name_and_contact` row (TD-5004) shows Edit and import. Type a name and a new phone (`09…`), then Submit. Within
  about 2 s the row reads "Imported after edit: new candidate", and the page shows "Fixed later: 1 (0 held for HR review)".
  The link opens the candidate with "Consent not verified", and the console shows `import_row_fixed` (`outcome`
  `created`) with no name or phone. ACs: AC-05-17.
  Result: **pass**, Sat Dec 5, 2026 (Hoang): steps 1–6 OK. Step 4's "Fixed later: 1 (0 held for HR review)" shows after a
  page reload (the 1 s poll swaps only the row; backlog B-08). Found during the check: an 11-digit `09…` phone was accepted
  and kept unnormalized (Hoang: a bug to fix; see the next STOP).
  Confirmed at the PROOF approval (Hoang, Dec 5): fixed TopDev's review row in the browser, the row polled to imported,
  and the job shows "Fixed later: 1".

## Verification (end to end)
- Every card runs `docker compose exec app pytest`, the full suite on `pragmati_test`.
- C-05-005: the mutation check, done from a saved copy (CLAUDE.md: never `git checkout` over work).
- Migration 011 runs only on `pragmati_test` until PROOF (CLAUDE.md Rules, Dec 5). This is enforced: `docker-compose.yml`
  gives every service `MIGRATIONS_MAX: "010"`, so `init` (a restart) and `exec app python -m app.seed --reset` (the
  proof scripts) skip 011 and start normally. `tests/conftest.py` removes it, so the test DB has every migration
  (`tests/test_migration_ceiling.py`). The app and the worker log `migrations: ceiling 010, applied up to 010` at
  startup. C-05-006 **deletes the `MIGRATIONS_MAX` line**, which is the explicit step that applies 011 to the demo DB,
  once every row 05 card is done and 011 is final, right before the Human checks.
- **If row 05 is abandoned, `down -v` and reseed restores main's demo DB.**
- C-05-006 / PROOF:
  - delete the `MIGRATIONS_MAX` line from `docker-compose.yml` (row 05 merges with no ceiling); then
  - `docker compose down -v && docker compose up --build -d` (the first time 011 reaches the demo DB), and
    `docker compose logs app worker | grep migrations:` shows `ceiling none, applied up to 011`;
  - curl, with cookies for the CB recruiter, Pod A and Pod B: the fix POST → `200`, the double POST → `409`, Pod B → `404`,
    and the status poll;
  - `scripts/proof_01.sh`, `scripts/proof_02.sh` and `scripts/proof_03.sh` (after `--reset`);
  - `docker compose logs app worker sims | python tests/scan_logs.py` → 0;
  - then the PROOF log, with each AC's pass or fail and its evidence.

## PROOF log
(Results of the Human checks are copied in here with their dates.)

**PROOF approved by Hoang, Sat Dec 5, 2026.** Merged into `main`.

PROOF run Sat Dec 5, 2026, on a clean stack: `MIGRATIONS_MAX` deleted from `docker-compose.yml`, `docker compose down -v &&
docker compose up --build -d`, both `app` and `worker` log `migrations: ceiling none, applied up to 011`. Live checks: 27
curl/SQL checks (fix, double submit, poll, held for HR, Pod B, another tenant, no cookie, changed ids, console, personal
data): ALL PASS. Break-it: another pod `404` on fix, discard and status; another tenant `404`; no cookie `401`; an unknown
row id and a row id under another job `404`; a malformed id `422`; nothing written by any of them.

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-05-01 | pass | `test_fix_edit_action_is_shown_on_editable_rows_with_the_raw_fields_filled_in`, `test_fix_edit_action_is_not_shown_on_discarded_queued_or_restricted_rows` (mutation: Edit on `restricted_match` → fails, C-05-005); live: the TopDev job page offers Edit and import on the review row |
| AC-05-02 | pass | `test_fix_post_queues_the_row_polls_and_writes_no_candidate`; live: fix POST `200` + `hx-trigger="every 1s"`, one `import.fix_row` outbox row |
| AC-05-03 | pass | `test_fix_missing_name_row_creates_exactly_one_candidate`; live: row `imported_after_edit` / `created`, `consent_at` NULL, `board_export_unverified`, profile says Consent not verified |
| AC-05-04 | pass | `test_fix_row_whose_phone_matches_an_existing_candidate_merges_without_a_duplicate` |
| AC-05-05 | pass | `test_fix_that_still_has_nothing_stays_in_review_and_can_be_fixed_again` |
| AC-05-06 | pass | `test_fix_matching_two_candidates_stays_in_review_and_changes_no_one` |
| AC-05-07 | pass | `test_fix_with_the_l9_phone_is_held_for_hr_and_the_recruiter_sees_only_that`, `test_fix_core_the_worker_turns_a_fix_with_the_l9_phone_into_restricted_match_held_for_hr` (two mutations fail it); live: poll shows Held for HR review only, no trigger, candidates unchanged, L9 row hash unchanged, "Fixed later: 0 (1 held for HR review)" |
| AC-05-08 | pass | `test_fix_held_for_hr_the_hr_exec_still_sees_the_full_restricted_row`; live: HR exec's page shows `restricted_match`, no Edit action |
| AC-05-09 | pass | `test_fix_another_pod_or_tenant_gets_404_and_changes_nothing`, `test_fix_another_tenant_gets_404_on_a_row_never_fixed`; live: Pod B fix/discard/status `404`, CB recruiter `404`, no cookie `401`, nothing written |
| AC-05-10 | pass | `test_fix_restricted_row_is_404_and_discarded_or_imported_rows_are_409`, `test_fix_hr_exec_posting_a_fix_for_a_held_row_gets_409_and_nothing_is_written`, `test_fix_discard_of_a_queued_row_is_409_already_being_imported` |
| AC-05-11 | pass | `test_fix_double_submit_one_wins_the_other_gets_409`, `test_fix_double_submit_at_the_same_moment_waits_and_one_gets_409`; mutation (no `status = 'needs_review'`) → both fail, restored from a copy (C-05-005); live: second POST `409` Already being imported, one outbox row |
| AC-05-12 | pass | `test_fix_worker_running_the_same_fix_again_changes_nothing`, `test_fix_after_three_failed_attempts_goes_back_to_review` |
| AC-05-13 | pass | `test_fix_typed_values_reach_no_event_outbox_status_row_log_or_worker_output`, `test_fix_event_allowlist_refuses_anything_but_ids_and_an_outcome_code`; live: typed values in events/outbox/`import_row_status` = 0, `import_row_fixed` keys = job_id/outcome/row_id; `scan_logs` over `docker compose logs app worker sims`: 1134 lines, 800 values, **0 found**; the fix route logged as its template (20 lines) |
| AC-05-14 | pass | `test_fix_too_long_name_is_422_with_the_form_filled_in_and_nothing_written`; FIX-03: `test_fix_phone_the_app_cannot_read_is_422_and_nothing_is_written` (mutation-checked), `test_fix_with_an_international_or_landline_phone_is_accepted_and_imported` |
| AC-05-15 | pass | `test_fix_another_pod_sees_the_job_counts_but_no_review_rows`, `test_console_hides_review_row_ids_from_pods_that_did_not_upload_the_job`, `test_import_page_discard_by_another_pod_is_a_404_and_changes_nothing`; live: Pod B job page counts only, console row id hidden for Pod B, shown for Pod A |
| AC-05-16 | pass | Clean stack (`MIGRATIONS_MAX` deleted, `down -v && up --build`, logs `ceiling none, applied up to 011`). Full suite **722 passed, 0 failed**; after FIX-03 and AC-05-18 (Dec 5, changed during PROOF, so rerun) **729 passed, 0 failed** and the four proof scripts again `proof_01.sh` 61/0, `proof_02.sh` 63/0, `proof_03.sh` 129/0, `proof_05.sh` 27/0 (PASS/FAIL). Proof scripts, rerun after the fix below: `proof_01.sh` 61 PASS / 0 FAIL, `proof_02.sh` 63 / 0, `proof_03.sh` 129 / 0, `proof_05.sh` 27 / 0 (new: this row's live checks, saved from the PROOF run). First run: proof_01 1 FAILED, proof_03 4 FAILED, all text matches left stale by the `chore/ui-notion` restyle; fixed by matching `data-*` markers (`data-availability`, `data-available-from`, `data-flag`, `data-nav`) added to `_pool_results.html` and `base.html` (Hoang, Dec 5; CLAUDE.md rule added) |
| AC-05-17 | pass | Human check H-05-006-1, Hoang, Sat Dec 5, 2026: steps 1–6 OK (Fixed later line after a reload; B-08); confirmed at PROOF approval: TopDev's review row fixed in the browser, polled to imported, "Fixed later: 1" |
| AC-05-18 | pass | FIX-03 (Dec 5): `test_fix_phone_the_app_cannot_read_is_422_and_nothing_is_written` [`09012333210`, `0162 345 6789`]: `422`, message, value once (in the input), no event, not in the access log, nothing written; `test_fix_with_an_international_or_landline_phone_is_accepted_and_imported` [`+1 415 …`, `+49 30 …`, 10-digit VN mobile, VN landline]: `200`, imported with E.164; `test_identity_phone_numbers_other_countries_and_landlines`. **Mutation:** form phone check removed → both `422` cases fail; restored from a copy → green |
