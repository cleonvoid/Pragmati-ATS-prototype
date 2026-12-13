# INTENT-16: Demo controls (AI kill-switch, failure recovery, FDE Inspector, "try to break it" data)

**Status:** Approved (Dec 10, Hoang; answers below)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 16 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** the final showcase brief (per-tenant AI
kill-switch, graceful AI failure, telemetry on screen, a guardrail shown live) · builds on row 15 (screening, fake
OpenRouter in `sims`), row 08 (`mask()`, Withheld), FIX-04 (disguised emails) · backlog [B-44](../backlog/B-44.md)
**Mode:** full workflow, Opus (tenant isolation, AI calls, a new tenant setting). **Branch:** `feat/16-demo-controls` off
`full-app`. **Target:** done by end of Dec 11 (ICT).

## Problem
- **PRB-16-01 (both tenants, control):** once screening is running there is no way to stop the AI for one client. A
  CISO (Carbon Bank SH-4) or a delivery lead who loses trust mid-run can only wait, or ask an engineer to kill the
  worker, which stops both tenants. The showcase brief requires a per-tenant kill-switch.
- **PRB-16-02 (demo, failure):** row 15 handles timeouts, 5xx and malformed answers, but only tests can trigger them:
  the hosted demo runs the in-process stand-in, which never fails. Nobody can *see* the recovery, and a failed CV can
  only be retried by starting a whole new run.
- **PRB-16-03 (demo, telemetry):** events stream into a console strip at the page bottom, but nothing on screen lets the
  presenter trigger a failure or a pause and watch the event land. The brief asks for telemetry visible during the demo.
- **PRB-16-04 (demo, guardrails):** the prompt-injection CVs (`fixtures/screening/`) and the disguised-email case exist
  only in tests. On the demo DB there is no CV that shows the injection badge or a "Withheld" result, so the guardrails
  can't be shown working live.
- **PRB-16-05 (demo, first impression):** the sims' `/` answers raw JSON 404 (B-44), and the persona page doesn't say
  that what each person sees is enforced by the database: the main point of the architecture.

## Who it's for
- **The FDE presenting** (Hoang, in the recording and the live showcase), who must make things fail and recover on cue.
- **Carbon Bank's HR exec and Silico's delivery lead**, who need one switch that stops AI screening for their company
  only, at once.
- **The pod recruiter** watching a run, who needs each CV's state in plain words and a way to retry the failed ones.
- **Graders**, who open the hosted demo and should find the guardrails without reading code.

## Outcome
- **OUT-16-01 (← PRB-16-01): a per-tenant AI kill-switch, stored in the database, that takes effect live.** Off: a new
  run is refused with a plain message; a running run makes no further model calls, keeps what is already scored, and
  marks the rest "Not screened: AI paused"; open reservations are released. The other tenant is unaffected (tested).
  Every on/off and pause is an event. Only the tenant's designated role flips it, own tenant only, enforced in the DB.
- **OUT-16-02 (← PRB-16-02): failures can be caused on cue and recover cleanly.** A demo control tells the fake model
  to make its next N calls time out, answer 5xx, answer malformed, or answer with low confidence. Each CV ends in a
  state written in plain words; the run finishes with partial results; a **Retry** re-queues the failed (and paused)
  CVs. No 500s, no spinner that never stops.
- **OUT-16-03 (← PRB-16-03): an FDE Inspector**, one toggleable drawer on every internal page holding the live event
  console and the controls above. Shown only when `DEMO_INSPECTOR=1` (on for the hosted demo via `.env.prod.example`).
  Never on guest pages.
- **OUT-16-04 (← PRB-16-04): "try to break it" data on the demo stack:** the six injection CVs and a disguised-email CV
  reachable from the demo itself (not only the test path), so the injection badge and the Withheld result show live.
- **OUT-16-05 (← PRB-16-05):** sims `/` is a landing page linking each simulator (B-44); the persona page reads "Demo
  sign-in: pick who you are. What each person sees is enforced by the database."
- **OUT-16-06 (all):** a `proof_16.sh` and HOW-TO sections for every item above; every new event allowlisted and
  PII-free (the events PII scan covers them).

## What "better" looks like
| Id | Hypothesis | Measure (where) | Pass | Fail |
| --- | --- | --- | --- | --- |
| H-16-01 | The switch stops a tenant's AI at once | A 20-CV run, switch off after N results (test + `proof_16`) | 0 model requests after the switch commits (allowing the one call already in flight); every unfinished row "AI paused"; 0 open reservations; the run is final | Any request after, a row left `pending`/`running`, a reservation open |
| H-16-02 | The other tenant is untouched | Same test, the other tenant's run in parallel | The other run finishes every row; its requests continue | Any row of the other tenant paused or refused |
| H-16-03 | Only the right person can flip it | Every persona, over HTTP and as the app role in SQL | Only the designated role of the own tenant changes it; others `403` and 0 rows changed in the DB | Any other change |
| H-16-04 | Each injected failure ends in a plain final state | Fault each kind on a 5-CV run (test + `proof_16`) | Every row final within the retry budget; page shows the plain message; 0 HTTP 500 in the logs scan | Any 500, any row not final, a spinner still polling after the run ends |
| H-16-05 | Retry recovers | Fault 2 of 5, then Retry with faults cleared | The 2 become scored; the 3 others unchanged and not re-sent (cache) | Any re-sent or lost |
| H-16-06 | The guardrails show live | On a fresh demo stack via the HOW-TO steps | Injection badge on each injection CV; disguised-email CV reads "Not screened: personal data left in the CV after masking"; recorded as human checks | Either missing |
| H-16-07 | Nothing personal leaks through the new parts | Events PII scan, inspector responses, fault-control requests | 0 hits | Any hit |

## Out
- Visual restyle (the design system arrives Dec 12), dashboards (B-43), shortening the guest-link flow (UI polish later),
  rows 11–13 (cut, Hoang Dec 10).
- A real model call on the hosted demo: it stays stand-in/fake only (`refuse_live_in_prod` stays).
- Per-pod or per-requisition switches, scheduled pauses, an approval step to flip the switch.
- Fault injection against the real OpenRouter, or in `DEPLOY_ENV=prod` without `DEMO_INSPECTOR=1`.
- A new "confidence" output from the model (see D3).
- Changing seed counts that proofs 01–07 rely on (see D7).

## Decided by Hoang (Dec 10, at the INTENT STOP)
- **D1: sim scorer mode, yes**, with: (a) the prod startup check allows `AI_SCORING=sim` and still refuses live;
  (b) in sim mode the scorer's base URL is **fixed to the sims service, not configurable**, so it can never reach
  openrouter.ai (tested); (c) sim calls **never touch `.live_spend.json` or the live ledger totals**: $0 or their own
  ledger. **Hosted demo default: sim.**
- **D2, D3, D4, D5, D6, D9:** as the lean below.
- **D7:** a **"Load sample: tricky CVs"** button on the Import page (per tenant) that runs the normal import with the
  board file. Same code path, one click.
- **D8: yes**; the drawer's fault controls call sims **server-side over the compose network, never from the browser**,
  so basic auth on the sims host doesn't matter.

## Decisions put to Hoang (as drafted; the leans)
- **D1. How failures reach the demo.** Today the demo runs `StandInScorer` in-process and never touches the fake
  OpenRouter in `sims`. (a) **Lean:** a third scorer mode, `AI_SCORING=sim`: the real `OpenRouterScorer` against
  `http://sims:8001/sim/openrouter/…` with a dummy key and a short timeout (≈3 s), so the demo shows the *real* retry,
  timeout, malformed and reservation code. Needs an ADR-2026-002 amendment ("stand-in by default" becomes "stand-in or
  sim; live only with the flag"), and a guard that sim mode accepts only the sims host. (b) A fault plan read by the
  stand-in, in-process: smaller, but the failures are faked one layer above the code they claim to test.
- **D2. Fault scope.** One `sims` serves both tenants and the request to the model carries no tenant. **Lean:** faults
  are global ("next N calls", shown as "affects both demo tenants"); the kill-switch is the per-tenant control.
- **D3. "Low confidence".** Row 15 has no confidence field (the schema forbids extra keys). **Lean:** a fake mode that
  answers with no usable quotes → the existing "Insufficient evidence" state, worded "Insufficient evidence: check this
  CV by hand". Fault answers are never cached (else a retry or a later run replays the fault). No schema or prompt change.
- **D4. Who flips the switch.** **Lean:** Carbon Bank `hr_exec`, Silico `delivery_lead`, own tenant only, from
  `tenants.py` like `erasure_roles`, and a DB policy on `app.role`. Everyone sees the state; the switch is also on a
  normal page (it's a product control, not only a demo one) and mirrored in the Inspector.
- **D5. A call in flight when paused.** **Lean:** keep its result (it was paid for); nothing new starts. Switching back on
  does **not** resume runs on its own: Retry does.
- **D6. Retry.** **Lean:** one "Retry failed CVs" button per run, re-queuing `failed` and "AI paused" rows of that run
  (same run id, cache keeps the rest free); same people who may start a run; refused while AI is off. Not per CV.
- **D7. "Try to break it" data.** Seeding them moves the counts proofs 01–07 rely on (57 / 58; 42 / 21 / 2). **Lean:** a
  per-tenant board file (`fixtures/demo/try_to_break_it_<tenant>.csv`) linked from the Import page, imported through
  the normal path, so they get the normal dedupe and masking. Alternative: seed them and change SPEC-01's counts.
- **D8. Inspector and today's console.** **Lean:** `DEMO_INSPECTOR=1` turns the console strip into the drawer and adds
  the fault controls; with it off, the console stays exactly as today and no fault route exists (`404`). Default on in
  local compose, on in `.env.prod.example`. The sims fault endpoint is reached only through the app (persona required).
- **D9. Time.** Six items by end of Dec 11 is tight. **Proposed cut order if behind:** Retry button (D6) → the Inspector
  drawer (keep the console + a plain controls panel) → the "low confidence" mode. Never cut: the switch, its isolation
  test, PII-free events.
