# FIX-08: the retention sweep crashes while an import is in progress

**Status:** done (Hoang OK, Dec 12)
**Found:** Dec 12, 2026, by `/code-review high` on `full-app` (finding 1), confirmed in the code. **Breaks:** SPEC-14 FR-14-10..12 and FIX-05 ("one refusal or failure never stops the batch").
**Branch:** `fix/08-retention-import` from `full-app`. **Model:** opus (erasure, personal data).

## Steps to reproduce
1. A Silico board import is `queued` or `running`; at least one candidate is due for retention.
2. The sweep calls `erasure.erase`, which refuses with `import_in_progress` (FIX-06). `counts[_SKIPPED["import_in_progress"]]` raises `KeyError` inside the `except Refused` block, so the `except Exception` below never catches it: the worker logs `retention sweep failed (KeyError)`, every later candidate in every tenant is skipped, and no `retention_sweep` event is written.
3. Expected: the tenant's due candidates are counted as skipped (the import blocks the whole tenant by design, FIX-06), and the other tenant is swept as usual.

## Cause
FIX-06 added a fourth refusal code to erasure, but `_SKIPPED` in `app/core/retention.py` only had the first three.

## Fix
- `app/core/retention.py`: `import_in_progress → skipped_import`, a count in every tenant's result.
- `app/core/events.py`: `skipped_import` in the `retention_sweep` allowlist.
- `app/retention.py`: the CLI prints `import N`.
- `tests/test_retention.py`, `tests/test_fix05_review_findings.py`: the new key in the event key set and the CLI counts.
- Follow-up (Hoang, Dec 12): `app/core/erasure.py` `IMPORT_STALE_MINUTES = 15`: a `running` job blocks erasure only if it started in the last 15 minutes (`queued` always blocks); migration `034` grants the eraser `select (started_at)` on `import_jobs` (`tests/test_eraser_role.py`); SPEC-14 FR-14-05 and the edge-case table; HOW-TO 3.14.
- `docs/guide/HOW-TO.md`: the dry-run line and the event's counts name `skipped_import`.

## Tests (`tests/test_fix08_retention_import.py`), failing before the fix
- `test_fix08_sweep_during_an_import_skips_and_counts_and_carries_on`: a queued Silico import; both due Silico candidates are counted as `skipped_import` (none erased, none failed); the Carbon Bank candidate is erased; both tenants get a `retention_sweep` event.
- `test_fix08_cli_prints_the_import_count`.
- `test_fix08_a_running_import_blocks_erasure_only_for_15_minutes` ×2: started 16 min ago no longer blocks (failed before the follow-up: `Refused: import_in_progress`); 1 min ago still does. `test_fix08_a_queued_import_blocks_erasure_however_old` (guard, passes).
- `test_fix08_an_import_abandoned_mid_run_stops_blocking_erasure_within_seconds` (Hoang's question, passes on the current code): a worker died during `import.parse` on try 1 (the lease runs out, the retry finishes the job: `done`) or on try 3 (the next claim ends the row as `WorkerCrashed`, `on_dead` sets the job `failed`). Within 10 s, real sleeps, the erasure that was refused goes through. Mutation check: with `on_dead` changing no row, the try-3 case fails (`('running', None)`).

## Result
- Before the fix: `KeyError: 'import_in_progress'` at `app/core/retention.py:40`; the CLI printed no import count. 2 failed.
- After: `tests/test_fix08_retention_import.py` 4 passed; full suite `2108 passed, 12 skipped` (0 failed).
- Not changed: an import blocks erasure for the whole tenant (FIX-06, by design). The case where `on_dead` itself fails (the job stays `running`) is bounded by the follow-up: 15 minutes. A worker that comes back after those 15 minutes would still re-run the job and re-create a person erased meanwhile: FIX-09 item 3 cancels the job when the erasure goes ahead.

## Known limit
- **KL-FIX08-01: no worker running.** A queued import blocks erasure in its tenant until a worker runs, with no time bound (the job has not been read, so its file may still hold the person). The retention sweep runs in the worker, so it is not affected; only the Erase button and `DELETE /v1/candidates/{id}` answer `409 import_in_progress` until then. No change (Hoang, Dec 12).
