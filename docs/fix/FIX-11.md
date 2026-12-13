# FIX-11: a pod note on an exec_band_L9 candidate shows to a recruiter on the home page

**Status:** todo (failing tests written Dec 13; fix waits for Hoang's OK)
**Found:** Dec 13, 2026, by the Gemini codebase review (H-1), then reproduced here with two tests. **Breaks:** CLAUDE.md "isolation is enforced in the database"; "hires and notes are pod-private"; the `exec_band_L9` tier hidden from recruiters (row 08).
**Branch:** `fix/11-exec-tier-notes` from `full-app`. **Model:** opus (RLS, a migration).

## Steps to reproduce
1. Carbon Bank · HR exec opens the `exec_band_L9` candidate and adds a pod note.
2. Carbon Bank · Recruiter (same pod, `cb-ta`) opens `/`.
3. The note's text is on the page ("Your pod's notes"). Expected: a note on a candidate the viewer cannot see is invisible.

## Cause
`pod_notes` has one policy, `tenant_and_pod` (tenant and pod only). The HR exec and the recruiter share pod `cb-ta`, and `home()` reads `pod_notes` with no join to `candidates`. `candidate_sources` already has `tenant_and_candidate_visible`; `pod_notes` never got the same check.

## Fix (proposed, not built)
- New migration `039_fix11_pod_notes_visibility.sql`: the `pod_notes` policy also requires `exists (select 1 from candidates c where c.id = candidate_id)` (the same predicate as `candidate_sources`). The eraser policy is separate and untouched.
- Check the other readers of `pod_notes` (`pool.py` profile, `candidates_last_activity()`, the `impact` and erasure code) still see what they need under their own roles.
- Same predicate for the other tables the review lists (offers, interviews, their children, submittals): not in this fix. They are proven one by one in B-79 first.
- Runs only on the test DB (`MIGRATIONS_MAX`) until the proof, per the database rules.

## Tests (`tests/test_fix11_exec_tier_notes.py`), failing before the fix
- `recruiter_home_does_not_show_the_hr_execs_note_on_an_exec_candidate`: HTTP, as the two personas.
- `pod_notes_of_a_hidden_candidate_are_zero_rows_for_the_recruiter_role`: the same at the database, with a control that the candidate itself is hidden.

## Result
- Before the fix (Dec 13): 2 failed, 0 passed. The second one: `assert 1 == 0` (the recruiter role reads the note).
- After: to fill in.
- Not changed: the other tables in the review's H-1 (see B-79).
