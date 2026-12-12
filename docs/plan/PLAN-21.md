# PLAN-21: Workbench controls

**Status:** Proof  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-21](../spec/SPEC-21.md) (approved Dec 13, Hoang) · **Branch:** `feat/21-workbench` (from `full-app`) · **Mode:** fast lane (PLAN and PROOF keep their own STOPs; STOP after each card)
**Migrations:** None. Zero schema changes, zero new DB roles/grants, zero new event types.
**Cut order (if late, from ROADMAP-03):** Cut `C-21-005` (evidence side panel) → `C-21-004`/`C-21-003` (filter chips). **Never cut `C-21-002`** (AI spend pill + Guardrails switch).
**Test rule:** UI-only targeted tests while iterating; full suite + all 21 proofs once before merge (with `set -o pipefail`).

## Design (one paragraph each)
- **Top-bar AI spend pill + Guardrails switch (`C-21-002`, Opus):** Replace the standalone `system_banners(persona)` DB call with one shared `workbench_bar(persona)` helper in `app/web/routes.py` that opens a single short read-only `tenant_tx(persona)` (guarded with `to_regclass` for early-migration tests) to fetch active banners, `tenant_ai_settings.screening_enabled`, and (only when visible to this persona) `scoring_budget()` + `spend.cap()`. Visibility comes solely from `app/config/tenants.py` (`spend_pill_roles`: `["hr_exec"]` / `["delivery_lead"]`, plus `show_recruiter_cost` when `DEMO_INSPECTOR=1`), so Silico recruiters never see `[data-spend-pill]`. Inside `_inspector.html`, `#inspector-spend` (`data-spend-ledger`) always renders spent/reserved/remaining/cap when `DEMO_INSPECTOR=1`; clicking `[data-spend-pill]` opens `#inspector` and scrolls to `#inspector-spend` (or opens a native read-only `<details>` breakdown when `DEMO_INSPECTOR=0`). The Guardrails switch uses a native `<details>` confirm popover (`data-ai-confirm`) posting to existing `POST /settings/ai-screening` with a strictly allowlisted relative `next` path (`^/[a-zA-Z0-9/_-]*$`), emitting the exact same `ai_screening_switched` event; non-switch recruiters see a read-only `[data-guardrails-status]` chip.
- **Pool filter chips (`C-21-003`, Sonnet):** `GET /pool` accepts optional `skill`, `seniority`, `availability`, `q` and pre-populates `#pool-search`, `#pool-chips` (`_pool_chips.html`, `data-filter-chips="pool"`), and `#pool-results`'s initial `hx-get="/pool/results?initial=1&..."` (keeping row 06's zero-id HTML on `/pool` and no synthetic `pool_search` event on initial load). Each chip (`All`, `Available`, `Assigned`, `Senior`, `Mid`, `Junior`) is an `<a href="/pool?...">` firing `hx-get="/pool/results?..."` into `#pool-results` with `hx-push-url="/pool?..."`; `GET /pool/results` sends `HX-Push-Url: /pool?...` + OOB `#pool-chips` on `HX-Request` (unless `initial=1`), leaving plain non-HX requests untouched.
- **Screening filter chips + stored `band=` filter (`C-21-004`, Sonnet):** `GET /requisitions/{rid}/screenings/{run_id}` gains optional `band` (`A`, `B`, `C`, `D`, `held`; unknown values ignored, never 500; zero model calls; `D` includes `insufficient_evidence`; `held` matches `not_screened`; preserved in `poll_url`; never triggers `data-needs-criterion`). `_screening_results.html` renders `[data-filter-chips="screening"]` with locked band labels (`All`, `Band A · Strong Criteria Match`, `Band B · Partial Match — Verify Gaps`, `Band C · Low Alignment — Hold`, `Band D · Manual Review Required`, `Held`) plus per-criterion chips (`?criterion=N&sort=criterion`) and `Score ≥ 50` (`&min=50`), all firing htmx 4 partial swaps (`hx-target="#screening-results"`, `hx-swap="outerHTML"`, `hx-push-url="true"`) with plain GET fallback.
- **Evidence side panel (`C-21-005`, Opus):** Extract `_evidence_card_body.html` shared by `_screening_results.html` and new `_evidence_panel.html` (`data-evidence-panel`, `data-selected-candidate`, `data-evidence-close`). Add `GET /requisitions/{rid}/screenings/{run_id}/results/{cid}` (same `SCREENERS` gate, `tenant_tx` RLS, `404` for other pod/tenant/erased/L9-for-recruiter, `show_cost` FinOps rule, classified `MASKED_QUOTES` in `tests/test_cv_text_paths.py`). Each `.run-table` row carries `data-row-candidate="<cid>"` and `<a href="#ev-<cid>" hx-get=".../results/<cid>" hx-target="#evidence-panel-slot" hx-swap="innerHTML" data-open-evidence="<cid>">`; clicking opens the focused side panel, highlights the row (`is-selected`, `aria-current="true"`), hides the stacked list via CSS `:has([data-evidence-panel])`, and `Esc` or Close dismisses it; without JS `<a href="#ev-<cid>">` links straight to the card.

## Files that change
- `app/config/tenants.py`: `spend_pill_roles` per tenant + `can_see_spend_pill(tenant_id, role, inspector_on)` helper.
- `app/web/routes.py`: `workbench_bar(persona)` combining banners, AI status, and spend ledger in one `tenant_tx` (keeps `system_banners` alias for backwards compatibility).
- `app/web/settings_ai.py`: optional strictly-validated relative `next` form field (`^/[a-zA-Z0-9/_-]*$`).
- `app/web/inspector.py`, `app/web/templates/_inspector.html`: `#inspector-spend` (`data-spend-ledger`) showing real spent/reserved/remaining/cap from `scoring_budget()`.
- `app/web/templates/base.html`: top-bar `[data-spend-pill]` + `[data-guardrails-switch]` / `[data-guardrails-status]` + tiny click-to-open-inspector handler.
- `app/web/pool.py`, `app/web/templates/pool.html`, `app/web/templates/_pool_chips.html` (new), `app/web/templates/_pool_results.html`: query-param support on `GET /pool`, filter chips bar, `HX-Push-Url` + OOB `#pool-chips` on `HX-Request`.
- `app/web/screening.py`, `app/web/templates/screening_run.html`, `app/web/templates/_screening_results.html`, `app/web/templates/_evidence_card_body.html` (new), `app/web/templates/_evidence_panel.html` (new): stored `band=` filter, screening filter chips, `GET /requisitions/{rid}/screenings/{run_id}/results/{cid}` side-panel route, row highlight & `Esc` handler.
- `app/web/static/app.css`, `app/web/static/silico-theme.css`: preview-matched styling for spend pill, guardrails switch + confirm popover, `.prg-chip` / `.prg-chip.active`, selected table row, and evidence side panel.
- `tests/test_workbench_controls.py` (new): acceptance tests for `AC-21-01`..`AC-21-09` (incl. `AC-21-06b`).
- `tests/test_inspector.py`: allow new top-bar chrome `data-*` attributes when `DEMO_INSPECTOR=0`.
- `tests/test_cv_text_paths.py`: classify `("GET", "/requisitions/{requisition_id}/screenings/{run_id}/results/{candidate_id}"): QUOTES`.
- `scripts/proof_21.sh` (new), `scripts/run_proofs.sh` (+21), `docs/guide/HOW-TO.md` (§3.26, §5.1, Unverified).

## Order and risks
1. **C-21-001** acceptance tests first (Opus). Risk: keep assertions pinned to `data-*` hooks and exact SPEC contracts so later cards never chase brittle text.
2. **C-21-002** top-bar spend pill + Inspector cost view + Guardrails switch (Opus). Risk: `test_inspector.py` chrome allowlist, `test_pages_at_each_migration.py` early-migration safety (`to_regclass`), `test_ai_switch.py` compatibility, and Silico FinOps silence rule (`0` spend pills for Silico recruiters even when `DEMO_INSPECTOR=1`).
3. **C-21-003** Pool filter chips (Sonnet). Risk: preserving row 06's zero-id `/pool` HTML, avoiding synthetic `pool_search` events on `initial=1`, and keeping plain non-HX `GET /pool/results` untouched for existing tests.
4. **C-21-004** Screening filter chips + `band=` filter (Sonnet). Risk: `test_screening_pages.py` (`needs_criterion`, bad filter values, poll URL preservation) and zero model calls (`live.count()`).
5. **C-21-005** Evidence side panel (Opus). Risk: `tests/test_cv_text_paths.py` (`MASKED_QUOTES` crawl), `exec_band_L9` / cross-pod `404`, Silico `data-cost` hiding, and keeping every `data-result` count on initial HTML intact for `proof_15/19/20`.
6. **C-21-006** Preview side-by-side polish + `proof_21.sh` + `HOW-TO.md` + full suite & all 21 proofs (`set -o pipefail`) (Sonnet).

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| [C-21-001](cards/C-21-001.md) | Acceptance tests from SPEC-21 (fail first), incl. `AC-21-06b` (`band=`) | all | `tests/test_workbench_controls.py` runs and fails for the right reasons; existing suite untouched | done | opus |
| [C-21-002](cards/C-21-002.md) | Top-bar AI spend pill + FDE Inspector `#inspector-spend` + Guardrails switch w/ confirm + read-only chip + safe `next` redirect | AC-21-01..04 | `test_workbench_controls.py -k "spend or guardrails"` + `test_ai_switch.py`, `test_inspector.py`, `test_design_system.py` pass | done | opus |
| [C-21-003](cards/C-21-003.md) | Pool filter chips (htmx partial + `HX-Push-Url` + OOB `#pool-chips` + `/pool` query reload) | AC-21-05 | `test_workbench_controls.py -k pool_chips` + `test_shared_pool_web.py`, `test_first_look_ux.py` pass | done | sonnet |
| [C-21-004](cards/C-21-004.md) | Screening filter chips + stored `band=` filter (`A`/`B`/`C`/`D`/`held`, locked labels, htmx partial + URL sync) | AC-21-06, 06b | `test_workbench_controls.py -k screening_chips` + `test_screening_pages.py` pass | done | sonnet |
| [C-21-005](cards/C-21-005.md) | Evidence side panel route (`MASKED_QUOTES`), shared card partial, row highlight, `Esc`/Close, no-JS `#ev-<cid>` fallback | AC-21-07, 08 | `test_workbench_controls.py -k panel` + `test_screening_pages.py`, `test_screening_disagree.py`, `test_cv_text_paths.py`, `test_design_system.py` pass | done | opus |
| [C-21-006](cards/C-21-006.md) | Preview side-by-side visual polish, `proof_21.sh` + `run_proofs.sh`, `HOW-TO.md`, full suite & all 21 proofs (`set -o pipefail`) | AC-21-09 + all (PROOF) | Full pytest `0 failed`; `scripts/run_proofs.sh` `0 FAIL` across all 21 proofs; `scan_logs.py` clean | done | sonnet |

## Trace check
- [x] Every AC (`AC-21-01`..`AC-21-09`, including `AC-21-06b`) has at least one card.
- [x] Every card names its ACs.
- [x] C-21-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in `CLAUDE.md` (htmx 4.0.2 + Jinja2 + plain CSS, zero migrations, zero new events, zero new switch logic, config-driven permissions & white-label, `MASKED_QUOTES` route classification).
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py` passes) and no tenant names in `app/web/templates/` (`AC-19-13`).

## Human checks
### C-21-002 Top-bar AI spend pill & Guardrails switch (steps: `docs/plan/cards/C-21-002.md`, "Human checks")
- **H-21-002-1** In demo mode (`DEMO_INSPECTOR=1`), check top bar as `Carbon Bank · HR exec` (spend pill + interactive Guardrails switch with confirm popover), `Carbon Bank · Recruiter` (spend pill visible in demo mode, read-only AI chip), `Silico · Pod A` (**zero** spend pill, read-only AI chip), and `Silico · Delivery lead` (spend pill + interactive Guardrails switch). Click spend pill → opens FDE Inspector scrolled to `#inspector-spend`. Confirm pause → non-dismissible amber paused banner appears for that tenant only; confirm resume → clears it. ACs: AC-21-01..04.
  Result:

### C-21-004 Filter chips on Pool & Screening results (steps: `docs/plan/cards/C-21-004.md`, "Human checks")
- **H-21-004-1** On `/pool` and a screening run page, click filter chips (`Available`, `Senior`; `Band A · Strong Criteria Match`, `Band B`, `Held`, criterion chips, `Score ≥ 50`): verify instant partial swap without full page reload, active chip highlight, URL updates cleanly, and reloading the URL keeps the exact same filtered view. Compare visually side by side with `docs/clinic/` previews in both Pragmati and Silico themes. ACs: AC-21-05, 06, 06b.
  Result:

### C-21-005 Evidence side panel (steps: `docs/plan/cards/C-21-005.md`, "Human checks")
- **H-21-005-1** On a screening run page (Carbon Bank and Silico), click a candidate row in the table: verify selected-row highlight (left brand bar + soft fill), right-side focused `AI-EvidenceCard` panel loads via htmx (no `data-cost` for Silico), pressing `Esc` or Close dismisses the panel, and with JS disabled clicking the row link jumps to `#ev-<cid>`. ACs: AC-21-07, 08.
  Result:

## PROOF log
| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-21-01 | pass | `test_spend_pill_visibility_matrix_inspector_off`, `test_spend_pill_visibility_matrix_inspector_on` (`tests/test_workbench_controls.py`), `scripts/proof_21.sh` §1: `cb_hr_exec` & `silico_delivery_lead` always see live `scoring_budget()`/`spend.cap()`; `cb_recruiter` only when `DEMO_INSPECTOR=1`; `silico_pod_a/b/c` (both 0/1), approvers, panelists, guests see `0` `data-spend-pill`. |
| AC-21-02 | pass | `test_spend_pill_visibility_matrix_inspector_on` + `test_inspector.py` (`18 passed`) + `scripts/proof_16.sh` (`63 PASS / 0 FAIL`): `#inspector-spend` (`data-spend-ledger`) shows live spent/reserved/remaining/cap when `DEMO_INSPECTOR=1`; clicking `[data-spend-pill]` opens `#inspector` & scrolls to `#inspector-spend`; read-only `<details>` popover when `DEMO_INSPECTOR=0`. |
| AC-21-03 | pass | `test_guardrails_switch_roles_confirm_and_readonly_chip`, `test_guardrails_switch_open_redirect_protection_and_events` (`tests/test_workbench_controls.py`), `scripts/proof_21.sh` §2: interactive `[data-guardrails-switch]` + `[data-ai-confirm]` only for `cb_hr_exec` / `silico_delivery_lead`; read-only `[data-guardrails-status]` for recruiters; `403` for recruiter POST; `ai_screening_switched` event + `data-banner="ai-paused"` tenant-scoped; zero new events/switch logic. |
| AC-21-04 | pass | `test_guardrails_switch_open_redirect_protection_and_events` + `scripts/proof_21.sh` §2: `next=/pool` → `303 /pool`; external `next=https://evil.example/phish` & `//evil.example` → `303 /requisitions` fallback. |
| AC-21-05 | pass | `test_pool_chips_htmx_partial_url_sync_and_reload` (`tests/test_workbench_controls.py`) + `test_shared_pool_web.py` + `scripts/proof_21.sh` §3: `GET /pool` renders `[data-filter-chips="pool"]` (zero candidate ids in HTML, no synthetic `pool_search` on `initial=1`); HX `GET /pool/results?availability=available` returns fragment + `HX-Push-Url: /pool?availability=available` + OOB `#pool-chips`; reloading `/pool?availability=available` keeps active chip. |
| AC-21-06 | pass | `test_screening_chips_band_filter_locked_labels_and_zero_model_calls` + `test_screening_pages.py` + `scripts/proof_21.sh` §4: screening run page renders `[data-filter-chips="screening"]`, `hx-push-url="true"`, criterion chips & `Score ≥ 50`; HX requests return partial fragment with `0` model calls (`live.count()` unchanged). |
| AC-21-06b | pass | `test_screening_chips_band_filter_locked_labels_and_zero_model_calls` + `scripts/proof_21.sh` §4: `?band=A|B|C|D|held` filters stored rows (`D` includes `insufficient_evidence`, `held` matches `not_screened`), locked band labels shown on chips, unknown `band=` ignored cleanly (`200`), zero `data-needs-criterion`, zero model calls, URL reload restores identical view. |
| AC-21-07 | pass | `test_panel_route_renders_evidence_card_and_enforces_rls_l9_and_finops` + `scripts/proof_21.sh` §5: table rows carry `data-row-candidate`, no-JS `href="#ev-<cid>"`, and `hx-get=".../results/<cid>"` into `#evidence-panel-slot`; panel renders shared `_evidence_card_body.html` (`data-evidence-panel`, `data-evidence-close`, band badge, missing signals, CV-INGEST-BADGE) with `0` model calls; JS highlights selected row + `Esc`/Close dismisses. |
| AC-21-08 | pass | `test_panel_route_renders_evidence_card_and_enforces_rls_l9_and_finops` + `test_cv_text_paths.py` (`MASKED_QUOTES`) + `scripts/proof_21.sh` §5: `404` for other pod, other tenant, bad UUID, and `exec_band_L9` for `cb_recruiter`; `200` for `cb_hr_exec`; `0` `data-cost` for Silico recruiters; `test_cv_text_paths.py` crawl clean. |
| AC-21-09 | pass | Full pytest suite `2222 passed, 12 skipped, 1 warning in 575.68s` (`0 failed`, incl. `test_no_core_branching.py`, `test_design_system.py`, `test_pages_at_each_migration.py`, `test_zz_no_pii_in_events.py`); all 21 proofs (`01..21` + `deploy`) `0 FAIL` (`scripts/run_proofs.sh`, `proof_16.sh` re-run `63 PASS / 0 FAIL` after `data-spend-ledger` fix); `tests/scan_logs.py` `0 found` (`375` lines, `719` personal values); `pii_scan` `0` findings. |

## Done check
- [ ] PROOF approved by the human.
- [x] `docs/guide/HOW-TO.md` updated for this row: section added or edited, new steps walked over HTTP, steps not walked marked UNVERIFIED, known issue added to the recording runbook box if the row adds one.
