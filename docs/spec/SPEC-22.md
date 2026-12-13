# SPEC-22: Guarded live AI on the hosted demo

**Status:** Approved (Dec 13, Hoang: sim-or-live start rule + AC-22-14; N = 3 per run; cap_reached retryable; key only in the worker)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** INTENT-22

Decisions approved by Hoang on Dec 13: fallback after 3 consecutive failures per run; `cap_reached` retryable after the day turns over or the cap is raised; the key only in the worker container.

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-22-01 | **Prod start rule** (app and worker, at start-up). Prod runs in one of two modes, chosen only by the env: **sim** (`AI_SCORING_LIVE` unset or `0`, `AI_SCORING=sim`), which needs no key and no caps (today's hosted demo), or **live** (`AI_SCORING_LIVE=1`). **Only in live mode** must both of these hold, or the app and the worker refuse to start: `SCORING_CAP_USD` set explicitly (no compose default in prod), a number > 0 and ≤ the $5.00 hard cap; `SCORING_DAILY_CAP_USD` set explicitly, > 0 and ≤ `SCORING_CAP_USD`. The worker also needs `OPENROUTER_API_KEY` present and not a placeholder (FIX-07's rule plus `dummy`, `placeholder`, `example`). The message names the variable, never a value. **Switching back to sim is an env change plus recreating `app` and `worker`** (`dc up -d app worker`), with no code, DB or migration step: with the flag off, a key left in `.env.prod` is never used (no `OpenRouterScorer` is built). The worker prints one warning naming `OPENROUTER_API_KEY` as unused, and `check_env_prod.sh` shows it as `present, unused: remove it` (a warning, not a failure). | OUT-22-01 |
| FR-22-02 | **Key only in the worker.** In prod the key reaches the `worker` container only (`app`, `init` and `sims` get none). The app knows it is live from the flag and the caps, and builds requests for the estimate without a key. | OUT-22-01 |
| FR-22-03 | **Daily cap in the database.** The single ledger row gains today's ICT date and today's spend + holds. `spend.reserve()` stays one conditional UPDATE and now also requires `today's spend + holds + worst ≤ daily cap` (the day rolls over to 0 at 00:00 Asia/Ho_Chi_Minh inside the same UPDATE). Settle and release adjust today's figure only for a reservation made on the ledger's current day. Outside prod with no `SCORING_DAILY_CAP_USD`, the daily cap equals the total cap, so nothing else changes. | OUT-22-01 |
| FR-22-04 | **The totals survive `seed --reset`.** `--reset` reads the ledger before dropping the schema and writes it back after migrating: total spent (+ any open holds, counted as spent: fail closed), the day and today's figure. `--reset-hires` and `--demo-pack` never touch the ledger. | OUT-22-01 |
| FR-22-05 | **Over a cap = paused.** A refused reservation keeps today's `cap_reached` result and its `scoring_cap_reached` event, which gains `cap`: `daily` or `total`. `cap_reached` rows become retryable, like `ai_paused` ones (Retry after the day rolls over or the cap is raised). While either cap has less left than one minimum call, every internal page shows a non-dismissible banner `data-banner="ai-cap"`: *"AI screening paused: the AI spend limit is reached. Nothing more is spent; CVs can be retried later."* (no amounts, so it obeys Silico's FinOps rule). Never a silent switch to the simulator. | OUT-22-01 |
| FR-22-06 | **Fallback after N consecutive provider failures (N = 3, per run).** On a live run, each provider failure (`timeout`, `connect_error`, `connection_lost`, `http_5NN`, `malformed_output`) adds 1 to the run's counter, and a usable live answer resets it to 0. When it reaches N, the run is marked fallback (once, atomically) and `scoring_fallback_engaged` is emitted (`run_id`, `failures`, `code`). From then on, every remaining CV of that run is scored by `SimScorer`, including the one whose failure tripped it (it doesn't end `failed`), and any later Retry of the run as well. Halt codes (401/402/403), `http_429`, the cap and the kill-switch never trigger it. | OUT-22-02 |
| FR-22-07 | **Labelled.** An evidence card scored by the fallback on a live run says **"Scored by fallback model"** (`data-fallback`). The run page shows a banner `data-run-fallback`: *"The live model failed N times in a row; the rest of this run was scored by the fallback model."* The cost of those rows is 0 and no reservation is made for them. | OUT-22-02 |
| FR-22-08 | **Kill-switch unchanged.** Switching AI off halts a live or fallback run exactly as today (`ai_paused`, 0 further requests to either model). | OUT-22-01, 02 |
| FR-22-09 | **Spend pill and Inspector** (same visibility as row 21: FDE Inspector on): *Platform AI spend (all clients): today $x / $daily · total $y / $total*. Tone follows the tighter of the two. The Inspector cost view lists spent, held, remaining today and remaining in total. The Start confirm panel's "remaining budget" is the smaller of the two remainders. | OUT-22-03 |
| FR-22-10 | **Pre-runs on the simulator.** `seed --demo-pack --start-runs` (`demo_reset.sh`, deploys) always starts its runs with `SimScorer` when live is on, and records `sim-v1` as their model. Only a person pressing Start makes a live run. The worker scores each run with the scorer its `model_code` names: the live model → live (or sim once in fallback), `sim-v1` → sim, `standin-v1` → stand-in. | OUT-22-03 |
| FR-22-11 | **Deploy checks.** `check_env_prod.sh`: with `AI_SCORING_LIVE=1`, the key shows `ok / EMPTY / PLACEHOLDER / SHORT` (never the value) and both caps are shown and range-checked. With the flag off, a key present is still an error. `.env.prod.example` gains `AI_SCORING_LIVE=0`, `SCORING_CAP_USD=3.00`, `SCORING_DAILY_CAP_USD=0.50` and a commented `# OPENROUTER_API_KEY=` line. `proof_deploy.sh` section 6 becomes "live is guarded": it starts with a fake key and no caps and is refused; it starts with a placeholder key and is refused; it starts with a fake key and caps, and the app is healthy, the app container has no key, the worker is running, and the pre-runs are `sim-v1`. It never presses Start. | OUT-22-01, 03 |
| FR-22-12 | **RUNBOOK** new section: add the key over SSH (`nano .env.prod`, `chmod 600 .env.prod`, `check_env_prod.sh`, recreate `app` and `worker`), set or change the caps, check the result (pill, one Start, events), and remove the key after Dec 19 (delete the lines, set the flag to 0, recreate, confirm the worker has no key without printing it). | OUT-22-01 |
| FR-22-13 | **ADR-2026-002 amendment (Dec 13):** prod may run live under FR-22-01's gate; the key may live in `.env.prod` on the server (worker only) as well as `.env.live`; there is a daily cap; on provider failure, a labelled, evented fallback to the simulator is allowed (not at a cap). | all |

## Data
- Migration `038_live_ai_guard.sql`:
  - `scoring_ledger`: `+ day_ict date not null default (now() at time zone 'Asia/Ho_Chi_Minh')::date`, `+ day_usd numeric(10,6) not null default 0 check (day_usd >= 0)` (today's spend + holds). No RLS change (worker-only, as today). `scoring_budget()` is replaced by `scoring_budget_v2()` (definer, same grants) returning `spent_usd, reserved_usd, day_ict, day_usd`; the old function stays for anything still calling it.
  - `scoring_reservations`: `+ day_ict date` (the ledger day it was counted on), so settle and release adjust today only for today's holds.
  - `screening_runs`: `+ live_failures int not null default 0 check (live_failures >= 0)`, `+ fallback_at timestamptz`. Existing RLS covers them. The worker already updates runs, so it gets `update` on these two columns only if it lacks it.
- `screening_results`: no change (`model_code` per row already tells sim-v1 from the live model).
- Events allowlist: `scoring_fallback_engaged` {run_id (uuid), failures (count ≤ 100), code (FAILURE_CODES)}; `scoring_cap_reached` + `cap` ∈ {daily, total}.
- Lock order: the run's counter update comes last in its transaction (rank 14, `note_locks`), after result → reservation → ledger.

## Flows
1. Happy: a person presses Start → the app plans with the live model (no key in the app) → the run is recorded with the live `model_code` → the worker reserves (total and daily both fit) → it calls DeepSeek with masked text → settles → the card shows the score → the pill moves.
2. Daily cap: a reservation that would pass $0.50 today is refused → `cap_reached` + event `cap=daily` → banner → the next CVs are refused too (0 requests) → after 00:00 ICT, Retry on the run scores them.
3. Fallback: 3 provider failures in a row → `fallback_at` set, `scoring_fallback_engaged` → the tripping CV and the rest go through `SimScorer` → labelled cards and a run banner.
4. Deploy or reset: `demo_reset.sh` → `--reset` keeps the ledger → the pack's runs are `sim-v1` → $0 spent.
5. Bad config: flag on and a cap missing or the key a placeholder → the app or worker exits at start-up, naming the variable.

## API contract
No new endpoint. Changed responses: the top-bar pill and Inspector text (FR-22-09), the banners (FR-22-05, 07), the evidence card label (FR-22-07). `POST /requisitions/{id}/screenings/{run_id}/retry` now also retries `cap_reached` rows.

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input: a cap not a number, ≤ 0, daily > total, total > $5.00 | now | Prod: refuse to start (names the variable). Dev: today's rule (above the hard cap is ignored with a log line). |
| Duplicates: Start twice | now | Unchanged: the same unfinished run is returned. |
| Two people at once / two workers reserving | now | One conditional UPDATE on the ledger row: neither cap can be passed (race test with `pg_blocking_pids`, like AC-15's). Two failures racing on one run: the counter is an atomic `+1 … returning`, and only the update that sets `fallback_at` emits the event. |
| Midnight during a call | now | The hold was counted on yesterday; settling it doesn't touch today's figure; the total is always exact. |
| Failure and retry | now | Provider failures fall back after N; halt codes still halt; a worker killed mid-call is swept (counted in full, total and day). |
| `--reset` with open holds | now | Restored as spent (fail closed). |
| Permissions | now | Pill and Inspector unchanged (Inspector only); the banner has no amounts; the key is never in the app, sims, logs, events, errors or URLs. |
| Money / time | now | Decimal and numeric, rounded up; the day is in ICT. The DB's $9.99 absolute ceiling is unchanged. |
| Key leaks through `docker compose config` or `ps` | later | It is visible to anyone with root on the server (operator only). Backlog stub if Hoang wants Docker secrets. |

## Security
- The key is never read, printed or asked for by Claude. It is typed by Hoang into `.env.prod` (600) on the server and reaches only the worker's environment. Every message names variables only. `tests/scan_logs.py` and the existing outbound-body PII scan stay on.
- Only masked text leaves (unchanged); OpenRouter keeps `data_collection: deny` and `max_price`.
- Three stops still stand under the server caps: the $5.00 code cap, the DB's $9.99 ceiling and the key's own $10 limit.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-22-01 | Prod with the flag on refuses to start (app and worker, exit 2 or startup failed) for each of: no total cap; no daily cap; daily > total; total > 5; worker with no key; worker with a placeholder key. The fake key's text never appears in the output. Flag on, a fake real-looking key and both caps → both start. Prod with `AI_SCORING=sim`, the flag off, and no key and no caps → both start (today's demo is unchanged). | FR-22-01 |
| AC-22-02 | On the deploy-proof stack with live on: `app`, `init` and `sims` have no `OPENROUTER_API_KEY` value; the worker has one (checked as present or absent, never printed). | FR-22-02 |
| AC-22-03 | Ledger at daily cap − a little: two concurrent reservations, exactly one gets through; the day figure never passes the daily cap. The same for the total. Day rollover: yesterday's day_usd at the cap → today's first reservation fits. | FR-22-03 |
| AC-22-04 | Spend recorded, then `seed --reset` → the ledger shows the same total and day figure, and open holds are counted as spent. | FR-22-04 |
| AC-22-05 | At a cap: 0 requests reach the fake endpoint; result `cap_reached`; event with `cap`; the `ai-cap` banner appears for a CB recruiter and a Silico recruiter, with no `$` in it; Retry after lowering the day figure scores the row. | FR-22-05 |
| AC-22-06 | The fake endpoint answers 3 × 500 (and separately 3 × malformed): the run's next CVs reach the sims endpoint, not the live one; exactly one `scoring_fallback_engaged`; no row ends `failed`; those rows are `sim-v1`, cost 0, with no reservation. 2 failures then a success: no fallback (the counter resets). A 401 still halts and never falls back. | FR-22-06 |
| AC-22-07 | A fallback card shows "Scored by fallback model" (`data-fallback`); the run page shows `data-run-fallback`; a non-fallback live card shows neither. | FR-22-07 |
| AC-22-08 | Kill-switch off during a live run and during a fallback run: 0 further requests to either endpoint, rows `ai_paused`. | FR-22-08 |
| AC-22-09 | The pill's `data-day-usd`, `data-day-cap-usd`, `data-spent-usd` and `data-cap-usd` equal the ledger and the env; it is absent with the Inspector off; the confirm panel's remaining amount = min(daily left, total left). | FR-22-09 |
| AC-22-10 | With live on, `seed --demo-pack --start-runs` creates runs with `model_code = sim-v1` and 0 requests to the live endpoint; a Start by a person records the live model. | FR-22-10 |
| AC-22-11 | `check_env_prod.sh` against crafted files: flag on + key ok + caps ok → ok; each bad case → the right status and exit 1; the key's value never printed. `proof_deploy.sh` 0 FAIL with its new section 6. | FR-22-11 |
| AC-22-12 | RUNBOOK section present; every command in it is the project's (`dc …`, `-p ats-fullapp`); no step prints the key. Human check H-22: Hoang adds the key on the server, presses Start once, sees a real score and the pill move. | FR-22-12 |
| AC-22-14 | **Switch back to sim by env only:** on the deploy-proof stack running live (fake key, caps), set `AI_SCORING_LIVE=0` and recreate `app` and `worker` with the key line still present → both start; a Start makes a `sim-v1` run; 0 requests to the live endpoint; the worker log names `OPENROUTER_API_KEY` as unused, without its value. Then removing the key line and recreating → no warning. No migration, reseed or code change between the steps. | FR-22-01 |
| AC-22-13 | ADR-2026-002 carries the Dec 13 amendment; CLAUDE.md's ScoringPort line says prod may run live behind the gate. | FR-22-13 |
