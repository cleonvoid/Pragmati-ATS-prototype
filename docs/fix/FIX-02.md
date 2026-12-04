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
- `app/core/outbox.py` `lock()`: wait for the row lock (plain `for update`, no `skip locked`). Whoever holds it at that point
  is either a rival claim query (it lets go in a moment) or a worker that already took the row for real. When the wait ends the
  `status = 'pending'` condition is checked again, so a row that was finished meanwhile still returns False and is skipped.
- The claim query keeps `skip locked`: that is the queue pop, and it must never wait. Two workers can still never both
  claim the same due row, and a row being worked cannot be claimed again (its work transaction holds the lock).
- Not a decision on retries: no attempt is returned, none is needed once the lock waits.

## Tests (`tests/test_shared_pool_import.py`), failing before the fix
- `test_outbox_row_whose_lock_a_rival_claim_holds_for_a_moment_is_still_handled`: a second connection holds the claimed row's lock
  for 0.3 s when the worker asks for it. The handler must run once and the row end `done` with `attempts = 1`.
- `test_outbox_row_still_being_worked_after_its_backoff_is_not_claimed_by_another_worker` (a guard, passes before and after): a job
  that runs 1.5 s is due again after 1 s; a second worker polling at 1.2 s must claim nothing.
- The existing `test_two_workers_process_each_job_once` stays as it is; it is the real-concurrency check.

## Result (Dec 4)
- Before the fix:
  - `test_outbox_row_whose_lock_a_rival_claim_holds...` failed every time: `AssertionError: the claimed row was skipped: the job never ran`, `assert [] == ['c1999dda-...']`.
  - 50 solo runs of `test_two_workers_process_each_job_once`: 1 failed (run 43): `sum(handled) == 5` passed, 4 handlers ran, 4 "done" log lines, one claimed job never ran.
  - A 300-iteration stress of that scenario (a script in the scratchpad, not committed): 0 jobs run twice, 13 jobs never run; in all 13 `outbox.lock()` returned False and the row was left `pending`, `attempts = 1`.
  - Plain Postgres check of the cause: with the rival's transaction open, `select ... for update skip locked` on the row returned nothing; after it ended, the row.
- After: the new test passes; the same stress shows 0 / 0 / 0 (0 double runs, 0 never run, `lock()` never False); 50 solo runs of the AC-01-08 test: 0 failed.
  Whole suite (twice): 21 failed, the same 21 not-yet-built web tests (`test_shared_pool_web.py`, cards 009 to 011 and the all-pages pod-name guard); nothing else fails.
- Not changed: the claim query keeps `skip locked` (it is the queue pop and must not wait). `test_two_workers_process_each_job_once` was not touched.
  The earlier "one-off flake" I reported after C-01-008 was this bug: not test timing, and not a double claim.
