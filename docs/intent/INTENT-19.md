# INTENT-19: Design system + Silico white-label

**Status:** Approved (Dec 12, Hoang)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 19 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** demo readiness, AI screening trust (CL-5 / row 15), Silico multi-tenant white-label credibility, and FinOps / compliance presentation · builds on rows 08 (masking), 09 (guest links), 15 (AI screening), 16 (demo controls / AI kill-switch / Inspector), 17 (First-look UX), 18 (cross-pod soft lock).
**Size & mode:** Feature, **full workflow** (`INTENT → SPEC → PLAN → BUILD → PROOF`, a STOP after each step). **Sonnet** for templates/CSS/tokens/copy; **Opus** for anything touching events, permissions, DB roles/migrations, or the Band C/D HITL justification. **Branch:** `feat/19-design-system` from `full-app`.
**Inputs (to be added under `docs/clinic/` before SPEC-19):** `docs/clinic/pragmati_design_system_specification.md`, `docs/clinic/Silico_Design_System_Specification.md`, and the two interactive preview HTML files as visual reference. Translated to htmx 4 + Jinja2 + plain CSS (no React, no JS build step).

## Problem
- **PRB-19-01 (unstyled prototype weakens trust on demo screens):** Today the prototype uses one minimal stylesheet (`app/web/static/app.css`, 14 ad-hoc variables) with no semantic token system, no persistent system-state banners (AI kill-switch active, payroll lock active), and no security-posture indicator in the shell. Critical states like a paused AI scorer or an active payroll lock are easy to miss.
- **PRB-19-02 (screening results lack scannable evidence & HITL friction):** Screening results render as a flat `<ol>` with raw band/score text. Recruiters cannot see at a glance which criteria matched vs which signals are missing, how much CV text was parsed, or what each band means operationally—and nothing prompts a recruiter to justify advancing a low-alignment (Band C/D) candidate.
- **PRB-19-03 (Silico looks identical to Carbon Bank):** Both clients share the exact same shell, palette, labels ("Requisitions", "Pods"), and guest review chrome. In a multi-tenant white-label demo, Silico should look and speak like Silico (cobalt theme, top-nav shell, Silico terminology, Silico-branded guest review page with zero Pragmati chrome, and no per-CV cost pills shown to Silico recruiters) while keeping a single shared set of Jinja templates driven purely by tenant config.
- **PRB-19-04 (guest review page lacks compliance clarity and ergonomics):** The guest review page shows no compliance strip (read-only notice, link expiry countdown, masked fields summary) and puts the approve/reject form below long CVs without a sticky action bar.

## Who it's for
- **Carbon Bank & Silico recruiters** reviewing AI screening results, pool lists, and candidate profiles during live workflows and demos.
- **External guest reviewers** (Carbon Bank hiring managers, Silico client reviewers) reviewing masked shortlists under time-limited links.
- **FDE / demo operators** presenting multi-tenant isolation, AI governance (kill-switch, Band C/D HITL justification), and white-label capability.

## Outcome
- **OUT-19-01 (← PRB-19-01):** Shared design tokens (`tokens.css`, `--prg-*`) mapped cleanly from the 14 existing CSS variables, Vietnamese-safe typography (`Inter` / `Be Vietnam Pro` / `JetBrains Mono`, no uppercase labels, line-height ≥ 1.45, `tabular-nums` on scores/costs/timestamps, `"DD MMM YYYY, HH:mm ICT"` with UTC on hover), a 220/56 px left rail + 48 px top bar with an `"RLS active"` security chip, and non-dismissible system banners (AI kill-switch active, payroll lock active).
- **OUT-19-02 (← PRB-19-02):** Screening results render as `AI-EvidenceCard`s with locked band colours and mandatory labels (`A Strong Criteria Match`, `B Partial Match — Verify Gaps`, `C Low Alignment — Hold`, `D Manual Review Required`), claim → quoted source → `"Missing signals"`, and `CV-INGEST-BADGE` (characters parsed)—with zero changes to AI/scoring logic. Advancing a Band C/D candidate from a screening result requires a ≥ 20-char HITL justification, recorded via an allowlisted PII-free event (reason text never in `events`).
- **OUT-19-03 (← PRB-19-03):** Silico white-label via `<html data-tenant="silico">`, `silico-theme.css` overrides (cobalt palette, comfortable density, top-nav shell), tenant-config terminology map (`Requisition → Pod Demand`, `Pod → Client Pod`, `Bench → Internal Bench (Rolling Off)`, etc.), Silico-branded guest pages with zero Pragmati chrome, and Silico recruiters never seeing cost popups/pills (cost stays in the FDE Inspector). One shared template set—an automated test enforces zero tenant-name branching in templates.
- **OUT-19-04 (← PRB-19-04):** Guest review pages use a zero-nav shell, a compliance strip (read-only, expiry countdown, masked fields), and a sticky action bar.

## What "better" looks like
- Every existing `data-*` hook stays intact; full pytest suite and all 18+ proof scripts pass with 0 failures.
- A structural test proves **0** templates branch on a tenant name (`carbon_bank` / `silico`); all visual and terminology differences come from CSS tokens and `app/config/tenants.py`.
- Advancing a Band C/D candidate from a screening result without a ≥ 20-char reason is refused by the server (`409` / `422`), and the reason text appears in **0** events or logs.
- Silico recruiter screening pages contain **0** cost pills (`data-cost`), while the FDE Inspector still shows spend/cost data.

## Cut order (if late)
1. Guest page polish (item 6: compliance strip + sticky action bar)
2. Recruiter FinOps cost-hiding rule (item 8)
3. Payroll lock banner in item 3 (keep AI kill-switch banner)

**Never cut:** tokens (item 1), `AI-EvidenceCard` + locked band labels (item 4), Silico white-label theme + terminology + zero-template-branching guard (item 7).

## Out
- React, Tailwind, npm, or any JS build step (stack stays htmx 4.0.2 + Jinja2 + plain CSS).
- Any change to AI scoring prompts, models, band thresholds, spend cap, or masking rules.
- Bespoke redesign of non-demo pages (`/imports`, `/requisitions` list/forms, `/hires`, `/interviews`, `/offers`, `/shortlists` beyond inheriting tokens, shell, banners, and terminology).
- Per-tenant template forks (explicitly forbidden; single shared templates + config only).
- Data Room reseed (row 20).

## Decided at INTENT STOP (Dec 12, Hoang)
1. **Silico guest branding:** `"Silico"` brand on Silico's guest page (zero Pragmati chrome) is an explicit white-label exception to `.claude/rules/web.md`. Still forbidden on guest pages: Carbon Bank, internal IDs, pod names/IDs, client names. Covered by a dedicated test.
2. **Fonts (`Inter`, `Be Vietnam Pro`, `JetBrains Mono`, plus `Plus Jakarta Sans` for Silico display):** Vendor local `.woff2` files in `app/web/static/fonts/` with system fallbacks and OFL licence files. Zero CDN calls.
3. **Band C/D HITL justification storage:** Persist the ≥ 20-char reason in a pod-private append-only table copying row 18's `submittal_acknowledgements` pattern exactly (FORCE RLS, erasure + `ERASED_TABLES`, PII scan, guard tests). Event stays PII-free with no reason text. (If this gets messy, stop and tell Hoang; fallback is event-only + a known limit.)
4. **Payroll-lock banner:** DB-only — show when the tenant has at least one `held` hire, zero HTTP calls on page render.
5. **Spec inputs:** In `docs/clinic/` (`pragmati_design_system_specification.md`, `Silico_Design_System_Specification.md`, and both interactive preview HTML files).
