# PLAN-16: Demo controls (AI kill-switch, failure recovery, FDE Inspector, tricky CVs)

**Status:** Done — next: freeze (RUNBOOK 7.1), then H-16-009-1 on the hosted demo  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-16](../spec/SPEC-16.md) (approved Dec 10) · **Branch:** `feat/16-demo-controls` (off `full-app`) · **Mode:** full workflow, Opus
**Estimate:** about 10.5 h (C-001 90 m, C-002 60 m, C-003 90 m, C-004 90 m, C-005 75 m, C-006 75 m, C-007 45 m,
C-008 20 m, C-009 75 m + reruns). Target end of Dec 11 (ICT): **tight**. Cut order if late (INTENT D9): C-005 (Retry) →
C-006 drawer reduced to a plain controls panel under the console → `low_confidence` in C-003. Never cut: C-002, C-004, the
isolation test, PII-free events.
**Migration:** `db/migrations/021_demo_controls.sql`, `022_ai_paused_halt.sql` (C-16-004: `halted_reason` allows `ai_paused`; 021 missed it). `docker-compose.yml` sets `MIGRATIONS_MAX: "020"` from C-16-002
until PROOF-16, whose step deletes the line together with every `CEILING-SHORTCUT-16` fallback (`app/core/ai_switch.py`
`installed()`: no `tenant_ai_settings` → AI on, no switch line, so row 15 works as before on the demo stack). The test DB always has 021. **While the ceiling is set, the local demo stack
has no `tenant_ai_settings`: this row's pages are checked in tests and in the browser only at PROOF** (after the line goes).

**STOPs (Hoang, Dec 10):** one STOP per card, except **C-16-007 and C-16-008 run back to back with one STOP after both**
(each still committed on its own after that OK).

## Files that change
- `db/migrations/021_demo_controls.sql` (new): `tenant_ai_settings` (FORCE RLS, tenant select, role-gated update policy,
  seeded on for both tenants with `switch_role`), `sim_openrouter_faults` (one row, `sim_role`), grants (app: select +
  `update (screening_enabled, changed_at)`; worker: select).
- `app/config/tenants.py`: `ai_switch_role` and its label per tenant; `ai_switch_role(tenant_id)`.
- `app/core/events.py`: `ai_screening_switched`, `screening_retry_requested`, `screening_retried`, `sim_fault_set`; codes
  `ai_paused`, `nothing_to_retry`; fault kinds; model code `sim-v1`.
- `app/settings.py`: `ai_scoring()` (`standin` | `sim`, else raise), `demo_inspector()`, `sims_url()`.
- `app/ports/scoring.py`: `RawScore.cacheable: bool = True`.
- `app/adapters/scoring/sim.py` (new): `SimScorer`, `SIM_URL` constant, host check, `X-Sim-Fault` → `cacheable=False`.
  `app/adapters/scoring/__init__.py`: `select()` (standin / sim / live; sim+live refuses; prod allows sim).
- `app/core/screening.py`: skip the cache insert when `cacheable` is false; the claim reads `tenant_ai_settings` and
  halts with `ai_paused`; refusal `ai_paused` in `plan_run`; `retry_run()` for the worker.
- `db/migrations/022_ai_paused_halt.sql` (new, C-16-004): the `halted_reason` check gains `ai_paused`.
- `app/core/ai_switch.py` (new, client-neutral): `is_enabled(conn)`, `set_enabled(conn, enabled)` (conditional update + event),
  `installed(conn)` (CEILING-SHORTCUT-16). `tests/test_ceiling_shortcuts.py`: any `CEILING-SHORTCUT-<row>` marker.
- `app/worker.py`: handler `screening.retry`; start-up check of `AI_SCORING`.
- `app/sims/openrouter.py`: the fault plan (take-one statement, kinds, header) and `GET/POST /sim/openrouter/faults`.
  `app/sims/main.py`: `GET /` landing page (B-44) + template.
- `app/web/screening.py`: refusal message, `POST …/retry`, wording (Q2, Q3). `app/web/requisitions.py` + `requisitions.html`:
  the switch line. `app/web/settings_ai.py` (new): `POST /settings/ai-screening`. `app/web/inspector.py` (new): `/inspector/*`
  (404 without the flag), server-side fault calls. `app/web/imports.py` + `imports.html`: `POST /imports/sample/tricky` and
  the button. `app/web/routes.py`: mount the new routers; approvers' allowed paths unchanged.
- Templates: `base.html` (drawer when the flag is on; unchanged otherwise), `_inspector.html` (new), `screening_run.html`,
  `_screening_results.html` (wording, Retry button, `data-halted="ai_paused"`, polling stops when final), `login.html` (wording).
- `fixtures/demo/tricky_cvs.csv` (new) + `fixtures/demo/README.md`; built once by `scripts/build_tricky_cvs.py` (new) from
  `fixtures/screening/*.txt` and one disguised-email CV text.
- `Caddyfile`: `404` for `/sim/openrouter/faults*` on the sims host.
- `docker-compose.yml` (`AI_SCORING`, `DEMO_INSPECTOR`, `SIMS_URL`, `MIGRATIONS_MAX: "020"` for the build), `.env.example`,
  `.env.prod.example` (`AI_SCORING=sim`, `DEMO_INSPECTOR=1`, comment).
- Docs: ADR-2026-002 amendment line (sim mode); CLAUDE.md ScoringPort line (+ `SimScorer`, `AI_SCORING=sim`); B-44 `pulled`;
  `docs/guide/HOW-TO.md` (C-16-009); SPEC-15 FR-15-19 gets a pointer to SPEC-16 Q2/Q3 (wording only).
- Tests (new): `test_sim_scorer.py`, `test_sim_faults.py`, `test_ai_switch.py` (incl. the race and the other-tenant test),
  `test_screening_retry.py`, `test_inspector.py`, `test_tricky_sample.py`, `test_sims_landing.py`. Changed: `conftest.py`
  (fault fixture; reset `sim_openrouter_faults`), `pii_scan.py` (+ the tricky CVs' values), `test_zz_no_pii_in_events.py`,
  `test_tenant_guard.py` (new table), `test_adapters_no_db.py` (+ `sim.py`), `test_screening_pages.py` /
  `test_screening_worker.py` (wording), `test_no_core_branching.py` (`ai_switch.py` names no tenant).
- `scripts/proof_16.sh` (new, `trap` restores the worker), `scripts/run_proofs.sh` (+ 16), `scripts/proof_15.sh` (wording only).

## Order and risks
1. C-16-001 tests first: risk: the pause race is timing-dependent → hold the in-flight call with fault `timeout` and
   show the wait with `pg_stat_activity`/the fake's request count, not `sleep` guesses.
2. C-16-002 migration: risk: the role policy trusts `app.role` (same as the L9 rule; SPEC edge case) → a SQL test with a
   wrong `app.role` and another tenant shows 0 rows.
3. C-16-003 sim scorer: risk: `RawScore` change ripples into stand-in and live adapters → default `True`, adapters untouched;
   risk: tests' sims are `127.0.0.1:8101` while the constant is `sims:8001` → the host check allows exactly those two.
4. C-16-004 switch in the worker: risk: the claim check adds a read to every CV → one indexed PK read, same transaction.
5. C-16-005 Retry: risk: clearing `finished_at` / `halted_reason` while another worker finishes the run → one transaction,
   conditional updates; a double click moves 0 rows.
6. C-16-006 Inspector: risk: htmx 4 polling inside a closed `<details>` keeps firing → poll only the fault status while
   open (`hx-trigger` on `toggle`); the console keeps today's trigger.
7. C-16-007 tricky CVs: risk: multi-line `cv_text` in CSV must survive the TopDev parser byte for byte → AC-16-12 checks;
   if it doesn't, the parser is not changed here: stop and tell Hoang.
8. C-16-009: risk: `proof_16` leaves the worker in sim mode on failure → `trap … EXIT` restores it (Q1); the script checks
   the worker's mode at the end.
- Wording change (Q2, Q3) touches row 15 tests, `proof_15.sh` and the guide: the automatic retry rules don't change (Q2),
  only text and the new button.
- The hosted demo needs `.env.prod` updated by Hoang on the server (`AI_SCORING=sim`, `DEMO_INSPECTOR=1`): a human check.

## Cards
<!-- Model: opus for a card touching signatures, concurrency, RLS, migrations, the outbox or a 500 ms path; sonnet for
     pages, templates, fixtures, README, and cards whose tests are already written. Opus wins when both apply. -->
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-16-001 | Acceptance tests from SPEC-16 (fail first) | all | the new test files run and fail for the right reason (missing table, route, module, text), nothing else | done | opus |
| C-16-002 | Migration 021, `ai_switch_role` config, events allowlist | 05 (DB), 15 | `test_ai_switch.py -k db`, `test_tenant_guard.py`, events tests pass; full suite (migration) | done | opus |
| C-16-003 | Scorer modes, `SimScorer`, `cacheable`, sims fault plan, ADR + CLAUDE.md line | 01, 02, 03, 04 | `test_sim_scorer.py`, `test_sim_faults.py` pass (wording cases wait for C-16-005); `test_standin_scorer.py`, `test_openrouter_adapter.py` still pass | done | opus |
| C-16-004 | Switch: route + requisitions line, refusal on preview/start, pause at claim | 05, 06, 07, 08 | `test_ai_switch.py` pass incl. the race (wait shown) and the other-tenant test | done | opus |
| C-16-005 | Retry failed CVs (route, outbox `screening.retry`, worker), wording Q2/Q3 | 09, 04 (text) | `test_screening_retry.py`, `test_screening_pages.py`, `test_screening_worker.py` pass | done | opus |
| C-16-006 | FDE Inspector drawer, `/inspector/*` with server-side fault calls, flag gating, Caddy block, env | 10, 11 | `test_inspector.py` pass; base HTML unchanged with the flag off | done | opus |
| C-16-007 | Tricky CVs file + Load sample button, PII scan values | 12, 13 | `test_tricky_sample.py` pass; events PII scan 0 | done | sonnet |
| C-16-008 | B-44 sims landing page, persona page wording | 14 | `test_sims_landing.py` pass; `curl localhost:8001/` 200 | done | sonnet |
| C-16-009 | `proof_16.sh` (trap-restored sim worker), `run_proofs.sh`, `proof_15` wording, HOW-TO, runbook | 16, 03, 06, 13 | `proof_16.sh` 0 FAIL, worker back in standin after a forced failure; full suite (shared script) | done | sonnet |

## Trace check
- [x] Every AC has at least one card (AC-16-01…16).
- [x] Every card names its ACs.
- [x] C-16-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md: no new dependency; `SimScorer` is an adapter, chosen by
  a flag not a tenant; `app/core/ai_switch.py` names no tenant (the role comes from `tenants.py` via the web layer and the
  seeded `switch_role`); the app role gets no new grant on results (Retry runs in the worker); no lock taken out of order
  (Retry uses conditional updates on result rows, rank 8, no other lock).
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py` passes).

## Human checks
<!-- Hoang runs each at PROOF (after `MIGRATIONS_MAX` is deleted) and reports; results recorded with the date. -->
### C-16-004 The switch (steps: `docs/plan/cards/C-16-004.md`, "Human checks")
- **H-16-004-1** As Carbon Bank HR exec, pause AI screening during a 20-CV run: the run page stops polling, shows "Screening
  stopped: AI screening was paused", scored rows stay, the rest read "Not screened: AI paused"; Silico Pod A's run in another
  tab finishes. ACs: AC-16-06, 07.
  Result: PASS, Dec 10, 2026 (Hoang, browser)
### C-16-006 FDE Inspector (steps: `docs/plan/cards/C-16-006.md`, "Human checks")
- **H-16-006-1** The drawer opens and closes on the requisitions, pool, imports and run pages; events land while it's open;
  a guest link page has no drawer and no console. ACs: AC-16-10.
  Result: PASS, Dec 10, 2026 (Hoang, browser)
- **H-16-006-2** Fault `timeout` ×3, screen 5 uncached CVs: 1 "Screening failed: timeout. Use Retry failed CVs.", 4 scored,
  no spinner left; Retry → 5 scored. ACs: AC-16-04, 09, 11.
  Result: PASS, Dec 10, 2026 (Hoang, browser) — run as 2 uncached CVs with timeout ×6 (both fail, Retry → both scored): with 5 CVs and ×3 the retries spread the 3 failures so no CV ends failed
### C-16-007 Tricky CVs (steps: `docs/plan/cards/C-16-007.md`, "Human checks")
- **H-16-007-1** Load sample, filter `TrickySample`, screen: 6 "possible instructions in CV" badges, 1 "Not screened: personal
  data left in the CV after masking (leftover_email)". ACs: AC-16-13.
  Result: PASS, Dec 10, 2026 (Hoang, browser)
### C-16-009 Hosted demo (steps: `docs/plan/cards/C-16-009.md`, "Human checks")
- **H-16-009-1** After merge and deploy with `.env.prod` updated: the drawer shows "Scorer: sim"; a fault and a pause work on
  `prats.uspark.space`; `sims.prats.uspark.space/` shows the landing page; `/sim/openrouter/faults` from outside is `404`.
  ACs: AC-16-01, 11, 14.
  Result:

## PROOF log
Dec 10, on `feat/16-demo-controls` at `26fe959`, demo DB with 021 and 022 (no ceiling). Full suite `1789 passed, 12 skipped`;
`scripts/run_proofs.sh`: every proof 0 FAIL (PROOF-16 63 PASS; 14 and 15 rerun alone after their fixes: 62 and 90 PASS). Before the merge (env examples and docs only since): `1789 passed, 12 skipped`.
| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-16-01 | pass | `test_sim_scorer.py` (prod + sim starts; + live refuses; `AI_SCORING=foo` refuses); proof_16 step 0 (app and worker run `AI_SCORING=sim`) |
| AC-16-02 | pass | `test_sim_scorer.py` (selector posts to `SIM_URL` with `OPENROUTER_URL` set; openrouter.ai URL raises; socket guard 0 connections) |
| AC-16-03 | pass | proof_16 step 6: model `sim-v1`, total cost 0, 0 reservations, ledger 0, `.live_spend.json` unchanged; `test_sim_scorer.py` |
| AC-16-04 | pass | `test_sim_faults.py` (every kind ×3 on a 1-CV run); proof_16 step 4: timeout ×3 → `failed timeout`, the FR-16-05 text, plan used up, 0 cache rows; human checked: H-16-006-2 PASS (Dec 10) |
| AC-16-05 | pass | proof_16 step 1: recruiter, Pod A, branch manager `403`; HR exec `303`, a repeat makes no event; app role with wrong `app.role` or another tenant: 0 rows; `test_ai_switch.py` |
| AC-16-06 | pass | `test_ai_switch.py` race (wait shown) with timeout and slow; proof_16 step 3: 20 CVs, paused after 4, requests = scored, 16 `ai_paused`, 1 halt event, 0 open reservations, page `data-halted`, no polling. Human checked: H-16-004-1 PASS (Dec 10) |
| AC-16-07 | pass | `test_ai_switch.py` other-tenant test; proof_16 step 1 (Silico stays on while Carbon Bank pauses). Human checked: H-16-004-1 PASS (Dec 10) |
| AC-16-08 | pass | proof_16 step 2: Start while paused → `422 ai_paused`, no run; `test_ai_switch.py` (preview, `screening_refused`) |
| AC-16-09 | pass | `test_screening_retry.py`; proof_16 step 3 (Retry while paused `409`; after resume 20 scored, halt cleared, 1 `screening_retried`) and step 4. Human checked: H-16-006-2 PASS (Dec 10) |
| AC-16-10 | pass | `test_inspector.py` (off: 404 and the chrome unchanged; on: drawer on every internal page, never on guest pages; approvers console only). Human checked: H-16-006-1 PASS (Dec 10) |
| AC-16-11 | pass (deploy open) | `test_inspector.py` (read back from sims, event, sims down `503`, no sims URL); proof_16 steps 4 and 6; Caddyfile test. Caddy `404` on the real host: H-16-009-1 (after the freeze) |
| AC-16-12 | pass | `test_tricky_sample.py` (7 created, again 0 / 7 merged, byte-identical texts, the filter picks 7); proof_16 step 5 |
| AC-16-13 | pass | proof_16 steps 5 and 7: 6 badges, 1 `leftover_email`, 6 requests, PII 0 in events and request bodies; `test_tricky_sample.py`. Human checked: H-16-007-1 PASS (Dec 10) |
| AC-16-14 | pass (deploy open) | proof_16 step 6 (`:8001/` 200, both links, no fault link; persona sentence); `test_sims_landing.py`. Hosted: H-16-009-1 |
| AC-16-15 | pass | `test_zz_no_pii_in_events.py` in the full suite (event coverage, tricky values in the scan); proof_16 step 7 |
| AC-16-16 | pass | proof_16 0 FAIL; run_proofs 0 FAIL; HOW-TO 3.15–3.18 walked over HTTP by proof_16, browser parts checked by Hoang (H-16-004-1, H-16-006-1/2, H-16-007-1 PASS, Dec 10) |
| Break it | pass | strangers on the switch `403` / 0 rows in SQL (step 1); another tenant aimed at in SQL: 0 rows; Retry while off refused; `/inspector/*` 404 without the flag, 403 for approvers (tests); a forced Ctrl-C mid-proof leaves app and worker on the normal env (shown by hand, Dec 10) |

## Done check
- [x] PROOF approved by the human (Dec 10).
- [x] `docs/guide/HOW-TO.md` updated for this row: section added or edited, new steps walked over HTTP, steps not walked marked UNVERIFIED, known issue added to the recording runbook box if the row adds one.
