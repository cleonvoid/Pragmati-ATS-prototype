# FIX-11: a pod note on an exec_band_L9 candidate shows to a recruiter on the home page

**Status:** doing (fix built Dec 13, waits for Hoang's OK to commit)
**Found:** Dec 13, 2026, by the Gemini codebase review (H-1), then reproduced here with two tests. **Breaks:** CLAUDE.md "isolation is enforced in the database"; "hires and notes are pod-private"; the `exec_band_L9` tier hidden from recruiters (row 08).
**Branch:** `fix/11-exec-tier-notes` from `full-app`. **Model:** opus (RLS, a migration).

## Steps to reproduce
1. Carbon Bank · HR exec opens the `exec_band_L9` candidate and adds a pod note.
2. Carbon Bank · Recruiter (same pod, `cb-ta`) opens `/`.
3. The note's text is on the page ("Your pod's notes"). Expected: a note on a candidate the viewer cannot see is invisible.

## Cause
`pod_notes` has one policy, `tenant_and_pod` (tenant and pod only). The HR exec and the recruiter share pod `cb-ta`, and `home()` reads `pod_notes` with no join to `candidates`. `candidate_sources` already has `tenant_and_candidate_visible`; `pod_notes` never got the same check.

## Fix
- New migration `039_fix11_pod_notes_visibility.sql`: the `pod_notes` policy also requires `candidate_id is null or exists (select 1 from candidates c where c.id = candidate_id)` (the predicate of `candidate_sources`; the null case keeps the seeded demo notes, which have no candidate). The eraser policy is separate and untouched.
- The other readers of `pod_notes` (profile, `candidates_last_activity()`, erasure) are covered by the full suite below.
- Same predicate for the other tables the review lists (offers, interviews, their children, submittals): not in this fix. They are proven one by one in B-79 first.
- `docker-compose.yml` sets `MIGRATIONS_MAX: "038"`, so 039 runs only on the test DB until the fix is proven; deleting that line is the last step before the merge.

## Tests (`tests/test_fix11_exec_tier_notes.py`), failing before the fix
- `recruiter_home_does_not_show_the_hr_execs_note_on_an_exec_candidate`: HTTP, as the two personas.
- `pod_notes_of_a_hidden_candidate_are_zero_rows_for_the_recruiter_role`: the same at the database, with a control that the candidate itself is hidden.

## Result
- Before the fix (Dec 13): 2 failed, 0 passed. The second one: `assert 1 == 0` (the recruiter role reads the note).
- After: the two FIX-11 tests pass (2 passed). Full suite (migration + RLS): `2268 passed, 12 skipped` (0 failed).
- Not changed: the other tables in the review's H-1 (see B-79).

## Proof (Dec 14, after FIX-21)
- `MIGRATIONS_MAX` deleted from `docker-compose.yml`: app and worker log `migrations: ceiling none, applied up to 042`; init applied 039, 040, 041, 042 to the demo DB.
- `scripts/run_proofs.sh` (proof mode, logs in `docs/proof-logs/2026-12-14/`): every proof `0 FAIL` (01 61, 02 63, 03 129, 05 27, 06 37, 07 78, 08 78, 09 144, 10 113, 11 48, 12 41, 13 39, 14 62, 15 90, 17 30, 18 30, 19 24, 21 24, 16 63, 20 49, 22 20, deploy 58 PASS lines).
- `tests/scan_logs.py` over app and worker: 0 found. Over every service: 1 found, in the db service's own error log (B-83).
