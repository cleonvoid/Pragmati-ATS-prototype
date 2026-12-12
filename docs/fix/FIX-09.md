# FIX-09: a late failure kills a finished outbox row; erasure locks the screening run after the interview; a stale import re-creates an erased person

**Status:** done (Hoang OK, Dec 12)
**Found:** Dec 12, 2026, by `/code-review high` on `full-app` (findings 2 and 5); item 3: a side-agent heads-up on FIX-08's 15-minute rule, Dec 12. **Breaks:** see each item.
**Branch:** `fix/09-outbox-erasure-locks` from `full-app`. **Model:** opus (outbox, locks, erasure, a migration).

## Steps to reproduce (each is a test in `tests/test_fix09_outbox_erasure_locks.py`)
2. **`record_failure` moves a final row.** Two workers: A's try on attempt 3 fails after B marked the row `done`. `record_failure` updated the row whatever its status, so it became `dead` and `on_dead` ran (screening or postings would mark finished work failed). FIX-07 guarded `hold()` and `finish()` but not this one. *Breaks:* "the worker is safe to run twice".
5. **Erasure locks backwards.** `_erase` locked the candidate's interviews (rank 14), then its plain `update screening_runs …` locked the runs (rank 13), unreported to `note_locks`. *Breaks:* CLAUDE.md "Lock rows in one order: … screening run → interview".

3. **A stale import comes back after erasure.** FIX-08 lets erasure go past an import `running` for over 15 minutes. A worker that comes back later (a laptop asleep, a failed deploy) still retries that job, reads the file and creates the erased person again. *Breaks:* SPEC-14 FR-14-05's reason for the refusal ("the worker would create them again").

## Cause
2. FIX-07 added the status guard to `hold()` and `finish()` only. 5. The runs update came in with row 15 and the interview locks with row 11; nobody placed the run lock in the order. 3. FIX-08 stopped the block but left the job claimable.

## Fix
- `app/core/outbox.py` `record_failure`: `where … and status in ('pending', 'held')`; no row → `'skipped'`.
- `app/worker.py` `fail`: `on_dead` runs only on `'dead'` (as before); a skipped failure logs "failed, already finished elsewhere".
- `app/core/erasure.py`: after the screening results (10), the runs that list the candidate are reported (`note_locks(("screening run", id))`) and locked `for update` in id order, before the interviews (14). The eraser already has `update` on `screening_runs` columns, so no grant changes.
- `.claude/rules/core.md`: the erasure lock list names the runs (13) and the stale import jobs.
- Lock rank (Hoang, Dec 12): `import job` is a named rank in `app/core/locks.py` `RANKS` (6, after the outbox row and job posting, before the import rows); the later ranks move up one (import row 7 … interview 15). `import.parse` and erasure report it with `note_locks`. CLAUDE.md's lock-order line, `.claude/rules/core.md` and the rank numbers in comments updated. Tests: `import_job_rank_sits_between_the_outbox_and_the_import_rows`, `locking_an_import_job_out_of_order_raises` ×2 (after an import row, after a candidate).
- Backlog: B-60 (re-import after erasure: a salted hash of erased contacts); named in KL-14-01 as the planned fix.
- 3 (Hoang, Dec 12): `app/core/erasure.py` locks the tenant's import jobs `running` over `IMPORT_STALE_MINUTES` (`for update`, id order) before the import rows and the candidate (the worker's order: outbox → job → rows → candidate; Postgres re-checks the WHERE once the lock is ours, so a job resumed meanwhile is not taken and the refusal sees it). If the erasure goes ahead (no refusal), they become `cancelled` / `cancelled_by_erasure`, file dropped, in the same transaction. `unified_import.run_job` reads the job under its lock and runs only `queued` or `running`: a cancelled job returns, and its outbox row is closed as `done` (`start()` and `on_dead` already touch only `queued`/`running`). Migration `035`: `cancelled` in the status check; the eraser gets `update (status, error_code, file_bytes, finished_at)` (`tests/test_eraser_role.py`). `_job_row.html` shows the code; `job.html` says the file was not read and a re-upload re-creates everyone (`data-job-cancelled`). SPEC-01 statuses, SPEC-14 FR-14-05 and KL-14-01, HOW-TO 3.14.

## Tests (`tests/test_fix09_outbox_erasure_locks.py`), failing before the fix
- `record_failure_leaves_a_final_row_alone` ×2 (`done`, `dead`): returns `skipped`, status and `last_error` unchanged.
- `a_late_failure_on_a_done_row_runs_no_on_dead`: `worker.fail` on a `done` row at attempt 3: no `on_dead`, still `done`.
- `erasure_locks_screening_runs_before_interviews`: a candidate in a screening run with an interview; the run is reported to `note_locks` before the interview.
- 3, `tests/test_fix09_stale_import_cancel.py`: `erasure_past_a_stale_import_cancels_it_and_the_worker_never_recreates_the_person` (stuck 20 min, erase → 200, worker back: job `cancelled`, outbox `done`, nobody with that email, erase again → 404); `a_refused_erasure_cancels_nothing` (guard); `race_the_worker_resumes_first_erasure_waits_then_refuses` and `race_erasure_first_the_worker_waits_then_ends_the_job` (each shows the wait with `pg_blocking_pids`; exactly one wins, never a re-created person). Under 15 minutes still blocks: `test_fix08_a_running_import_blocks_erasure_only_for_15_minutes[1-True]`.

## Result
- Before the fix: 4 failed (`'dead' == 'skipped'` ×2, `on_dead` called `[{}]`, erasure reported `['candidate', 'interview']`). Item 3: 3 failed (no cancel in the erasure's transaction; the erasure never waited on the job row; erasure first, the worker re-ran the job to `done`), the guard passed.
- After items 2 and 5: full suite `2116 passed, 13 skipped` (0 failed); all 17 proofs and deploy 0 FAIL. After item 3: the four tests pass (the two races 5 runs in a row each); full suite `2121 passed, 12 skipped` (0 failed); PROOF-01, 05 and 14 ALL PASS (14: 62 PASS / 0 FAIL). Templates changed: every proof runs again before the merge. With the named rank: full suite `2124 passed, 12 skipped` (0 failed); all proofs 0 FAIL except PROOF-11 44/3 once: its C1 is "the first standard Carbon Bank candidate by id", ids are random per reset, and that run's C1 had a seeded hire, so erasure answered `409 hire_exists` (correct). Reproduced on the test DB (same query, one reset → `hire_exists`, the next → 200). Rerun twice with a C1 without a hire: 47 PASS / 0 FAIL each. Not changed here: the proof's C1 query (reported to Hoang).
- Not changed: finding 3 (the lease is shorter than a screening call) is its own fix, test first.
