# FIX-12: an erased candidate's CV quotes stay in `scoring_cache`

**Status:** doing (fix built Dec 13, waits for Hoang's OK to commit)
**Found:** Dec 13, 2026, by the Gemini codebase review (C-1), reproduced here. **Breaks:** SPEC-14 (erasure removes the person's personal data) and CLAUDE.md "no personal data … stored after erasure"; row 15 (`scoring_cache` is erased with the candidate).
**Branch:** `fix/12-erased-scoring-cache` from `full-app`. **Model:** opus (personal data, erasure, concurrency).

## Steps to reproduce
1. A worker claims a screening result and calls the model (no transaction open).
2. Meanwhile the claim goes stale, another worker finishes the row, and an erasure (which refuses only `pending` or `running` rows) deletes the result row and the candidate's cache.
3. The first worker's final transaction: `store_result` updates 0 rows (`stored = False`), then inserts the answer into `scoring_cache` anyway. Its `result` holds the CV quotes of the erased person.

## Cause
`screening.score()`, transaction 3: `if cacheable:` runs the cache insert whether or not the result row was stored. `scoring_cache.candidate_id` has no foreign key, so nothing refuses it.

## Fix
- `app/core/screening.py`: `if stored and cacheable:`. The settle of the reservation after it is unchanged (the call was billed either way). Cost of the one-line rule: a billed answer whose row moved on (halted, finished elsewhere) is not cached; a rerun calls the model again, and the finishing worker has cached its own.

## Tests (`tests/test_fix12_erased_cache.py`), failing before the fix
- `erasure_during_the_model_call_leaves_nothing_in_scoring_cache`: the scorer's `send` marks the row finished (the second worker) and erases the candidate after the answer; afterwards `scoring_cache` has no row for the candidate.

## Result
- Before the fix: 1 failed (`assert 1 == 0`: one cache row for the erased candidate).
- After: the FIX-12 test passes; with the screening worker, runs, retry, FIX-05 and erasure files: `91 passed` (0 failed).
- Skipped by the test-run rule: the full suite (no migration, grant, masking, erasure or lock code changed) and the proofs (no template or CSS).
- Not changed: the other race in the review's H-4 (a note or run inserted onto an erased candidate) is its own fix; nothing else in `score()`.
