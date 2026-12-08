# INTENT-15: AI screening with cited evidence (masked text only, capped spend)

**Status:** Approved (Dec 8, Hoang; answers below)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 15 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** CB-F4 (manual CV screening, bypassed AI scan),
SI-F4 (high-volume ingestion, broken AI shortlisting) · ROADMAP-02 Parked CL-5 (trust in review) ·
[ADR-2026-002](../adr/ADR-2026-002.md) "Rules for row 15" · needs row 08 (`mask()`, purpose `model`) and row 10 (requisitions)
**Mode:** full workflow, Opus (personal data, an outside service, money, concurrency). **Branch:** `feat/15-ai-screening` off `full-app`.

## Problem
- **PRB-15-01 (both, truncation):** the as-is extractor cuts every CV at `MAX_CHARS=4096`. Pages 2–4 of a senior bilingual CV
  never reach the model, so 4–9 page architects score under 45% while 1-page juniors score 80–85% (62% of 10-year
  architects at Silico). Recruiters stop trusting the ranking.
- **PRB-15-02 (both, trust):** a bare percentage with no evidence can't be checked, so recruiters open every PDF by hand
  (Carbon Bank: 6 days per requisition, target 2; 15–20 h per vacancy. Silico: 11.5 h per batch, target 1.25 h) and keep
  Pass/Hold/Reject in Excel with no structured reason.
- **PRB-15-03 (both, leaks):** the old vector search ran without RLS. It leaked `exec_band_L9` salary bands to branch
  managers (Carbon Bank's CISO froze AI screening; this blocks a $285K renewal) and other pods' notes (Silico #ZD-89105).
- **PRB-15-04 (Silico, cost):** 11–18 uncached re-runs per batch cost $4.12 per run ($5,850/month) and pull Silico's gross
  margin to 19.4% (floor 65%). Target: ≤ $0.08 per evaluation.
- **PRB-15-05 (prototype, money):** this row makes the first calls to a real paid service. A bug or a loop must not be able
  to spend real money past a small fixed amount, and a refused call must say so rather than look like a result.

## Who it's for
- **The pod recruiter** (Carbon Bank branch recruiter, Silico offshore recruiter) with 5–150 CVs for one requisition, who
  wants a first ordering with reasons they can check, then decides themselves.
- **Carbon Bank's CISO (SH-4) and Silico's CTO**, who lift their veto only if the model never sees personal data, a hidden
  candidate is never scored for someone who can't see them, and one pod's results never reach another pod.
- **Hoang**, who pays for the live calls, and the course graders, who run the demo without a key.

## Outcome
- **OUT-15-01 (← PRB-15-01, 02):** for each candidate in a requisition, screening gives a **band** (and a score behind
  it) against the requisition's criteria, with **cited spans**: verbatim quotes that exist in the masked CV and back
  each criterion. It reads **the whole CV** (split into chunks if it's long), never a cut-off. **It never rejects
  anyone**: it orders and explains; a person decides, and the decision is theirs.
- **OUT-15-02 (← PRB-15-03):** **only `mask()` output with `purpose="model"` ever leaves the system.** If `mask()` returns
  `Withheld`, there is no call and the recruiter sees an explicit reason ("Not screened: …"), never a blank or a guess.
  An `exec_band_L9` candidate is **never sent to the model**, for anyone. Results are **pod-private, like notes**: the
  database refuses them to another pod and another tenant.
- **OUT-15-03 (← PRB-15-05):** scoring sits behind `ScoringPort`. **The default is a deterministic stand-in** (tests,
  proofs, the demo); OpenRouter is used **only** with `AI_SCORING_LIVE=1` and `OPENROUTER_API_KEY` in `.env`. Under
  pytest the live adapter can't be selected, and no test or proof ever calls the real model.
- **OUT-15-04 (← PRB-15-04, 05):** live spend is bounded **in the database**: an atomic reservation of the worst case
  before each call, settled to the real cost after it, released on any error, and a sweep that reclaims reservations
  older than 10 minutes. A **hard cap under $10 is a constant in code**; env can only lower it. At the cap the call
  fails with `scoring_cap_reached` and its event: **never a silent fall-back to the stand-in.**
- **OUT-15-05 (← PRB-15-04):** a **cache** keyed on (masked-text hash, criteria hash, model id, prompt version) makes a
  repeat free: no network, cost 0. **Every** evaluation, hit or miss, emits `token_cost_usd` and `cache_hit` (with
  `latency_ms` and the model as a code).
- **OUT-15-06 (← PRB-15-02, 05):** every failure ends in a visible state, never a fake score:
  OpenRouter **down**, **slow** (timeout) or **rate-limited** (429) → retried per the outbox rules, then "Screening failed,
  try again" with the reason code; **malformed output** → rejected by a schema check; a **cited span that isn't in the
  masked text** → that citation is dropped and counted, and a result with no valid citations is not shown as a band.
  Scoring runs **in the worker, through the outbox**, never inside a web request.
- **OUT-15-07 (live use):** one **opt-in smoke script** runs a handful of real calls with its own tiny per-run budget (well
  under the global cap) and prints cost, hits and latency. It needs the flag and the key, and refuses to run without them.

## What "better" looks like
| Id | Hypothesis | Measure (where) | Pass | Fail |
| --- | --- | --- | --- | --- |
| H-15-01 | A whole-CV read removes the length penalty | Fixture set: senior 4–9 page CVs vs 1-page juniors with the same criteria met; median band of each group (stand-in in proof; live once via smoke) | Seniors meeting the criteria land in the top band as often as juniors (gap ≤ 1 band); 100% of chunks of every fixture CV reach the scorer (chunk-coverage count = text length) | Any text unseen, or seniors a band or more lower |
| H-15-02 | Citations are real | Every displayed citation is a verbatim substring of the masked text (`proof_15`, every fixture) | 100% displayed citations verifiable; invalid ones dropped and counted (`citations_dropped`) | Any displayed citation not in the text |
| H-15-03 | Nothing personal leaves | PII scan over every outgoing request body to the fake OpenRouter (seeded names, emails, 3 phone forms, national IDs, profile URLs) and over every new event | 0 hits; 0 requests for an `exec_band_L9` candidate or a `Withheld` one | Any hit or any such request |
| H-15-04 | Cost per evaluation meets the case target | `avg(token_cost_usd)` over misses in the PROOF calibration run (live, opt-in) | ≤ $0.08 per evaluation (handout target) | > $0.08 |
| H-15-05 | The cache does the heavy lifting | `cache_hit` share over re-runs with the same CVs and criteria (`proof_15` with the stand-in; the calibration run's second pass, live) | ≥ 80% hits after the first pass (handout target) | < 80% |
| H-15-06 | The cap can't be passed | ADR done test: two interleaved calls with room for one; a call that raises after reserving; a planted reservation over 10 min old | Exactly 1 request reaches the fake endpoint, the other gets `scoring_cap_reached` + event; ledger never > cap; `reserved_usd` back to start; sweep reclaims with event | Any of these not so |
| H-15-07 | Flag off means no network | With `AI_SCORING_LIVE` unset, the suite and `proof_15` with outbound connections to OpenRouter blocked | 0 connection attempts; every result's model code is the stand-in's | Any attempt |
| H-15-08 | Isolation holds | Another pod, another tenant, a recruiter for an L9 candidate read screening results through the app role | 0 rows each (RLS, not app code) | Any row |
| H-15-09 | Screening time drops | Time from "Screen this requisition" to every candidate banded, 50 fixture CVs, stand-in (machine time; the 6 d → 2 d and 11.5 h → 1.25 h figures stay projected until a pilot) | Reported by `proof_15`; no request blocks (the click answers `202` at once) | A web request waits on scoring |

## Out
- **Auto-reject, auto-advance, any decision made by the model.** A band orders and explains; the recruiter's disposition
  (with a reason code) stays a person's action. Structured rejection codes are not built here (no row has them yet).
- **Vector search, embeddings, pgvector** (the as-is leak's mechanism) and semantic candidate search.
- **Real PDF parsing** (Parked, ADR-2026-002): we score the CV text we already store.
- **A Vietnam-hosted model.** OpenRouter is a prototype exception, allowed only because text is masked first (ADR).
- **Model choice per tenant, prompt editing in the UI, fine-tuning, a vendor SDK** (httpx only).
- **Guests seeing scores** (row 09's guest view stays masked CVs only) and **scores in dashboards** (row 14).
- **Bias or adverse-impact reporting** on bands: a later row if wanted.
- **Deleting results on erasure:** row 14 owns erasure; its SPEC must cover this row's tables.

## Decided by Hoang (Dec 8, at the INTENT STOP)
1. **Criteria:** up to 8 short criteria lines on the requisition. Silico seat requisitions start with none; the recruiter
   adds them before screening (screening refuses a requisition with no criteria).
2. **Bands A–D are shown;** the 0–100 score only orders candidates within a band. **Every band needs at least one cited
   span**; otherwise the result is "Insufficient evidence", with no band.
3. **Cap $5.00** (a constant; env can only lower it). **Two opt-in live scripts:** a smoke run (1–2 CVs, $0.25 budget) and a
   calibration run at PROOF (the fixture CVs run twice, about $1.50 budget, reporting the measured cost per evaluation
   and the cache hit rate). The model is picked in SPEC from OpenRouter's current prices.
4. **One call per CV** returns a score and citations **per criterion**. Filtering and sorting by criterion run on stored
   results and never call the model. Editing the criteria is an explicit re-screen (an honest cache miss). **The 80%
   cache target is measured over re-runs with the same CV and criteria** (H-15-05).
5. **`exec_band_L9`:** never sent to the model for anyone; `hr_exec` sees "Not screened: confidential candidate". No
   stand-in result is shown for them.
6. **Who:** a recruiter in the requisition's pod starts screening; on Carbon Bank only once the requisition is `open`.
   **At most 150 CVs per run.** With the live flag on, the **estimated maximum cost is shown before starting**.
