# PLAN-22: Guarded live AI on the hosted demo

**Status:** Building (C-22-007) — next: PROOF (delete MIGRATIONS_MAX, proof_22, full suite without -q, all proofs, H-22-006-1)
**Spec:** [SPEC-22](../spec/SPEC-22.md) (approved Dec 13, Hoang) · **Branch:** `feat/22-live-ai` (from `full-app`) · **Mode:** fast lane (PLAN and PROOF keep their own STOPs; a STOP after each card)
**Migrations:** one, `038_live_ai_guard.sql`. While it is unproven, `docker-compose.yml` sets `MIGRATIONS_MAX: "037"` (database rules); PROOF deletes the line.
**Cut order (if late):** C-22-006's Inspector detail lines (keep the pill), then the run banner in C-22-006 (keep the per-card label). **Never cut** C-22-002 to C-22-005 or C-22-007's proof_deploy and RUNBOOK.

## Design
- **Start rule (C-22-002).** `scoring.check_mode()` becomes the one gate. Flag off: today's behaviour, and in prod a key left in the env is ignored, with one warning line naming the variable. Flag on: the caps must be set and in range (`spend.cap()` and a new `spend.daily_cap()`; in prod both must be explicit), and the worker also needs a non-placeholder key (`settings._placeholder` plus `dummy`, `placeholder`, `example`). The `SIM_AND_LIVE` refusal goes: live always has the simulator as its fallback. The app gets a key-less `OpenRouterScorer` (`api_key=None`; build and prices only, `send()` raises if called). `docker-compose.prod.yml`: `AI_SCORING_LIVE`, `SCORING_CAP_USD` and `SCORING_DAILY_CAP_USD` as `${X:-}` (no default in prod) for app and worker; `OPENROUTER_API_KEY: ${OPENROUTER_API_KEY:-}` on the worker only, and `""` on app and init (sims never get it).
- **Ledger (C-22-003).** Migration 038 adds `day_ict` and `day_usd` to `scoring_ledger`, `day_ict` to `scoring_reservations`, `live_failed_cvs` and `fallback_at` to `screening_runs`, and `scoring_budget_v2()`. `reserve()` stays one conditional UPDATE: it rolls the day (`case when day_ict = today then day_usd else 0`), then checks total and day together. `settle`, `release` and `sweep` adjust `day_usd` only when the reservation's `day_ict` equals the ledger's. `seed --reset` reads `spent + reserved`, `day_ict` and `day_usd` before `reset_schema`, and writes them back after migrating (superuser, the seed's own connection).
- **Cap = paused (C-22-004).** `_cap_reached` adds `cap` (which one refused: compare after the miss). `RETRYABLE` includes `cap_reached`. `workbench_bar` adds the `ai-cap` banner when live and either remainder is below one minimum call (the worst case of an empty CV with one criterion).
- **Per-run scorer and fallback (C-22-005).** The worker passes the core a picker, not one scorer: `scoring.for_run(model_code, in_fallback)` → the live scorer for the live model unless in fallback, else `SimScorer`; `sim-v1` → `SimScorer`; `standin-v1` → `StandInScorer`. The core reads `model_code, fallback_at` with the run (it already reads the run) and stays client-neutral. In `_call_failed`, for a provider-level code (timeout, connect_error, connection_lost, http_5NN; never malformed) on a live, non-fallback run: `update screening_runs set live_failed_cvs = case when cid = any(live_failed_cvs) then live_failed_cvs else array_append(live_failed_cvs, cid) end, fallback_at = case when … cardinality(...) >= 3 and fallback_at is null then clock_timestamp() else fallback_at end … returning` (rank 14, `note_locks`, last in the transaction); the update that set `fallback_at` emits `scoring_fallback_engaged`. Outbox tries are unchanged (a CV that uses its 3 tries still ends failed). A usable live answer empties the streak in the final transaction. `_start_pack_runs` uses `SimScorer` when live is on.
- **UI (C-22-006).** The evidence card gets "Scored by fallback model" (`data-fallback`) when the run's `model_code` ≠ `sim-v1` and the row's is `sim-v1`. The run page gets a `data-run-fallback` banner when `fallback_at` is set. The pill shows today and total, with `data-day-usd` and `data-day-cap-usd`; the Inspector spend box adds today's lines. `remaining_usd` = min(the two remainders).
- **Deploy and docs (C-22-007).** `check_env_prod.sh` gets the AI section from FR-22-11. `.env.prod.example` gets the three variables and a commented key line. Section 6 of `proof_deploy.sh` checks AC-22-01, 02, 10 and 14 with a fake key, and never presses Start. RUNBOOK gets a new section 9 (key on, caps, check, switch back, key off after Dec 19). ADR-2026-002 gets the Dec 13 amendment. CLAUDE.md's ScoringPort line and HOW-TO (AI section + Unverified) are updated.

## Files that change
- `app/adapters/scoring/__init__.py`, `openrouter.py`: start rule, key-less app scorer, `for_run`.
- `app/settings.py`: `scoring_daily_cap_usd()`, placeholder check for the key.
- `app/core/spend.py`: `daily_cap()`, the day in reserve/settle/release/sweep, `budget()` read helper.
- `app/core/screening.py`: picker, fallback counter + event, `cap` on cap events, `cap_reached` retryable, `remaining_usd`.
- `app/core/events.py`: `scoring_fallback_engaged`; `cap` on `scoring_cap_reached`.
- `app/worker.py`, `app/main.py`: call the new gate, pass the picker, unused-key warning.
- `app/seed.py`: keep the ledger across `--reset`; pack runs on sim when live.
- `db/migrations/038_live_ai_guard.sql` (new).
- `app/web/routes.py`, `app/web/screening.py`, `app/web/inspector.py`, templates `base.html`, `_inspector.html`, `_evidence_card_body.html`, `screening_run.html`, `app/web/static/app.css`.
- `docker-compose.yml` (`SCORING_DAILY_CAP_USD`, temporary `MIGRATIONS_MAX`), `docker-compose.prod.yml`, `.env.example`, `.env.prod.example`.
- `scripts/check_env_prod.sh`, `scripts/proof_deploy.sh`, `scripts/proof_22.sh` (new, sim and the fake endpoint only) + `run_proofs.sh`.
- Tests: `tests/test_live_guard.py` (new: the ACs), and updates to pins in `test_deploy_prod.py`, `test_sim_scorer.py` (sim_and_live), `test_fix07_robustness.py`, `test_spend_ledger.py`, `test_screening_retry.py`, `test_workbench_controls.py`, `test_inspector.py`.
- Docs: `docs/deploy/RUNBOOK.md`, `docs/adr/ADR-2026-002.md`, `CLAUDE.md`, `docs/guide/HOW-TO.md`, `README.md` (the line "the hosted server refuses to start with a live key").

## Order and risks
1. C-22-001 tests first. Risk: worker-start tests are slow (subprocesses); reuse `worker_output` from `test_standin_scorer.py`.
2. C-22-002 start rule. Risk: the pins on "prod refuses live" in 4 test files and `proof_deploy`; the app has to stay key-less yet able to plan a live run.
3. C-22-003 ledger. Risk: a migration on the money table; the day roll in the same UPDATE must stay race-free (race test with `pg_blocking_pids`). `--reset` must restore even if the ledger row is missing (first ever reset → nothing to keep).
4. C-22-004 cap paused. Risk: Silico FinOps rule (no amounts in the banner); `test_pages_at_each_migration` (guard the banner on `to_regclass`/column presence).
5. C-22-005 fallback. Risk: counting distinct CVs, not tries (one stubborn CV must never trip it); lock order (run rank 14 last); never a model call while a transaction is open; the kill-switch still wins.
6. C-22-006 UI. Risk: `data-*` hooks for proofs 15, 16, 19, 20, 21.
7. C-22-007 deploy and docs. Risk: I can't read `.env.prod.example` (the permission rules block `.env*` reads), so Hoang approves that edit or makes it. `proof_deploy` must never send a real request (fake key, `OPENROUTER_URL` unset is fine because nothing presses Start; it also asserts 0 live runs).

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| [C-22-001](cards/C-22-001.md) | Acceptance tests from SPEC-22 (fail first) | all testable: 01–10, 14 (unit parts) | `tests/test_live_guard.py` runs and fails for the right reasons | done | opus |
| [C-22-002](cards/C-22-002.md) | Start rule (sim or live), unused-key warning, key-less app scorer, prod compose env (key worker-only), update the "prod refuses live" pins | AC-22-01, 02, 14 | `-k "start or key or switch_back"` + `test_deploy_prod.py`, `test_sim_scorer.py`, `test_standin_scorer.py`, `test_fix07_robustness.py` pass | done | opus |
| [C-22-003](cards/C-22-003.md) | Migration 038, daily cap in `reserve/settle/release/sweep`, `scoring_budget_v2()`, ledger kept across `--reset` | AC-22-03, 04 | `-k "daily or reset"` (race test shows the wait) + `test_spend_ledger.py`; full suite (migration) | done | opus |
| [C-22-004](cards/C-22-004.md) | Cap = paused: `cap` on the event, `cap_reached` retryable, `ai-cap` banner (no amounts) | AC-22-05 | `-k cap` + `test_screening_retry.py`, `test_workbench_controls.py` | done | opus |
| [C-22-005](cards/C-22-005.md) | Per-run scorer picker, fallback counter + `scoring_fallback_engaged`, tripping CV not failed, pack runs on sim, kill-switch still wins | AC-22-06, 08, 10 | `-k "fallback or pause or prerun"` + `test_screening_worker.py`, `test_lock_order.py`, `test_sim_scorer.py`; full suite (locks) | done | opus |
| [C-22-006](cards/C-22-006.md) | "Scored by fallback model" label, run banner, pill and Inspector with today + total, confirm remaining = min | AC-22-07, 09 | `-k "label or pill"` + `test_inspector.py`, `test_workbench_controls.py`, `test_screening_pages.py`; proofs 15, 16, 21 | done (awaiting OK) | sonnet |
| [C-22-008](cards/C-22-008.md) | Demo faults on a live run (Hoang, Dec 13): answered by the sims, never the provider; Inspector fault form in live; `scorer_label` live first | AC-22-15 | `-k "demo_fault or fault_form_in_live"` + inspector, sim, worker, no-db, no-branching, lock-order files; full suite | done | opus |
| [C-22-007](cards/C-22-007.md) | `check_env_prod.sh`, `.env.prod.example`, `proof_deploy.sh` section 6 (+ switch back), `proof_22.sh`, RUNBOOK section 9, ADR amendment, CLAUDE.md, README, HOW-TO | AC-22-11, 12, 13, 14 | `check_env_prod.sh` on crafted files; `proof_deploy.sh` 0 FAIL; `proof_22.sh` 0 FAIL (at PROOF: needs 038 on the demo DB) | done (awaiting OK) | opus |
| PROOF | Full suite, all proofs (incl. deploy), `scan_logs.py`, break-it checks (key in no container but the worker, no `$` for Silico, no request to the live endpoint from pre-runs); delete `MIGRATIONS_MAX`; merge `--no-ff`, push, fast-forward `release/final` | all | quoted `N failed, M passed`, every proof 0 FAIL | todo | opus |

## Trace check
- [x] Every AC has at least one card (01–02, 14: 002 + 007; 03–04: 003; 05: 004; 06, 08, 10: 005; 07, 09: 006; 11–13: 007; 15: 008).
- [x] Every card names its ACs.
- [x] C-22-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md: no new dependency; the core stays client-neutral (the picker comes from the adapter layer); the lock order (result → reservation → ledger → run); a new migration, never an edit; spend in Postgres; masked text only; the stand-in and the fake endpoint in tests. One rule changes, by ADR amendment: prod may run live behind the gate.
- [x] No tenant names in `app/core/`.

## Human checks
### C-22-006 Fallback label and spend pill (steps: `docs/plan/cards/C-22-006.md`)
- **H-22-006-1** Local demo mode, run with `OPENROUTER_URL` pointed at the test fake and 3 faults planted: the run page shows the fallback banner and the cards say "Scored by fallback model"; the pill shows today and total. ACs: AC-22-07, 09. Run it at PROOF, after `MIGRATIONS_MAX` is deleted (the demo DB needs migration 038). Steps (no real model, $0): (1) `scripts/fullapp_up.sh`; (2) `AI_SCORING=sim DEMO_INSPECTOR=1 AI_SCORING_LIVE=1 OPENROUTER_URL=http://sims:8001/sim/openrouter/api/v1 OPENROUTER_API_KEY=local-fake-not-a-real-key SCORING_CAP_USD=3.00 SCORING_DAILY_CAP_USD=0.50 docker compose -p ats-fullapp up -d --no-deps app worker`; (3) as Carbon Bank · HR exec, FDE Inspector: Fault `http_500`, Calls 3, Apply (demo faults never reach the provider); (4) as Carbon Bank · Recruiter, screen 4+ CVs on a requisition and Start; (5) run page: banner + labelled cards; pill today / total; click it for the Inspector lines; (6) a second Start without faults: no banner, no labels; (7) back: `scripts/fullapp_mode.sh demo`, then the key check prints `absent`.
  Result:

### C-22-007 On the server, after Hoang adds the key (steps: RUNBOOK section 9)
- **H-22-007-1** `check_env_prod.sh` says `RESULT: ok` with the key `ok` and both caps. Press Start once as the CB recruiter: real scores (model shown as the DeepSeek id); the pill moves by cents; `scoring_evaluated` events in the console. ACs: AC-22-09, 12.
  Result:
- **H-22-007-2** Switch back: `AI_SCORING_LIVE=0`, recreate `app` and `worker` → the site works on sim; a Start makes a `sim-v1` run. ACs: AC-22-14.
  Result:

## PROOF log
| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-22-01 … AC-22-15 | | |

## Done check
- [ ] PROOF approved by the human.
- [ ] `docs/guide/HOW-TO.md` updated for this row.
