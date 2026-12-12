# INTENT-21: Workbench controls

**Status:** Approved (Dec 13, Hoang, with band= filter on screening results)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 21 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** design previews ([PRG-DS-2026-v2.0](../clinic/pragmati_design_system_specification.md), [SIL-DS-2026-v1.0](../clinic/Silico_Design_System_Specification.md), and both interactive preview HTML files in `docs/clinic/`) · row 19 differences list
**Size & mode:** Feature (money display + permissions + UX), **fast lane** (INTENT + SPEC together in one STOP; PLAN and PROOF keep their own STOPs). **Opus** for item 2 (permissions/kill-switch) and anything touching events; **Sonnet** for the rest. **Branch:** `feat/21-workbench` from `full-app`.

## Problem
- **PRB-21-01 (spend visibility buried inside screening confirm):** AI screening spend and cap live in PostgreSQL (`scoring_ledger` via `scoring_budget()`), but admins and the FDE operator cannot see live spend vs. cap in the workbench top bar or inspect the ledger breakdown inside the FDE Inspector without starting a screening preview. Meanwhile Silico recruiters must stay shielded from cost pills (FinOps silence rule from row 19).
- **PRB-21-02 (kill-switch hidden inside Requisitions / Inspector):** The per-tenant AI kill-switch (`POST /settings/ai-screening`) exists and works, but authorised operators (`hr_exec`, `delivery_lead`) have to navigate to Requisitions or open the FDE Inspector to toggle it, and ordinary recruiters have no at-a-glance status chip in the top bar when AI is active vs. paused.
- **PRB-21-03 (slow full-form filtering on Pool and Screening results):** Recruiters looking for available/senior engineers on Pool or slicing a screening run by criterion must manipulate dropdowns and submit a form instead of clicking one-click filter chips with instant htmx partial updates and shareable/reloadable URLs.
- **PRB-21-04 (long stacked cards instead of focused row → evidence inspection):** On the screening run page, clicking a candidate row only jumps down a long stacked list of every `AI-EvidenceCard` instead of opening a focused side panel for that single candidate with selected-row highlight and `Esc` to close.

## Who it's for
- **Tenant admins (`cb_hr_exec`, `silico_delivery_lead`) and the FDE demo operator (`DEMO_INSPECTOR=1`):** monitoring live AI spend vs. cap and operating the per-tenant AI kill-switch directly from the top bar.
- **Carbon Bank and Silico recruiters:** reading read-only AI status at a glance, filtering Pool and screening results with zero-cost chips, and inspecting one candidate's `AI-EvidenceCard` at a time from the result table.

## Outcome
- **OUT-21-01 (← PRB-21-01):** Authorised admins and FDE see a live **AI spend pill** (`spent / cap`) in the top bar backed by `scoring_budget()` + `spend.cap()`, clicking through to the FDE Inspector cost view — while Silico recruiters, non-admin roles (when not in FDE mode), approvers, panelists, and guests never see it.
- **OUT-21-02 (← PRB-21-02):** Authorised switch roles (`hr_exec`, `delivery_lead`) can toggle the existing per-tenant AI kill-switch from the top bar behind an explicit **confirm step** (emitting the exact same `ai_screening_switched` event and showing row 19's non-dismissible paused banner); every other internal recruiter sees a **read-only status chip**.
- **OUT-21-03 (← PRB-21-03):** Pool and screening results have one-click **filter chips** (existing `availability`/`seniority` on Pool; existing `criterion`/`min`/`sort` plus stored-band `band=A|B|C|D|held` on screening results) that reload the results fragment via htmx with zero full page reload, zero model calls, and push the filter into the URL so reload or a shared link restores the exact same view.
- **OUT-21-04 (← PRB-21-04):** Clicking a result row on the screening run page loads that candidate's `AI-EvidenceCard` in a focused **evidence side panel** via htmx partial, highlights the selected row, and closes on `Esc` or Close — while preserving a plain anchor link fallback to the card without JavaScript.

## What "better" looks like
- Top-bar spend pill matches `select spent_usd, reserved_usd from scoring_budget()` and `spend.cap()` to the cent (`data-spent-usd`, `data-cap-usd`), and renders `0` spend pills for Silico recruiters and non-admin roles.
- Flipping the top-bar guardrails switch as `cb_hr_exec` or `silico_delivery_lead` requires confirmation, emits the exact same `ai_screening_switched` event (no new event type, no new switch logic), and displays row 19's non-dismissible `data-banner="ai-paused"` banner for that tenant only; non-switch roles see a read-only chip and get `403` on direct POST.
- Clicking filter chips on `/pool` and `/requisitions/{id}/screenings/{run_id}` triggers an htmx partial swap (`HX-Request: true`), keeps the browser URL synced, makes `0` model calls, and reloading that URL renders the exact same filtered results.
- Clicking a screening result row loads one `AI-EvidenceCard` partial via htmx, highlights the selected row, closes on `Esc`, and without JavaScript still links to `#ev-<candidate_id>`.
- Side-by-side visual match with `docs/clinic/pragmati_design_system_v2_0_interactive_preview.html` and `docs/clinic/silico_design_system_v1_0_interactive_preview.html`.

## Out
- **EN/VI language toggle:** already parked as `KL-21-01` in `ROADMAP-03.md` (Phase 2).
- **New filter types beyond stored bands / existing params** (e.g., agency source filter or partial-extraction filter): out of scope for row 21.
- **New kill-switch logic, new DB tables/migrations, or new event types:** row 21 wires existing `scoring_budget()`, `ai_switch`, `POST /settings/ai-screening`, and `load_run` only.
- **Payroll lock simulator toggle in the top bar:** payroll lock stays simulator-driven (PeopleCore `/sim/peoplecore`) and DB-only on page render (row 19 Decision 4); only the AI kill-switch lives in the top bar.
- **Any change to guest pages:** guests never see the top bar, spend pill, guardrails switch, or inspector.
