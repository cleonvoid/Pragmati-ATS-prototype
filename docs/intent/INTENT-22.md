# INTENT-22: Guarded live AI on the hosted demo

**Status:** Approved (Dec 13, Hoang, with SPEC-22 changes)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 22 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** CB-F4, SI-F4 (AI screening, shown live) · [ADR-2026-002](../adr/ADR-2026-002.md) (amended by this row)
**Size & mode:** Feature (money + secrets + outside service), **fast lane** (INTENT + SPEC in one STOP; PLAN and PROOF keep their own). **Opus** throughout (spend ledger, migration, secrets, worker failure path). **Branch:** `feat/22-live-ai` from `full-app`.

## Problem
- PRB-22-01: The hosted demo (`DEPLOY_ENV=prod`) refuses to start with a live AI flag or key, so every score a viewer sees there comes from the simulator. The demo can't show the real model on real (masked) CVs, which is the point of row 15.
- PRB-22-02: The only spend guard is one total cap ($5.00 hard, env may lower it). On a public URL that runs for days, one busy day could use the whole budget, and `seed --reset` (every demo reset) drops the schema, so the ledger starts again at $0 and the total cap stops being a total.
- PRB-22-03: When the provider times out, answers 5xx or sends malformed output, each CV ends `failed` after 3 tries. In front of an audience a provider hiccup leaves a run of red rows.

## Who it's for
- **Hoang, the operator:** puts the key on the server himself and must be sure it can't spend more than he set, can't leak, and comes off cleanly after Dec 19.
- **Demo viewers (graders, classmates) pressing Start:** see real model scores, or a run that is clearly labelled when the fallback scored it.

## Outcome
- OUT-22-01 (← PRB-22-01, 02): The hosted demo runs live AI only when the flag, a real key and both caps ($3.00 total, $0.50 a day) are set. The caps are enforced in the database before every call and survive demo resets. Over a cap the run pauses with a clear banner and nothing more is spent.
- OUT-22-02 (← PRB-22-03): A run that hits N consecutive provider failures finishes on the simulator. Each card it scored says "Scored by fallback model", and an event records the switch.
- OUT-22-03 (← PRB-22-02): The operator sees live spend against both caps (spend pill and Inspector). Deploys and resets spend nothing: their pre-runs use the simulator.

## What "better" looks like
- A person presses Start on prats.uspark.space and gets real DeepSeek scores. Spend shows as `today $x / $0.50 · total $y / $3.00`.
- With either cap reached: 0 further provider requests, a banner on every internal page, and the remaining CVs can be retried later.
- The hosted demo still runs on the simulator with no key and no caps; going back from live is an env change and a restart.
- In live mode without the caps, or with a placeholder key, the app and the worker refuse to start, and the message names the variable, never the value.
- The key is only in `.env.prod` (mode 600) and only in the worker container. Removing it is a short RUNBOOK section.

## Out
- A per-tenant budget: there is one key and one platform-wide ledger (row 21).
- A UI to change the caps: they are `.env.prod` values, set over SSH.
- Falling back to the simulator when a cap is reached. That would be silent substitution of the paid path. A cap pauses; only provider failures fall back.
- Live AI in tests or proofs: tests keep the stand-in and the fake endpoint, and `proof_deploy` uses a fake key and never presses Start.
- Moving to a VN-hosted model (ADR-2026-002 residency note stands).
