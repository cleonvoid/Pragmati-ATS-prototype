# FIX-14: a note or a screening run can land on a candidate an erasure is erasing

**Status:** done (Hoang's OK, Dec 14)
**Found:** Dec 13, 2026, by the Gemini codebase review (H-4), reproduced here with 3 race tests. **Breaks:** SPEC-14 (an erased person leaves no personal data: a note body can hold some) and CLAUDE.md "no personal data … refer to people by `candidate_id`"; a run must not score an erased person.
**Branch:** `fix/14-erased-child-rows` from `full-app`. **Model:** opus (erasure, locks, concurrency). No migration.

## Steps to reproduce (race; tests/test_fix14_erased_child_rows.py)
1. An erasure of candidate X holds X's row and has deleted X's notes, not yet committed.
2. A recruiter adds a note on X (or starts a screening run that selected X). Its statement reads X as not erased, then waits on the foreign-key check.
3. The erasure commits. The foreign-key check passes on the tombstone (erasure keeps the row, sets `erased_at`; FK checks ignore RLS), so the note (or the run's result row and outbox job) is kept on an erased person.
4. Should be: the note is refused (404, as for a missing candidate); the run leaves X out, or is refused `no_candidates` when nobody is left.

## Cause
`pool.add_note` and `screening.start_run` wrote child rows without locking the candidate. The erasure's `for update` on the candidate only made them wait at the FK check, which can't see `erased_at`.

## Fix
- `app/core/pool.py` `add_note`: `lock_for_update(candidate_id=…)` first; `None` (erased or hidden) → `False`, as today for a hidden one.
- `app/core/screening.py` `start_run`: after the requisition (rank 0), lock each planned candidate (rank 8, the plan's id order); an erased one is left out of the run; none left → `screening_refused` `no_candidates` and `Refused`.
- `app/web/screening.py` `_plan`: `start_run` inside the same `try`, so that refusal is a 422 like the others, its event committed.
- `app/core/locks.py` comment and `.claude/rules/core.md`: "the worker's screening path takes no candidate lock"; `start_run` and `add_note` do.

## Tests (`tests/test_fix14_erased_child_rows.py`), failing before the fix
Each pauses a real erasure just before it commits, shows the write waiting on it (`pg_blocking_pids`), lets it commit and checks the end state.
- `a_note_added_during_an_erasure_is_not_kept`, `a_run_started_during_an_erasure_leaves_the_erased_candidate_out`, `a_run_whose_every_candidate_was_erased_is_refused`.

## Result
- Before the fix: 3 failed, each for its own reason after waiting on the erasure: `add_note` returned `True` (note kept); the run listed both candidates; the run started instead of `no_candidates`.
- After: 3 passed. With lock order, erasure, FIX-09, FIX-11 and four screening files: `100 passed`. Full suite: `2276 passed, 12 skipped` (0 failed).
- Not changed: other child-row inserts that read a candidate without locking it (shortlist items, offers, interviews, submittal acknowledgements, screening advances and disagreements) may have the same window; not reproduced here. The review's alternative (a `before insert` trigger on every child table) would close them all in the database: a backlog candidate, not built.
