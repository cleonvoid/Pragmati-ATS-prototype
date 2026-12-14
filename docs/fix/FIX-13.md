# FIX-13: three database gates open to the app role (import job delete, accept without send, version swap on a sent offer)

**Status:** doing (fix built Dec 13; waits for Hoang's OK to commit)
**Found:** Dec 13, 2026, by the Gemini codebase review (H-2), reproduced here with 4 tests. **Breaks:** CLAUDE.md "isolation is enforced in the database" and ROADMAP-03 row 12 ("an out-of-band offer can't be sent without both sign-offs"); 018 ("only the eraser deletes personal rows").
**Branch:** `fix/13-import-jobs-delete` from `full-app`. **Model:** opus (grants, triggers, migration). Merge FIX-11 first: both have a migration, 039 and 040, and the same `MIGRATIONS_MAX` line.

## Steps to reproduce (as the app or worker DB role, in SQL: no screen does this today)
1. `delete from import_jobs`: allowed. Its `import_rows` (HR-held ones too) go with it by `on delete cascade`; 018 had revoked the direct delete on `import_rows` only.
2. `update offers set status = 'accepted', hire_id = …` on a `pending_approval` offer: allowed.
3. On a `sent` offer, insert an unapproved version 2, then `update offers set current_version_no = 2`: allowed. The send gate fired only on a change of `status`.

## Cause
1. 003 granted `delete` on `import_jobs`, and 018 forgot the parent table. No code deletes an import job.
2. and 3. The approval trigger runs `before update of status` and returns when the new status is not `sent` or the old one already was; no rule said where `accepted` may come from.

## Fix
- `db/migrations/040_fix13_db_gates.sql`: revoke `delete` on `import_jobs` from `pragmati_app` and `pragmati_worker`; the send gate also fires on `current_version_no` and checks the new version when the offer stays `sent` (`revise` changes the status in the same statement, so it is untouched); `accepted` only from `sent`.
- `docker-compose.yml`: `MIGRATIONS_MAX: "038"` (the same line as FIX-11's, one comment for both), so 039 and 040 run only on the test DB until their proofs.

## Tests (`tests/test_fix13_db_gates.py`), failing before the fix
- `import_jobs_cannot_be_deleted_by_app_or_worker` (2 cases), `an_offer_cannot_be_accepted_without_being_sent`, `a_sent_offer_keeps_its_approved_version`.

## Result
- Before the fix (migration moved away, stack rebuilt): 4 failed, each `DID NOT RAISE` for its own reason. (My first version of the third test failed for the wrong reason: the persona settings are per transaction and ran out after a commit; fixed and re-proven.)
- After: 4 passed; offers, offer audit, migration checksum and ceiling files: 29 passed. Full suite: `1 failed, 2269 passed, 12 skipped`; the one failure was `test_shared_pool_import.py::test_migration_new_tables_have_forced_rls_and_the_right_grants`, which pinned the old `delete` grant on `import_jobs`. Updated to the new grant (a legitimate change), and that file plus FIX-13's tests re-run: `96 passed` (0 failed). The suite was not rerun in full after that one-line test change.
- Not changed: the review's other items in H-2 and its `REVOKE DELETE` on `hires`, `submittals`, `outbox`, `branches` (not checked here: code may delete from them); a full transition table for the app role on `offers` (`approved` is set by core code, not a database gate today).

## Proof (Dec 14, after FIX-21)
- `MIGRATIONS_MAX` deleted from `docker-compose.yml`: app and worker log `migrations: ceiling none, applied up to 042`; init applied 039, 040, 041, 042 to the demo DB.
- `scripts/run_proofs.sh` (proof mode, logs in `docs/proof-logs/2026-12-14/`): every proof `0 FAIL` (01 61, 02 63, 03 129, 05 27, 06 37, 07 78, 08 78, 09 144, 10 113, 11 48, 12 41, 13 39, 14 62, 15 90, 17 30, 18 30, 19 24, 21 24, 16 63, 20 49, 22 20, deploy 58 PASS lines).
- `tests/scan_logs.py` over app and worker: 0 found. Over every service: 1 found, in the db service's own error log (B-83).
