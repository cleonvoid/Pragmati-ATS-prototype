# SPEC-23: The database refuses new rows on an erased candidate

**Status:** Parked (Phase 2 draft, not approved; Hoang Dec 14: freeze day, 12 triggers on every write path too risky today)
**Intent:** INTENT-23 (fast lane: approved together)

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-23-01 | Every table with a foreign key to `candidates` has a `before insert or update of candidate_id` trigger that, when `candidate_id` is not null, reads the candidate `for key share` as the calling role and refuses the row if no live (`erased_at is null`), visible candidate is found. The 12 tables: `candidate_sources`, `pod_notes`, `submittals`, `hires`, `import_rows`, `shortlist_items`, `screening_results`, `screening_disagreements`, `interviews`, `offers`, `submittal_acknowledgements`, `screening_advances` | OUT-23-01 |
| FR-23-02 | The refusal is SQLSTATE `23503` (foreign_key_violation) with a fixed message that names no value (no id, no name) | OUT-23-01 |
| FR-23-03 | A web request refused this way answers `404` (as for a missing candidate), never `500`; nothing it wrote in that transaction is kept | OUT-23-01 |
| FR-23-04 | A test fails if a table gains a foreign key to `candidates` without the trigger | OUT-23-01 |

## Data
Migration `043_erased_candidate_guard.sql`: one function `refuse_erased_candidate()` (plpgsql, **invoker** rights so RLS's worker-system rule still applies, `set search_path = public, pg_temp`) and one trigger per table. No table, column, grant or policy changes. RLS unchanged. While unproven: `MIGRATIONS_MAX=042` in `docker-compose.yml` (database rules).

## Flows
1. Happy path: a recruiter adds a shortlist item on a live candidate → the trigger's key-share lock is granted at once (the FK takes the same lock anyway) → the row is inserted.
2. Race: an erasure holds the candidate `for update`, not yet committed → an insert naming that candidate blocks in the trigger → the erasure commits → READ COMMITTED re-reads the row, now `erased_at` set and hidden → the trigger raises 23503 → the transaction rolls back → 404.
3. After: an insert naming an already-erased candidate fails at once, same error.

## API contract
No new endpoint. Existing endpoints that insert a child row may answer `404` in the race above instead of `2xx`.

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input (null `candidate_id`: pod-level note, unmatched import row) | now | Trigger lets it through |
| Duplicates | n/a | Unique constraints unchanged |
| Two people at once (insert vs erasure) | now | The insert waits on the erasure and is refused (FR-23-01) |
| Insert by a role that can't see the candidate (recruiter on `exec_band_L9`) | now | Refused like an erased one (stricter than the FK; no path does this today) |
| Worker inserts/updates (import, placement) | now | Invoker rights: worker-system still sees every tier |
| Seed, migrations, superuser test fixtures | now | Superuser bypasses RLS: the explicit `erased_at is null` still refuses an erased one; the owner role (FORCE RLS) needs a tenant set: the PLAN checks the seed's role |
| Failure and retry (worker job refused) | now | The job's normal retry path; the candidate is gone, so it ends `dead` (no personal data in the error) |
| Permissions | now | No grant changes; the key-share lock needs `update` on a candidates column, which app and worker hold (they call `lock_for_update`) |
| Money / time | n/a | |

## Security
No new access. The error message is fixed text, so a refusal can't leak a value into logs (B-83 already drops statements from the db log). Lock order unchanged: the trigger takes the candidate key-share lock that the FK check already takes, in the same statement.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-23-01 | For each of the six tables B-81 names, a race test: a real erasure paused before commit, the insert shown waiting on it (`pg_blocking_pids`), erasure commits, the insert fails with 23503 and the table has 0 rows for the candidate | FR-23-01, 02 |
| AC-23-02 | An insert on an already-erased candidate fails with 23503 on all 12 tables (as the app or worker role); a live candidate inserts fine | FR-23-01 |
| AC-23-03 | The 23503 message contains no uuid and no seeded value | FR-23-02 |
| AC-23-04 | Over HTTP, adding an erased candidate to a shortlist answers 404, not 500, and writes nothing | FR-23-03 |
| AC-23-05 | A catalog test lists every FK to `candidates` and fails on one without the trigger (shown failing on a planted table) | FR-23-04 |
| AC-23-06 | `tests/test_lock_order.py`, the erasure and FIX-14 tests and the full suite pass; every proof 0 FAIL | FR-23-01 |
