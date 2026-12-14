# FIX-15: the retention sweep erases a candidate whose only recent activity is a decision, a scorecard or a sign-off

**Status:** done (Hoang's OK, Dec 14)
**Found:** Dec 13, 2026, by the Gemini codebase review (H-5), reproduced here with 8 tests. **Breaks:** SPEC-14 FR-14-10/11 (erase only after 365/730 days with no activity).
**Branch:** `fix/15-retention-activity` from `full-app`. **Model:** opus (erasure, grants, migration). Migration 041: `MIGRATIONS_MAX: "038"` stays (its comment now names 041 too), so 039–041 run only on the test DB until the proof deletes the line.

## Steps to reproduce (tests/test_fix15_retention_activity.py)
1. A candidate whose own rows and every parent row (shortlist item, interview, offer, screening result) are 400 days old, no consent.
2. One row 10 days old in one of: `shortlist_decisions`, `interview_scorecards`, `interview_client_feedback`, `interview_slots`, `offer_decisions`, `screening_disagreements`, `submittal_acknowledgements`, `screening_advances`.
3. The sweep erases the candidate. Should: keep them (activity 10 days ago).

## Cause
`candidates_last_activity()` (020, then 032) reads only some tables. These eight rows are written without touching their parent's timestamps, so the function never sees them.

## Fix
- `db/migrations/041_fix15_retention_activity.sql`: the same function with the eight sources; the eraser gets `select (tenant_id, offer_id, decided_at)` on `offer_decisions` and a select-only `eraser_tenant` policy (the sweep sets no pod, so the pod policy showed it nothing).
- `tests/test_eraser_role.py`: the eraser's exact grants include that one.
- `docker-compose.yml`: the ceiling comment names FIX-15 and 041. SPEC-14 FR-14-11 and HOW-TO 3.14 list the new sources.

## Tests (`tests/test_fix15_retention_activity.py`), failing before the fix
Triggers off while the rows are planted (`session_replication_role = replica`), so only the function decides.
- `recent_activity_keeps_an_old_candidate` (8 cases, one per table); `parents_alone_leave_the_candidate_due` (the control: passes before and after).

## Result
- Before the fix: 8 failed (`assert 1 == 0`: the sweep erased the candidate), the control passed.
- After: 9 passed; eraser role, retention, FIX-06, erasure, migration checksum and ceiling, tenant guard: 215 passed + the eraser-role grant update (13 passed). Full suite: `2285 passed, 12 skipped` (0 failed).
- Not changed: `offer_versions.created_at` (a revise also sets `offers.updated_at`, not checked by a test); the review's other option (a trigger-kept `candidates.last_activity_at` column).

## Proof (Dec 14, after FIX-21)
- `MIGRATIONS_MAX` deleted from `docker-compose.yml`: app and worker log `migrations: ceiling none, applied up to 042`; init applied 039, 040, 041, 042 to the demo DB.
- `scripts/run_proofs.sh` (proof mode, logs in `docs/proof-logs/2026-12-14/`): every proof `0 FAIL` (01 61, 02 63, 03 129, 05 27, 06 37, 07 78, 08 78, 09 144, 10 113, 11 48, 12 41, 13 39, 14 62, 15 90, 17 30, 18 30, 19 24, 21 24, 16 63, 20 49, 22 20, deploy 58 PASS lines).
- `tests/scan_logs.py` over app and worker: 0 found. Over every service: 1 found, in the db service's own error log (B-83).
