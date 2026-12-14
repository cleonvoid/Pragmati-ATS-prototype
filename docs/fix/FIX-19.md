# FIX-19: a billed overrun near the $9.99 ceiling made settle() fail

**Status:** done (Dec 14; Hoang asked for all remaining fixes in one run, records checked on his return)
**Found:** Dec 13, 2026, by the Gemini codebase review (C-4), reproduced here with 2 tests. **Breaks:** SPEC-15 FR-15-16 ("if actual > worst: the full actual is counted").
**Branch:** `fix/19-ledger-ceiling` (commit on top of FIX-18, see the run notes). **Model:** opus (money, migration). Migration 042: covered by the existing `MIGRATIONS_MAX: "038"` line (its comment now names 039-042).

## Steps to reproduce
1. Ledger at `spent 4.99`; reserve `0.01` (fits the $5 cap).
2. The provider bills `6.00` for that call; `settle()` adds it: `spent 10.99` breaks `check (spent_usd + reserved_usd <= 9.99)`, `CheckViolation`, the whole store rolls back.
3. Should: `spent 10.99` on the books, and no new hold fits.

## Cause
The ceiling was a row CHECK, so it refused the settle of money already spent, not only new holds.

## Fix
- `db/migrations/042_fix19_ledger_ceiling.sql`: the CHECK is replaced by a `before update` trigger that refuses only an update raising `reserved_usd` while `spent + reserved` would go above 9.99 (`check_violation`, as before). `reserve()` still checks both caps in its one conditional update.
- SPEC-15 FR-15-16 and the data line; `test_spend_ledger.py` docstring; `docker-compose.yml` ceiling comment.

## Tests (`tests/test_fix19_spend_overrun.py`), failing before the fix
- `an_overrun_near_the_ceiling_is_counted_in_full`; `a_hold_that_crosses_the_ceiling_is_still_refused_by_the_database` (failed before on its second half: a ledger already above 9.99 could not be written at all).

## Result
- Before the fix: 2 failed, `CheckViolation … scoring_ledger_absolute_ceiling`.
- After: 2 passed; with the spend ledger, migration checksum and ceiling, tenant guard: 149 passed. Full suite: `2358 passed, 12 skipped` (0 failed).
- Not changed: `llm_cost_overrun` already caps its `actual_usd` at 10 for the event's range.

## Proof (Dec 14, after FIX-21)
- `MIGRATIONS_MAX` deleted from `docker-compose.yml`: app and worker log `migrations: ceiling none, applied up to 042`; init applied 039, 040, 041, 042 to the demo DB.
- `scripts/run_proofs.sh` (proof mode, logs in `docs/proof-logs/2026-12-14/`): every proof `0 FAIL` (01 61, 02 63, 03 129, 05 27, 06 37, 07 78, 08 78, 09 144, 10 113, 11 48, 12 41, 13 39, 14 62, 15 90, 17 30, 18 30, 19 24, 21 24, 16 63, 20 49, 22 20, deploy 58 PASS lines).
- `tests/scan_logs.py` over app and worker: 0 found. Over every service: 1 found, in the db service's own error log (B-83).
