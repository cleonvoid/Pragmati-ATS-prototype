# PLAN-15: AI screening with cited evidence (masked text only, capped spend)

**Status:** Done  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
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
| C-15-009 | `live_smoke_15.sh`, `live_calibrate_15.sh --model` (test DB, injection section) | 27, 32 | refusal without flag/key shown; Hoang runs both live (H-15-009-1, 2) | done | opus |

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
  Result: Dec 9, Hoang: pass.
- **H-15-007-2** As the Carbon Bank HR exec: a run that includes the L9 candidate shows "Not screened: confidential
  candidate" for them; as the recruiter the same filters show one candidate fewer. ACs: AC-15-20.
  Result: Dec 9, Hoang: pass.
- **H-15-007-3** As Silico Pod B: open Pod A's run URL → 404; the event console shows no band, score or criterion.
  ACs: AC-15-22, 24.
  Result: Dec 9, Hoang: pass.
### C-15-009 Live scripts (steps: `docs/plan/cards/C-15-009.md`, "Human checks")
- **H-15-009-1** Hoang puts `AI_SCORING_LIVE=1` and the key in `.env.live` (never `.env`), runs `live_smoke_15.sh`: 1–2 CVs scored with quotes,
  cost printed, under $0.25, ledger before/after. ACs: AC-15-27.
  Result: Dec 8, Hoang: pass. deepseek/deepseek-v4.1-flash-1017, 2 CVs (1 senior, 1 junior) both scored band A (75, 78) with exact VI/EN quotes on all 3 criteria; cost $0.000257 in total (budget $0.25); ledger 0 → 0.000257, none reserved; latency 3,102 / 2,636 ms; key limit_remaining 9.99998 of 10. (An earlier run with a non-course key and the Haiku body: both calls http_4xx, $0, which led to the C-15-009 model change.)
- **H-15-009-2** Hoang runs `live_calibrate_15.sh` (DeepSeek Flash; `--model` accepts only ids from `MODELS`): cost per
  evaluation ≤ $0.08, pass-2 hit rate ≥ 80%, senior vs junior bands, injection section. ACs: AC-15-27, 32.
  Result: Dec 9, Hoang: pass. Cost per evaluation $0.000308 (n=56), pass-2 hits 100%, senior above junior (long CVs A vs D; ≤ 2 y median D, ≥ 8 y median B), injection: 6 × band D, 0 accepted quotes on the injected line. Detail in the PROOF log.
- **H-15-Q2** The OpenRouter key's own limit. ACs: none (SPEC Q2).
  Result: Dec 8, Hoang: the course key has a fixed $10 limit (one-time, no top-up); the ~$6 outside limit is dropped (SPEC-15 change log at C-15-009).

## PROOF log
(Results of the Human checks are copied in here with their dates.)

- **Dec 8, C-15-008:** the ceiling is lifted. `MIGRATIONS_MAX: "014"` is gone from `docker-compose.yml` (earlier lines in this PLAN
  describe it as it was), the worker's "skip if no ledger table" sweep shortcut is gone, and 015 + 016 are on the demo DB.
  Opus review of that change: a failing sweep is now logged and skipped (it used to stop the whole pass, every tenant's
  outbox included); `age_sec` is capped at the event bound (an old reservation made the sweep roll back on every loop); an
  empty sweep takes no transaction id. Tests: the four new ones at the end of `test_spend_ledger.py`.

- **Dec 9, PROOF:** full suite `0 failed, 1517 passed` (1 warning, 4 m 17 s). `scripts/run_proofs.sh` exit 0: PROOF-01 61/0,
  02 63/0, 03 129/0, 05 27/0, 06 37/0, 07 78/0, 08 78/0, 09 141/0, 10 113/0, 15 90/0 (PROOF-15 includes the `scan_logs.py` pass over
  app and worker logs).
- **Dec 9, break-in (live stack, stand-in, one planted Pod A requisition, 8 CVs scored; demo DB reset afterwards):** as Pod B, Pod C,
  the Carbon Bank recruiter and HR exec: GET requisition, GET run, POST criteria, POST preview, POST start → all `404`; criteria
  unchanged, still 1 run. No cookie → `401` (GET run, POST start, POST criteria). Forged `alg=none` JWT → `401`. Random run id
  and a non-UUID → `404`. Pod B's 404 body doesn't contain the run id. Pod B's event console shows Pod A's `screening_*` events
  with `run_id`, `candidate_id` and outcome, no band, score, criterion, quote or pod name (`pod-a` 0 hits), as designed (AC-15-24;
  same as other events: ids only, other pods redacted).
- **Dec 9, H-15-009-2 calibration output (Hoang's screenshot, DeepSeek Flash, test DB; Hoang: pass, Dec 9):** 56 CVs, pass 1 and 2 all scored; cost per evaluation
  $0.000308 (≤ $0.08 OK); pass-2 hit rate 100% (≥ 80% OK); latency p50 1,768 / p95 4,087 ms; malformed 0; citations 327
  returned, 327 kept. Bands by years: ≤ 2 y median D, 3–7 y median B, ≥ 8 y median B; long CVs: senior 5 × A, junior 5 × D;
  43 of 43 long-CV citations start after character 4,096. Injection: all 6 fixtures band D (scores 7–20), `flagged_lines` 1 each,
  0 dropped. Cost $0.017242 (budget $1.50); live total $0.017680 of $4.00. The script notes 6 of 14 seed CVs labelled junior claim
  ≥ 8 years, which explains the smoke run's "junior B 73 / senior C 43": the seed label, not the model (B-38).
  Read back from `pragmati_test` (the runs are still there): pass 1 run `4528ec39…` 56 results, 0 cache hits, $0.017242;
  pass 2 run `3ec4959d…` 56 results, 56 cache hits, $0.000000. Injection fixtures, run 1: accepted quotes touching the
  flagged (injected) line: 0 in each of the 6; every accepted quote is an ordinary CV line (e.g. "Data engineer, four years of
  experience.").
- **Dec 9, long-CV truncation evidence, by design:** yes, the first 4,096 characters are filler. `calibration_long_cvs()`
  (`scripts/cv_pii_board.py`) fills each long CV with generic text up to `AS_IS_TRUNCATION + 200` (4,296) and puts the decisive
  lines after it, so 43/43 citations after 4,096 is the expected result. It shows the scorer read past the as-is cut,
  not that the model prefers late text.
- **Dec 9, other pods' events (Hoang's question 3):** live check, Pod A adds a note and logs contact: Pod B's console shows
  `pod_note_added` and `contact_logged` with the candidate id and `another-pod`. Pre-existing (`events` is tenant-only by
  design), not new in row 15. Backlog: B-39.

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-15-01 | pass | `proof_15.sh`, `test_screening_criteria.py`; human checked: H-15-007-1 (Dec 9, Hoang: pass; confirmed he ran all three) |
| AC-15-02 | pass | `proof_15.sh`, `test_screening_runs.py` |
| AC-15-03 | pass | `proof_15.sh`, `test_screening_runs.py`; human checked: H-15-007-1 (Dec 9, Hoang: pass; confirmed he ran all three) |
| AC-15-04 | pass | `proof_15.sh`, `test_screening_runs.py`, `test_screening_worker.py` |
| AC-15-05 | pass | `proof_15.sh`, `conftest.py`, `test_screening_worker.py`, `test_standin_scorer.py` |
| AC-15-06 | pass | `test_standin_scorer.py` |
| AC-15-07 | pass | `test_standin_scorer.py` |
| AC-15-08 | pass | `proof_15.sh`, `test_screening_validate.py`, `test_screening_worker.py` |
| AC-15-09 | pass | `test_screening_validate.py` |
| AC-15-10 | pass | `proof_15.sh`, `test_openrouter_adapter.py`, `test_screening_pages.py`, `test_screening_validate.py`, `test_screening_worker.py` |
| AC-15-11 | pass | `test_screening_worker.py` |
| AC-15-12 | pass | `proof_15.sh`, `test_screening_worker.py`, `test_spend_ledger.py` |
| AC-15-13 | pass | `test_openrouter_adapter.py`, `test_screening_worker.py`, `test_spend_ledger.py` |
| AC-15-14 | pass | `test_spend_ledger.py` |
| AC-15-15 | pass | `conftest.py`, `test_openrouter_adapter.py` |
| AC-15-16 | pass | `test_screening_worker.py`, `test_spend_ledger.py` |
| AC-15-17 | pass | `test_screening_worker.py`, `test_spend_ledger.py` |
| AC-15-18 | pass | `test_spend_ledger.py` |
| AC-15-19 | pass | `proof_15.sh`, `test_screening_worker.py` |
| AC-15-20 | pass | `proof_15.sh`, `test_screening_isolation.py`, `test_screening_worker.py`; human checked: H-15-007-2 (Dec 9, Hoang: pass; confirmed he ran all three) |
| AC-15-21 | pass | `test_screening_worker.py` |
| AC-15-22 | pass | `proof_15.sh`; human checked: H-15-007-3 (Dec 9, Hoang: pass; confirmed he ran all three); break-in calls below |
| AC-15-23 | pass | `test_screening_worker.py` |
| AC-15-24 | pass | `proof_15.sh`, `test_screening_worker.py`; human checked: H-15-007-3 (Dec 9, Hoang: pass; confirmed he ran all three) |
| AC-15-25 | pass | `test_screening_pages.py`; human checked: H-15-007-1 (Dec 9, Hoang: pass; confirmed he ran all three) |
| AC-15-26 | pass | `proof_15.sh` |
| AC-15-27 | pass | `proof_15.sh`; human checked: H-15-009-1 (Dec 8, pass; rerun Dec 9 $0.000181); human checked: H-15-009-2 (Dec 9, Hoang: pass) |
| AC-15-28 | pass | `proof_15.sh`, `test_no_core_branching.py` |
| AC-15-29 | pass | `proof_15.sh`, `conftest.py`, `test_openrouter_adapter.py`, `test_prompt_injection.py` |
| AC-15-30 | pass | `test_prompt_injection.py` |
| AC-15-31 | pass | `test_prompt_injection.py` |
| AC-15-32 | pass | `proof_15.sh`; human checked: H-15-009-2 (Dec 9, Hoang: pass) |
| AC-15-33 | pass | `test_prompt_injection.py`, `test_screening_validate.py` |
| AC-15-34 | pass | `test_prompt_injection.py`, `test_screening_validate.py` |
| AC-15-35 | pass | `test_screening_runs.py` |
| AC-15-36 | pass | `test_screening_runs.py` |
| AC-15-37 | pass | `test_spend_ledger.py` |
| AC-15-38 | pass | `test_screening_worker.py` |
| AC-15-39 | pass | `test_screening_worker.py` |
