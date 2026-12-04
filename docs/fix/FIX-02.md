# FIX-02: a claimed outbox row can be skipped, with an attempt used and the job not run

**Status:** done  <!-- todo → doing → done -->
**Found:** Dec 4, by `test_two_workers_process_each_job_once` (AC-01-08), which failed once in a full run and once in 50 solo runs. **Breaks:** CLAUDE.md Rules, "Idempotency everywhere" and "Outbox retries" (3 attempts in total, each one a real try).

## Steps to reproduce
1. Queue 5 `import.parse` rows and run two workers on them at the same time (the AC-01-08 test; it fails about 2 times in 100, and 13 times in 300 in a stress loop).
2. One worker prints no "done" line for one of its claimed rows. `run_once` still counts the row as handled.
3. Afterwards that row is `pending` with `attempts = 1` and no `last_error`: it was claimed, not run, and is not due again for 1 s.
   It should have been run once, straight away, and ended `done` with `attempts = 1`.
(No job ever ran twice: 0 in 300. It is not a double claim.)

## Cause
The claim step is `update ... where id = (select id ... for update skip locked)`. When worker B's claim query starts while a
row is still due and worker A claims that row (and commits) before B reaches it, B finds the row changed, rejects it as no
longer due, and **keeps the row locked until B's transaction ends**. Checked on plain Postgres: while B's transaction was
open, `select ... for update skip locked` on the row returned nothing; after it ended, it returned the row.
A's next step, `outbox.lock()`, also used `skip locked`, so in that moment it read "locked" as "another worker is already
working this row" and returned False. `process_one` then returned without running the handler, with the attempt already
counted. The row waits for its backoff (1 s) and a pass that is about to go idle never sees it. Three such misses in a
row would mark a row `dead` without its handler ever running.

## Fix
First pass (commit `4e45b3c`): `outbox.lock()` waits for the row lock instead of skipping a locked row.
Hoang approved it with two guards (Dec 4), which changed how an attempt is counted:
- **A lock wait has a limit: `LOCK_TIMEOUT = 2 s`.** On a timeout the worker leaves the row `pending` for a later pass. That is not a failure:
  no `last_error`, nothing recorded. (`outbox.LockBusy`; the timeout is local to the transaction and the old value is put back.)
- **An attempt counts only when the handler actually runs.** A lock miss or timeout never increases `attempts`.
  Before, the claim added 1 and committed before the lock, so a miss had already counted a try and the row could not be fixed
  while the rival held it. Now:
  1. `claim` is a lease only: the next try time moves out (1 s, 2 s); `attempts` is untouched.
  2. `begin_attempt` (new): one `UPDATE ... attempts + 1 where status = 'pending'`, in a short transaction committed before the
     handler starts. The UPDATE takes the row lock, so a timeout counts nothing. It is also what absorbs the original race.
  3. `start` hook (job reads `running`), then the work transaction with `lock()` (same timeout).
  4. If the work lock times out, or the row was finished first, `release_attempt` gives the try back (`give_back_attempt` in `worker.py`).
- A worker that dies mid-job has still used a try (the count is committed before the handler), so a job that kills its worker
  still ends `dead` after 3.
- The claim query keeps `skip locked` (the queue pop; it must never wait).

## Known limit
`release_attempt` takes the row lock too, with the same 2 s timeout. If a rival still holds the row 2 s after the work lock timed
out (it has held it more than 4 s in all), the try stays counted and the worker logs "could not be given back". In practice only a
rival that is really working the row can hold it that long; the claim lease keeps a second worker off it for the first 1 s only,
so this needs a worker stalled for over a second between its claim and its count.

## Tests (`tests/test_shared_pool_import.py`), failing before the fix
- `test_outbox_row_whose_lock_a_rival_claim_holds_for_a_moment_is_still_handled`: a rival holds the row 0.3 s when the worker asks
  for it. The handler runs once; the row ends `done` with `attempts = 1`.
- `test_outbox_lock_timeout_at_the_count_step_leaves_the_row_pending_and_uses_no_attempt`: a rival holds the row 3 s. The worker
  gives up after about 2 s while the rival still has it; `pending`, `attempts = 0`, `last_error` empty. A later pass runs the job once.
- `test_outbox_lock_timeout_at_the_work_lock_gives_the_attempt_back`: same, at the work lock: the try was counted, then given back.
- `test_outbox_row_finished_by_someone_else_before_the_count_uses_no_attempt`: no count for a row that is no longer pending.
- `test_outbox_row_still_being_worked_after_its_backoff_is_not_claimed_by_another_worker` (a guard; passes before and after).
- Changed on purpose: `test_outbox_row_claimed_after_a_crash_on_its_last_try_goes_dead_without_running` expected `attempts = 4`; it now
  expects 3. The handler never ran for that claim, so under the new rule nothing is counted for it.
- `test_two_workers_process_each_job_once` is untouched; it is the real-concurrency check.

## Evidence you can rerun
`docker compose exec app python scripts/stress_outbox.py 300` (test database only). It counts double runs, jobs that never ran,
work locks that said "not pending", rows finished with `attempts` other than 1, and rows not `done`. All five must be 0.
Mutation checks (done by editing, then restoring from a copy): putting the old skip-locked behaviour into the count step gives
`a_job_never_ran = 13` of 300; with no timeout, or with no give-back, the two timeout tests fail.

## Result (Dec 4)
- Before the first fix:
  - `test_outbox_row_whose_lock_a_rival_claim_holds...` failed every time: `AssertionError: the claimed row was skipped: the job never ran`.
  - 50 solo runs of `test_two_workers_process_each_job_once`: 1 failed (run 43): `sum(handled) == 5` passed, 4 handlers ran, one claimed job never ran.
  - The 300-iteration stress: 0 jobs run twice, 13 never run; in all 13 `outbox.lock()` returned False and the row was left `pending`, `attempts = 1`.
  - Plain Postgres check of the cause: with the rival's transaction open, `select ... for update skip locked` on the row returned nothing; after it ended, the row.
- Before the guards: the two timeout tests failed (the worker waited out the rival and ran the handler; `begin_attempt` did not exist).
- After:
  - `scripts/stress_outbox.py 300`: all five counts 0.
  - 50 solo runs of the AC-01-08 test: 0 failed.
  - Whole suite, twice: 21 failed, the same not-yet-built web tests (`test_shared_pool_web.py`, cards 009 to 011 and the all-pages pod-name guard); no other failures.
- Not changed: the claim query's `skip locked`; the `retry`, `two_workers` and `dead after three` tests. The earlier "one-off flake" in C-01-008 was this bug.
