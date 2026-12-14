# FIX-21: two lock-order gaps that could deadlock (a halted run, an offer or interview beside a run)

**Status:** done (Dec 14; Hoang asked for all remaining fixes in one run, records checked on his return)
**Found:** Dec 13, 2026, by the Gemini codebase review (H-3), reproduced here with 2 tests (one a real `DeadlockDetected`). **Breaks:** CLAUDE.md "lock rows in one order: requisition → … → screening result → scoring reservation → scoring ledger → screening run → interview".
**Branch:** `fix/21-lock-order-gaps` (commit on top of FIX-20, see the run notes). **Model:** opus (locks, concurrency). No migration.

## Steps to reproduce
1. A live call answers 401/402 (`provider_auth`/`provider_credit`): `_call_failed` → `_halt` updated `screening_runs` (rank 14, not reported to `note_locks`), then released the reservation and the ledger (12, 13).
2. A recruiter drafts an offer on a requisition while a run starts on it: the offer locks the candidate (8), the run locks the requisition (0) and waits for the candidate, the offer's insert needs a key-share lock on the requisition: `DeadlockDetected … while locking tuple … in relation "candidates"`. `interviews.create_interview` had the same shape.

## Cause
1. `_halt` ran before the reservation was closed and didn't report the run lock. 2. A foreign key's key-share lock on the requisition was not counted in the order.

## Fix
- `app/core/screening.py`: `_halt(…, between=…)` closes the reservation (and ledger) after the results and before the run row, and reports the run to `note_locks`; `_call_failed` passes it.
- `app/core/offers.py` `create`: `lock_for_update(candidate_id=…, requisition_id=…)` (requisition first). `app/core/interviews.py` `create_interview`: the requisition is locked before the shortlist and the candidate.
- `.claude/rules/core.md`: a foreign key's key-share lock counts in the order.

## Tests (`tests/test_fix21_lock_order_gaps.py`), failing before the fix
- `a_halt_closes_the_reservation_before_it_updates_the_run` (records the worker's statements); `an_offer_and_a_run_on_the_same_requisition_do_not_deadlock` (the offer is paused holding its locks, the run is shown waiting on it with `pg_blocking_pids`, then both must finish).

## Result
- Before the fix: the halt's run update came at statement 2, the reservation at 7; the race: `DeadlockDetected` in the run's transaction.
- After: 2 passed; with lock order, screening worker, offers, interviews, FIX-20 and FIX-14: 56 passed. Full suite: `2364 passed, 12 skipped` (0 failed).
- Not changed: `locks.py` keeps `FOR UPDATE` (the review's other option, `FOR NO KEY UPDATE` everywhere, would change every path's waits, including the erasure's).
