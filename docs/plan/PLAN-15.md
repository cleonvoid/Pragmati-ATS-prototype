# PLAN-15: AI screening with cited evidence (masked text only, capped spend)

**Status:** Building (C-15-009) — next: Hoang OKs the live scripts, runs live_smoke_15.sh, then run_proofs.sh + full suite, H-15-007-1…3, live_calibrate_15.sh  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-15](../spec/SPEC-15.md) (approved Dec 8) · **Branch:** `feat/15-ai-screening` (off `full-app`) · **Mode:** full workflow, Opus
**Estimate:** about 13.5 h (C-001 90 m, C-002 90 m, C-003 105 m, C-004 90 m, C-005 90 m, C-006 120 m, C-007 120 m,
C-008 60 m + reruns, C-009 60 m). Cut: Dec 14 EOD (ICT), with rows 11–14 still to come after this one.
**Migration:** `db/migrations/015_screening.sql`; `016_screening_citation_length.sql` (C-15-006: `screening_results.citations_bad_length`, SPEC-15 change log at C-15-003). `docker-compose.yml` sets `MIGRATIONS_MAX: "014"` in the shared environment
from C-15-002 until PROOF-15, whose step deletes the line. The test DB always has 015.

## Files that change
- `db/migrations/015_screening.sql` (new): `requisitions.criteria` + its check function; `screening_runs`, `screening_results`
  (tenant + pod RLS, candidate-visibility select policy), `scoring_cache` (tenant RLS, worker only), `scoring_ledger` (one row,
  `<= 9.99` check) and `scoring_reservations` (worker only, no RLS), `scoring_budget()` (security definer, app may execute),
  `sim_openrouter_requests` / `sim_openrouter_mode` (`sim_role`), grants; the app's `update` on `requisitions (criteria)`.
- `app/ports/scoring.py` (new): `ScoringPort`, `RawScore`, `Usage`. `app/ports/__init__.py`: docstring and exports.
- `app/adapters/scoring/` (new): `standin.py` (`StandInScorer`), `openrouter.py` (`OpenRouterScorer`, `MODELS`, the
  pinned body, the `cv_data` block, error → code mapping), `__init__.py` `select()` (flag, key, pytest guard).
- `app/core/screening.py` (new, client- and vendor-neutral): criteria checks and hash, `chunks()`, `validate()` (schema, exact
  quotes), `band()`, `start_run()` (run + result rows + outbox rows), `score_one()` (claim → L9 → mask → cache → spend → port →
  store), run page reads (filter/sort by criterion).
- `app/core/spend.py` (new): `HARD_CAP_USD`, `cap()`, `reserve()`, `settle()`, `release()`, `sweep()`, `worst()`.
- `app/core/events.py`: the FR-15-21 events, `USD` type (0–10), code lists (refusal codes, outcomes, not-screened reasons,
  failure codes, model codes from `MODELS` + `standin-v1`).
- `app/worker.py`: `--once` (drain, then exit; done with the C-15-001 change log); handler `screening.score` (`outbox_id=`); `spend.sweep()` each loop; live-mode start-up checks (key, cap).
- `app/sims/openrouter.py` (new) + mount in `app/sims/main.py`: the fake endpoint and its modes.
- `app/web/screening.py` (new): criteria form, preview, start, run page. `app/web/requisitions.py`: the screening section.
  Templates: `requisition.html` (criteria + Screen), new `screening_run.html`, `_screening_confirm.html`.
- `app/config/tenants.py`: nothing new (the masking profile exists; scoring is not per tenant).
- `app/settings.py`, `docker-compose.yml` (`AI_SCORING_LIVE`, `SCORING_CAP_USD`, `OPENROUTER_URL`, `OPENROUTER_API_KEY`,
  `MIGRATIONS_MAX: "014"`), `.env.example` (bare `OPENROUTER_API_KEY=`).
- `fixtures/screening/` (new): six injection CVs (EN/VI × ignore, fake JSON, fake system) and a `README.md` saying they are
  never seeded.
- Tests (new): `test_screening_criteria.py`, `test_screening_runs.py`, `test_standin_scorer.py`, `test_screening_validate.py`,
  `test_spend_ledger.py` (incl. the race), `test_openrouter_adapter.py`, `test_screening_worker.py`,
  `test_screening_isolation.py`, `test_prompt_injection.py`, `test_screening_pages.py`. Changed: `conftest.py` (socket guard
  for OpenRouter hosts, fake-endpoint mode fixture, injection fixture loader), `pii_scan.py` (+ `sim_openrouter_requests`),
  `scan_logs.py` (`sk-or-`), `test_no_core_branching.py` (+ "openrouter", "anthropic", "deepseek"), `test_adapters_no_db.py`
  (+ `app/adapters/scoring/`), `test_cv_text_paths.py` (worker path through `mask()` only), `test_tenant_guard.py`,
  `test_pod_guard.py`, `test_zz_no_pii_in_events.py` (new events).
- `scripts/proof_15.sh` (new), `scripts/run_proofs.sh` (+ 15), `scripts/live_smoke_15.sh`, `scripts/live_calibrate_15.sh` (new).
- `CLAUDE.md` / `.claude/rules/core.md`: a "Scoring and spend" block (reserve before every live call, release in
  `finally`, no transaction or lock during a model call, only `mask(purpose="model")` text in a request), shown at C-15-004's STOP.

## Order and risks
1. **C-15-001 tests and fixtures fail first** — risk: the tests import modules that don't exist yet, so every test would
   fail on import, not "for the right reason". Each test file imports inside its tests (or uses `importorskip`-free
   `pytest.fail` with a message), so the failure names the missing behaviour. The socket guard goes in `conftest.py` now,
   so AC-15-05 bites from the first card.
2. **C-15-002 migration 015** — risks: the candidate-visibility policy's `exists` subquery runs under the caller's RLS on
   `candidates` (that is the point; a test as the recruiter proves it); the worker's `system` role must see L9 rows to write
   `not_screened`; `scoring_budget()` as `security definer` needs a fixed `search_path`; the guard tests need every new policy
   in the `nullif(...)` form. Ceiling: with `"014"` the demo DB has no screening tables, so the requisition page (proof_10)
   must not query them: the screening section reads through one helper that returns "not available" when
   `to_regclass('screening_runs')` is null (removed at PROOF with the ceiling).
3. **C-15-003 port, stand-in, pure checks, detection** — risks: detection false positives on ordinary CV lines ("System: Linux", "Đánh giá" as a duty) only remove evidence (AC-15-34), but too wide a list could make many CVs "insufficient evidence": proof_15 reports the flagged share over the fixture CVs; the stand-in must be byte-stable (no set iteration order, no locale);
   the pytest guard must trip even if a test sets `AI_SCORING_LIVE=1`.
4. **C-15-004 spend ledger (Opus)** — risks: the race test must truly interleave two connections and show the wait
   (`pg_blocking_pids` on the ledger row), like `test_placement_lock.py`; settle and sweep must not both close one
   reservation (conditional update on status); `numeric`, never float, for money.
5. **C-15-005 adapter + fake endpoint (Opus)** — risks: the worst case must be computed on the **exact bytes sent** (build
   the body once, measure, send those bytes); the nonce tag neutralising; the key must never reach a log (httpx errors carry
   the URL, not headers, but the adapter maps every exception to a code anyway); `402` vs `429` mapping.
6. **C-15-006 worker scoring (Opus)** — risks: no transaction open during the call (three short transactions: claim +
   reserve, call, store + cache + settle, the result row first: lock ranks 8 → 9 → 10); the outbox lease (1–2 s) is shorter than a live call, so the result-row claim is what
   prevents a double call (AC-15-23); `cap_reached` must end the outbox row `done`, not `Retry`; no new lock ranks (no row
   lock on `candidates`: `mask()` only reads).
7. **C-15-007 pages (Sonnet; tests already written)** — risks: htmx 4 polling markup (read the htmx 4 docs); every error
   fragment returned deliberately; criteria values never echoed in a refusal; pages find elements by `data-*`.
8. **C-15-008 proof_15 + reruns** — risk: templates changed, so every proof (01–03, 05–10, 15) reruns before merge.
9. **C-15-009 live scripts (Opus, money)** — risk: a script bug spends real money: each script's budget check runs before
   every call, the DB cap stays the hard stop, and the scripts are never in `run_proofs.sh`. Calibration loads the test DB
   only.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-15-001 | Acceptance tests from SPEC-15 + injection fixtures + socket guard (fail first) | all | the new tests run and fail for the right reason; the rest of the suite still passes | done | opus |
| C-15-002 | Migration 015, grants, RLS (reservations per tenant, A11), ledger, `scoring_budget()`, compose ceiling, env | 01, 22, 37 (RLS), (12–14 tables) | `test_screening_isolation.py`, guard and migration tests pass; demo DB starts at ceiling 014 | done | opus |
| C-15-003 | `ScoringPort`, `StandInScorer`, selector + pytest guard; criteria checks, chunks, validate, band; suspicious-line detection (FR-15-25) | 05, 06, 07, 08, 09, 10 (validate part), 33, 34 | their tests pass | done | opus |
| C-15-004 | Spend: cap, worst, reserve, settle (overrun, no usage), release, sweep + `worker.sweep_once` (per-tenant loop); core rules block | 12, 13, 14, 16, 17, 18, 37 | `test_spend_ledger.py` passes incl. the race with the wait shown | done | opus |
| C-15-005 | Fake OpenRouter in `sims`; `OpenRouterScorer` (pinned body, `cv_data` block, error mapping) | 10, 13, 15, 29, 30, 31 | `test_openrouter_adapter.py`, `test_prompt_injection.py` pass | done | opus |
| C-15-006 | `start_run` (candidate ids selected under the requester's RLS, stored on the run); worker `screening.score` (claim, L9, mask, cache, spend, store; scores only the stored list); events; migration 016 (`citations_bad_length`, `halted_reason`); the three routes in minimal form (criteria POST, start/preview with count and estimate, plain run page with `data-*` markers and fixed messages; Hoang at C-15-005 STOP) | 04, 11, 19, 20, 21, 23, 24, 35, 36 | `test_screening_worker.py`, `test_screening_runs.py`, PII and events scans pass | done | opus |
| C-15-007 | Pages on the C-15-006 routes: confirm panel layout, filter and sort by criterion, polling, template polish, past-runs list (per-criterion "Insufficient evidence"; no "try again" on `malformed_output`) | 01, 02, 03, 10 (page part), 22, 25 | `test_screening_pages.py` passes; human checks H-15-007-1…3 (run after C-15-008 lifts the ceiling) | done | sonnet |
| C-15-008 | `proof_15.sh` (stand-in, 50 CVs, re-run hit rate, timings) + all proofs rerun | 26, 28 | `scripts/run_proofs.sh`: every proof N passed, 0 failed | done | sonnet |
| C-15-009 | `live_smoke_15.sh`, `live_calibrate_15.sh --model` (test DB, injection section) | 27, 32 | refusal without flag/key shown; Hoang runs both live (H-15-009-1, 2) | todo | opus |

## Trace check
- [x] Every AC has at least one card (AC-15-01…37; 35–37 from the SPEC-15 change log).
- [x] Every card names its ACs.
- [x] C-15-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md: httpx only, no SDK or new dependency; the core names
  no tenant or vendor; outbound adapter without a DB connection; worker through the outbox; RLS + FORCE on every tenant
  table; no new lock rank; ceiling until PROOF.
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py`, word list extended with the vendor names).

## Human checks
### C-15-007 Pages (steps: `docs/plan/cards/C-15-007.md`, "Human checks")
- **H-15-007-1** As the Silico Pod A recruiter: add 3 criteria to a seat requisition, filter the pool (skill), see the exact
  count and "Stand-in scorer: no cost, not AI", start, watch the run fill in, filter by criterion 2 ≥ 50, sort by it.
  ACs: AC-15-01, 03, 25.
  Result:
- **H-15-007-2** As the Carbon Bank HR exec: a run that includes the L9 candidate shows "Not screened: confidential
  candidate" for them; as the recruiter the same filters show one candidate fewer. ACs: AC-15-20.
  Result:
- **H-15-007-3** As Silico Pod B: open Pod A's run URL → 404; the event console shows no band, score or criterion.
  ACs: AC-15-22, 24.
  Result:
### C-15-009 Live scripts (steps: `docs/plan/cards/C-15-009.md`, "Human checks")
- **H-15-009-1** Hoang puts `AI_SCORING_LIVE=1` and the key in `.env.live` (never `.env`), runs `live_smoke_15.sh`: 1–2 CVs scored with quotes,
  cost printed, under $0.25, ledger before/after. ACs: AC-15-27.
  Result: Dec 8, Hoang: pass. deepseek/deepseek-v4.1-flash-1017, 2 CVs (1 senior, 1 junior) both scored band A (75, 78) with exact VI/EN quotes on all 3 criteria; cost $0.000257 in total (budget $0.25); ledger 0 → 0.000257, none reserved; latency 3,102 / 2,636 ms; key limit_remaining 9.99998 of 10. (An earlier run with a non-course key and the Haiku body: both calls http_4xx, $0, which led to the C-15-009 model change.)
- **H-15-009-2** Hoang runs `live_calibrate_15.sh` (DeepSeek Flash; `--model` accepts only ids from `MODELS`): cost per
  evaluation ≤ $0.08, pass-2 hit rate ≥ 80%, senior vs junior bands, injection section. ACs: AC-15-27, 32.
  Result:
- **H-15-Q2** The OpenRouter key's own limit. ACs: none (SPEC Q2).
  Result: Dec 8, Hoang: the course key has a fixed $10 limit (one-time, no top-up); the ~$6 outside limit is dropped (SPEC-15 change log at C-15-009).

## PROOF log
(Results of the Human checks are copied in here with their dates.)

- **Dec 8, C-15-008:** the ceiling is lifted. `MIGRATIONS_MAX: "014"` is gone from `docker-compose.yml` (earlier lines in this PLAN
  describe it as it was), the worker's "skip if no ledger table" sweep shortcut is gone, and 015 + 016 are on the demo DB.
  Opus review of that change: a failing sweep is now logged and skipped (it used to stop the whole pass, every tenant's
  outbox included); `age_sec` is capped at the event bound (an old reservation made the sweep roll back on every loop); an
  empty sweep takes no transaction id. Tests: the four new ones at the end of `test_spend_ledger.py`.

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-15-01 | | |
| AC-15-02 | | |
| AC-15-03 | | |
| AC-15-04 | | |
| AC-15-05 | | |
| AC-15-06 | | |
| AC-15-07 | | |
| AC-15-08 | | |
| AC-15-09 | | |
| AC-15-10 | | |
| AC-15-11 | | |
| AC-15-12 | | |
| AC-15-13 | | |
| AC-15-14 | | |
| AC-15-15 | | |
| AC-15-16 | | |
| AC-15-17 | | |
| AC-15-18 | | |
| AC-15-19 | | |
| AC-15-20 | | |
| AC-15-21 | | |
| AC-15-22 | | |
| AC-15-23 | | |
| AC-15-24 | | |
| AC-15-25 | | |
| AC-15-26 | | |
| AC-15-27 | | |
| AC-15-28 | | |
| AC-15-29 | | |
| AC-15-30 | | |
| AC-15-31 | | |
| AC-15-32 | | |
| AC-15-33 | | |
| AC-15-34 | | |
| AC-15-35 | | |
| AC-15-36 | | |
| AC-15-37 | | |
