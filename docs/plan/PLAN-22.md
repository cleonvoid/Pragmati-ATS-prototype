# PLAN-22: Guarded live AI on the hosted demo

**Status:** Done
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
| [C-22-006](cards/C-22-006.md) | "Scored by fallback model" label, run banner, pill and Inspector with today + total, confirm remaining = min | AC-22-07, 09 | `-k "label or pill"` + `test_inspector.py`, `test_workbench_controls.py`, `test_screening_pages.py`; proofs 15, 16, 21 | done | sonnet |
| [C-22-008](cards/C-22-008.md) | Demo faults on a live run (Hoang, Dec 13): answered by the sims, never the provider; Inspector fault form in live; `scorer_label` live first | AC-22-15 | `-k "demo_fault or fault_form_in_live"` + inspector, sim, worker, no-db, no-branching, lock-order files; full suite | done | opus |
| [C-22-007](cards/C-22-007.md) | `check_env_prod.sh`, `.env.prod.example`, `proof_deploy.sh` section 6 (+ switch back), `proof_22.sh`, RUNBOOK section 9, ADR amendment, CLAUDE.md, README, HOW-TO | AC-22-11, 12, 13, 14 | `check_env_prod.sh` on crafted files; `proof_deploy.sh` 0 FAIL; `proof_22.sh` 0 FAIL (at PROOF: needs 038 on the demo DB) | done | opus |
| PROOF | Full suite, all proofs (incl. deploy), `scan_logs.py`, break-it checks (key in no container but the worker, no `$` for Silico, no request to the live endpoint from pre-runs); delete `MIGRATIONS_MAX`; merge `--no-ff`, push, fast-forward `release/final` | all | quoted `N failed, M passed`, every proof 0 FAIL | done | opus |

## Trace check
- [x] Every AC has at least one card (01–02, 14: 002 + 007; 03–04: 003; 05: 004; 06, 08, 10: 005; 07, 09: 006; 11–13: 007; 15: 008).
- [x] Every card names its ACs.
- [x] C-22-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md: no new dependency; the core stays client-neutral (the picker comes from the adapter layer); the lock order (result → reservation → ledger → run); a new migration, never an edit; spend in Postgres; masked text only; the stand-in and the fake endpoint in tests. One rule changes, by ADR amendment: prod may run live behind the gate.
- [x] No tenant names in `app/core/`.

## Human checks
### C-22-006 Fallback label and spend pill (steps: `docs/plan/cards/C-22-006.md`)
- **H-22-006-1** Local demo mode, run with `OPENROUTER_URL` pointed at the test fake and 3 faults planted: the run page shows the fallback banner and the cards say "Scored by fallback model"; the pill shows today and total. ACs: AC-22-07, 09. Run it at PROOF, after `MIGRATIONS_MAX` is deleted (the demo DB needs migration 038). Steps (no real model, $0): (1) `scripts/fullapp_up.sh`; (2) `AI_SCORING=sim DEMO_INSPECTOR=1 AI_SCORING_LIVE=1 OPENROUTER_URL=http://sims:8001/sim/openrouter/api/v1 OPENROUTER_API_KEY=local-fake-not-a-real-key SCORING_CAP_USD=3.00 SCORING_DAILY_CAP_USD=0.50 docker compose -p ats-fullapp up -d --no-deps app worker`; (3) as Carbon Bank · HR exec, FDE Inspector: Fault `http_500`, Calls 3, Apply (demo faults never reach the provider); (4) as Carbon Bank · Recruiter, screen 4+ CVs on a requisition and Start; (5) run page: banner + labelled cards; pill today / total; click it for the Inspector lines; (6) a second Start without faults: no banner, no labels; (7) back: `scripts/fullapp_mode.sh demo`, then the key check prints `absent`.
  Result: PASS (Hoang, Dec 13, 2026): banner, "Scored by fallback model" labels and pill in the browser, against the fake model.

### C-22-007 On the server, after Hoang adds the key (steps: RUNBOOK section 9)
- **H-22-007-1** `check_env_prod.sh` says `RESULT: ok` with the key `ok` and both caps. Press Screen N candidates once as the CB recruiter: real scores (model shown as the DeepSeek id); the ledger moves by a fraction of a cent per CV (the pill shows two decimals); `screening_evaluated` events in the console. ACs: AC-22-09, 12.
  Result: PASS (Hoang, Dec 13, 2026, on the server, live with the real key): `check_env_prod.sh` `RESULT: ok`; worker `present` and `sim`/`1`, app `absent`, log "spend cap 3.00 USD, 0.50 USD a day"; one Start of 5 CVs: Audit metadata `model: deepseek/deepseek-v4.1-flash-1017`, `cache: miss`, card cost `$0.000070`; console `screening_evaluated` (model, `token_cost_usd 7.9e-05`, `latency_ms 1718`) and `screening_run_finished` (`total_cost_usd 0.000467`); ledger `spent_usd 0.000467`, `reserved_usd 0.000000`, `day_usd 0.000467`.
- **H-22-007-2** Switch back: `AI_SCORING_LIVE=0`, recreate `app` and `worker` → the site works on sim; a Start makes a `sim-v1` run. ACs: AC-22-14.
  Result: PASS (Hoang, Dec 13, 2026, on the server): reported as a pass, with no numbers sent.

## PROOF log
Run Dec 13, 2026, on `feat/22-live-ai` after deleting `MIGRATIONS_MAX` (migration 038 on the demo DB). Logs (gitignored): `docs/proof-logs/full_suite_22.log`, `run_proofs_22.log`, `22/`, `break22.log`.
- **Full suite:** `2264 passed, 12 skipped, 1 warning in 676.33s` (0 failed; the 12 skipped are the dashboard tests held for B-43).
- **Proofs:** `scripts/run_proofs.sh` (all 22 scripts): 01–21 and deploy 0 FAIL (deploy 58 PASS, section 6 new). PROOF-22 first run 18 PASS / 2 FAIL, both in the script (the pill is in the page twice; `reserved_usd` reads `0.000000`): fixed, rerun alone **20 PASS / 0 FAIL**.
- **`scan_logs.py`** over `app worker sims` logs: 304 lines, 719 personal values, **0 found**, 0 `sk-or-` prefixes; over the live-mode logs: 308 lines, 0 found, 0 prefixes. The fake key is in no log line and no env of `sims` or `db`.
- **Break-it** (`break22.log`, live mode against the fake model): **14 PASS / 0 FAIL**: no cookie → 401 on `/inspector/faults`; a recruiter flipping the AI switch → 403; Carbon Bank's run and its Retry as Silico Pod A → 404; pre-runs `sim-v1` with 0 live requests; daily cap 0.001 → the cap banner for Silico with no `$`; the key in the worker, not in `sims` or `db`.
- **Found while breaking it, fixed in PROOF (Hoang, Dec 13):** (a) the Inspector drawer's spend box showed platform dollars to every persona, Silico recruiters included: it now follows the pill's rule (`can_see_spend_pill`); `test_spend_pill_visibility_and_inspector_cost_view_when_inspector_on` now asserts no `#inspector-spend`, no `$2.50`, no "Platform cap" for Silico Pods. (b) The dev Compose gave the key to `app` and `init` (one shared env block): the key is now on `worker` only, as in prod (`test_dev_compose_key_goes_to_the_worker_only`; `docker compose config` renders it for `worker` only). The local live scripts are unaffected: `live_smoke_15.sh --dry-run` exit 0, and the key sent with `exec -e` reaches the exec'd process only (no container holds it afterwards). `fullapp_mode.sh` never read `.env.live`. After both: targeted tests (167 passed), proof_21 24/0 (after a `--reset`: it refuses while the demo pack is loaded), proof_22 20/0. **Not rerun after these two changes:** the full suite and the other proofs (Hoang limited the reruns).
- **Human check H-22-006-1: PASS** (Hoang, Dec 13): banner, labels and pill in the browser against the fake model. H-22-007-1 and H-22-007-2 PASS (Hoang, Dec 13, on the server).

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-22-01 | pass | `test_start_prod_*` (6 tests: sim needs nothing; each missing cap, daily > total, total > 5, no key, placeholder key refuse; key and caps start; worker process exits 2 naming the variable); proof_deploy §6 (worker exit 2 with no caps, placeholder key, no key; app startup failed; the refusals never print the key) |
| AC-22-02 | pass | `test_key_app_scorer_builds_without_a_key_and_never_sends`; `test_dev_compose_key_goes_to_the_worker_only`; proof_deploy §6b `present absent absent` (worker, app, sims) and init 0; break-it B2: key in worker, not in `sims`/`db`; the dev render has it for `worker` only |
| AC-22-03 | pass | `test_daily_cap_refuses_a_reservation_past_it`, `_rolls_over_at_midnight_ict`, `_settle_and_release_adjust_today_only`, `test_daily_race_two_reservations_room_for_one` (shows the wait), `test_daily_total_cap_still_holds`; proof_22 §2 (spent up, reserved 0, today counted) |
| AC-22-04 | pass | `test_reset_keeps_the_ledger`; proof_22 ends with a reset, the ledger kept (break-it B6 read `0.001600` after the reset) |
| AC-22-05 | pass | `test_cap_daily_pauses_with_a_banner_and_retries_later`, `test_cap_total_names_the_cap_and_no_banner_with_room`; break-it B6: banner for Silico, no `$`, ledger and live requests unchanged |
| AC-22-06 | pass | `test_fallback_three_different_cvs_in_a_row` (exact counts: 3 live, 3 sim, all `sim-v1`, ledger 0); `test_fallback_one_stubborn_cv_fails_as_today`; `test_fallback_fail_success_fail_does_not_switch`; proof_22 §1 (engaged once, `http_500`, 3) |
| AC-22-07 | pass | `test_label_fallback_cards_and_run_banner`, `test_label_absent_on_a_normal_live_run`; proof_22 §1 and §2 (banner + 3 labels; none on a normal live run). **Browser look: H-22-006-1 PASS (Hoang, Dec 13)** |
| AC-22-08 | pass | `test_fallback_malformed_answers_never_switch`, `test_fallback_never_on_a_halt`, `test_pause_kill_switch_stops_a_fallback_run` |
| AC-22-09 | pass | `test_pill_shows_today_and_total`, `test_pill_confirm_remaining_is_the_smaller_one`; proof_21 (24/0) and proof_22 §0 (pill attributes, Inspector says live). Silico: no pill, no ledger attribute, no `$` anywhere, drawer included (`test_spend_pill_visibility_and_inspector_cost_view_when_inspector_on`; break-it B3); proof_21 24/0 and proof_22 20/0 rerun after the drawer fix |
| AC-22-10 | pass | `test_prerun_demo_pack_runs_use_the_simulator_when_live`; proof_deploy §6b (pre-runs `sim-v1`, 0 live requests); break-it B5 |
| AC-22-11 | pass | `check_env_prod.sh` on 12 crafted files (each case: right status, exit code, 0 key leaks; see C-22-007 STOP); proof_deploy 58 PASS / 0 FAIL |
| AC-22-12 | pass | RUNBOOK §9 present; 32 commands, all `dc …`, `scripts/…`, `nano`, `chmod`, `cd`, `grep`; none prints the key (`printenv` only for the two flags, the key check prints `absent`/`present`). **H-22-007-1 PASS** (Hoang, Dec 13, on the server: real score from the pinned DeepSeek model, `screening_evaluated` in the console, ledger `0.000467` spent and 0 reserved) |
| AC-22-13 | pass | `docs/adr/ADR-2026-002.md` carries "Amendment (Dec 13, 2026, row 22"; CLAUDE.md's ScoringPort line names the gate |
| AC-22-14 | pass | `test_switch_back_prod_flag_off_with_the_key_left_in_is_sim`; proof_deploy §6c (`sim-v1` with the key left in, the worker names the key unused and never prints it; then no key, no warning; 0 live requests all along). **H-22-007-2 PASS** (Hoang, Dec 13, on the server) |
| AC-22-15 | pass | `test_demo_fault_on_live_makes_no_provider_call_and_spends_nothing`, `test_demo_fault_off_without_the_inspector`, `test_inspector_fault_form_in_live_mode`; proof_22 §1 (0 live requests, ledger unchanged, fallback with `http_500`) |

## Done check
- [x] PROOF approved by the human (Hoang, Dec 13: merged and pushed on his instruction).
- [x] `docs/guide/HOW-TO.md` updated for this row (3.27, 1.6, 4.3, 5.1, Unverified).