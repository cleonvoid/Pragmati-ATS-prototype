# PLAN-19: Design system + Silico white-label

**Status:** Done  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-19](../spec/SPEC-19.md) (approved Dec 12, Hoang) · **Branch:** `feat/19-design-system` (from `full-app`) · **Mode:** full workflow (STOP after PLAN, every card, and PROOF)
**Migration:** `db/migrations/037_screening_advances.sql`. `docker-compose.yml` sets `MIGRATIONS_MAX: "036"` from C-19-002 until C-19-008 (PROOF-19), which deletes the line together with `CEILING-SHORTCUT-19`. The test DB always runs `037`.
**Cut order (if late):** C-19-007 (guest polish) → FinOps cost rule (part of C-19-006) → payroll-lock banner (part of C-19-005). **Never cut:** C-19-004 (tokens), C-19-006 (`AI-EvidenceCard` + Silico white-label + zero-template-branching guard), C-19-002/003 (Band C/D HITL guardrail).

## Design (one paragraph each)
- **Bypass-proof HITL guardrail + combined soft-lock check (C-19-002, C-19-003):** `screening.low_band_info(conn, candidate_id, run_id=None)` returns `(run_id, band, needs_justification)` from the pod's latest evaluated `screening_results` row (`status in ('scored', 'insufficient_evidence')`, or the given `run_id` if passed); pod-scoped RLS guarantees only this pod's runs are read. Inside `shortlists.add_item` under the candidate lock (rank 2 shortlist → rank 8 candidate; no new lock rank), checks run in strict order: **existing refusals (restricted, placed 409, duplicate, full, withheld) → row 18 soft lock → row 19 Band C/D reason**. When **both** soft lock and Band C/D apply: one form asks for both reasons in a single submit (`acknowledge` + `ack_reason` and `band_reason`); if either or both are missing/invalid, a single `409` names both problems (transaction rolls back, neither reason echoed, nothing written); when both are valid, each writes to its own table (`submittal_acknowledgements` and `screening_advances`) and emits its own allowlisted PII-free event (`submittal_collision_acknowledged` and `screening_candidate_advanced`) in the same transaction. Every entry point (screening run, Pool, Candidate page, direct POST) goes through `shortlists.add_item`.
- **Tokens, vendored fonts & formatting (C-19-004):** `app/web/static/tokens.css` defines all `--prg-*` tokens (`PRG-DS-2026-v2.0` §6.1) and `@font-face` rules pointing to vendored `.woff2` files under `app/web/static/fonts/` (with `OFL.txt` licences; zero CDN URLs). `app.css` maps its 14 existing variables to `--prg-*`, enforces `line-height >= 1.45`, bans `text-transform: uppercase` on UI labels/headers/buttons, bans `backdrop-filter: blur()`, and adds `.prg-tabular`. A Jinja filter `ict_time` renders `<time class="prg-tabular" datetime="...Z" title="...Z">DD MMM YYYY, HH:mm ICT</time>` on demo screens.
- **Shell & non-dismissible banners (C-19-005):** `base.html` renders the collapsible left rail (`220px` / `56px`), a `48px` top bar with breadcrumb, `data-security-chip` (`"RLS active"`), and `data-system-banners` slot below it. A lightweight shared helper reads `tenant_ai_settings.screening_enabled` and (when `payroll_lock_banner` is True in `tenants.py`) `exists (select 1 from hires where status = 'held')` inside a short DB read — zero HTTP calls on page render.
- **`AI-EvidenceCard`, FinOps & Silico white-label (C-19-006):** `app/config/tenants.py` holds `ui_theme` (`data_tenant`, `brand_name`, `guest_brand`, `shell_layout`, `show_recruiter_cost`, `payroll_lock_banner`, `terms`). `app/web/static/silico-theme.css` layers `:root[data-tenant='silico']` overrides (Electric Cobalt `#2563EB`, Zinc-Graphite, Deep Graphite 56 px top nav hiding the left rail, comfortable density `44px/36px/20px`, `Plus Jakarta Sans` display, locked Band A–D untouched). `_screening_results.html` renders each result as an `AI-EvidenceCard` with locked band colours & mandatory labels, claim → quote, `data-missing-signals`, `data-cv-ingest-badge` (`char_length(c.cv_text)` integer only — zero CV text), Advance-to-shortlist link, and `show_recruiter_cost` hiding `data-cost` for Silico recruiters. A structural test asserts zero tenant names in any Jinja template.
- **Guest review polish & white-label boundary (C-19-007):** `guest_base.html` sets `data-tenant` from tenant config (zero Pragmati chrome for Silico), adds `data-guest-compliance` (read-only notice, SQL-computed `expires_at - now()` countdown, tenant-config masked fields list), and `guest_item.html` adds a sticky `data-guest-action-bar`. Updates `.claude/rules/web.md` and `tests/test_guest_links.py` for the explicit Silico white-label guest exception while adding a dedicated test asserting Carbon Bank, Pragmati (on Silico), internal IDs, pod IDs/names, and client names remain strictly forbidden.

## Files that change
- `db/migrations/037_screening_advances.sql` (new): pod-private append-only table, FORCE RLS, grants (`pragmati_app` select+insert, `pragmati_eraser` select+delete).
- `docker-compose.yml`: `MIGRATIONS_MAX: "036"` (C-19-002 → deleted in C-19-008).
- `app/core/events.py`: `screening_candidate_advanced` allowlist, `"screening_advances"` in `ERASED_TABLES`.
- `app/core/erasure.py`: delete + count `screening_advances` (with `CEILING-SHORTCUT-19` until C-19-008).
- `app/core/screening.py`: `NeedsBandJustification`, `low_band_info`, `check_band_advance`, `char_length(c.cv_text)` in `load_run`, `CEILING-SHORTCUT-19`.
- `app/core/shortlists.py`: `add_item(..., band_reason, run_id, actor_role)` calls `screening.check_band_advance` after `placements.soft_lock`.
- `app/config/tenants.py`: `ui_theme` dict per tenant (`data_tenant`, `brand_name`, `guest_brand`, `shell_layout`, `show_recruiter_cost`, `payroll_lock_banner`, `terms`).
- `app/web/static/fonts/` (new): vendored `.woff2` files (`Inter`, `Be Vietnam Pro`, `JetBrains Mono`, `Plus Jakarta Sans`) + OFL licence files.
- `app/web/static/tokens.css` (new), `app/web/static/silico-theme.css` (new), `app/web/static/app.css` (map 14 vars to `--prg-*`, rail/topbar/banners/evidence-card/guest styles).
- `app/web/routes.py`, `app/web/shortlists.py`, `app/web/screening.py`, `app/web/guest.py`, `app/web/pool.py`, `app/web/impact.py`: template globals (`ui_theme`, `system_banners`, `ict_time` filter), `band_reason`/`run_id` handling & 409 on `POST /shortlists/{sid}/items`, `AI-EvidenceCard` band labels + `show_recruiter_cost`, guest compliance metadata (expiry countdown + masked fields + guest brand).
- Templates: `base.html`, `guest_base.html`, `guest_list.html`, `guest_item.html`, `screening_run.html`, `_screening_results.html`, `_screening_confirm.html`, `shortlists.html`, `_band_justification.html` (new), `pool.html`, `_pool_results.html`, `candidate.html`, `impact.html`, `home.html`.
- Tests: `tests/test_design_system.py` (new, all AC-19-01..15); updated: `tests/pii_scan.py`, `tests/test_eraser_role.py`, `tests/test_tenant_guard.py`, `tests/test_pod_guard.py`, `tests/test_delivery_lead.py`, `tests/test_ceiling_shortcuts.py`, `tests/test_guest_links.py`.
- Docs & proofs: `.claude/rules/web.md` (Silico white-label guest exception), `scripts/proof_19.sh` (new), `scripts/run_proofs.sh` (+19), `docs/guide/HOW-TO.md`.

## Order and risks
1. **C-19-001** acceptance tests first. Risk: keeping assertions bound to `data-*` hooks and exact SPEC wording so later cards don't chase brittle text.
2. **C-19-002** migration 037 + events + erasure + guards. Risk: exhaustive guard tests (`test_tenant_guard`, `test_pod_guard`, `test_eraser_role`, `test_delivery_lead`, `test_ceiling_shortcuts`, `test_zz_no_pii_in_events`). Run full suite once before commit.
3. **C-19-003** bypass-proof HITL check in `shortlists.add_item`. Risk: existing shortlist tests must not break for unscreened or Band A/B candidates; lock order (`2 → 8`) must stay clean. Run full suite (locks).
4. **C-19-004** tokens, vendored fonts, typography & ICT/UTC timestamps. Risk: downloading/vendoring clean `.woff2` subsets with OFL licences and verifying zero CDN URLs and zero broken CSS vars.
5. **C-19-005** workbench shell (rail + top bar + RLS chip) & non-dismissible banners. Risk: preserving exact `<main>`, `#event-console`, `data-nav`, and `persona-picker` hooks that existing tests & proofs parse.
6. **C-19-006** `AI-EvidenceCard`, Silico FinOps cost-hiding, `silico-theme.css`, terminology map, zero-template-branching test. Risk: `test_screening_pages.py`, `test_screening_disagree.py`, `test_first_look_ux.py` text/hook compatibility.
7. **C-19-007** guest zero-nav shell + compliance strip + sticky action bar + Silico white-label guest branding & exception test. Risk: `proof_09.sh` and `test_guest_links.py` strict forbidden-name scans and 5 security headers.
8. **C-19-008** PROOF prep: remove ceiling + `CEILING-SHORTCUT-19`, `proof_19.sh`, `run_proofs.sh`, `HOW-TO.md`, full pytest + all 19 proofs. Risk: template/CSS changes touch every proof script — every proof must pass `0 FAIL`.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| [C-19-001](cards/C-19-001.md) | Acceptance tests from SPEC-19 (fail first), incl. Pool→Shortlist bypass test & zero-template-branching test | all | `tests/test_design_system.py` runs and fails for the right reasons; existing suite untouched | done | opus |
| [C-19-002](cards/C-19-002.md) | Migration 037 (`screening_advances`, FORCE RLS, grants), ceiling 036, events allowlist, erasure, PII scan, guard tests | AC-19-09 | DB / RLS / eraser / guard tests & `test_zz_no_pii_in_events.py` pass; full suite `0 failed` apart from unbuilt ACs | done | opus |
| [C-19-003](cards/C-19-003.md) | Bypass-proof Band C/D HITL check in `shortlists.add_item` + `screening.py` + `app/web/shortlists.py` + `_band_justification.html` | AC-19-07, 08, 08b | Band advance ACs + Pool bypass AC + `test_shortlists.py`, `test_soft_lock.py`, `test_lock_order.py`, `test_no_core_branching.py` pass | done | opus |
| [C-19-004](cards/C-19-004.md) | `tokens.css` (`--prg-*`, 14 var map), vendored `.woff2` + OFL licences, zero CDN/blur/uppercase, `tabular-nums`, `ict_time` filter | AC-19-01, 02 | `test_design_system.py` (tokens/fonts/time) passes; existing web tests pass | done | sonnet |
| [C-19-005](cards/C-19-005.md) | Workbench shell (collapsible 220/56 px rail, 48 px top bar, `"RLS active"` chip) + non-dismissible AI-paused & DB-only payroll-lock banners | AC-19-03, 04, 05 | `test_design_system.py` (shell/banners) + `test_ai_switch.py`, `test_first_look_ux.py`, `test_hires_handoff.py` pass | done | sonnet |
| [C-19-006](cards/C-19-006.md) | `AI-EvidenceCard` (locked bands/labels, claim→quote, missing signals, `CV-INGEST-BADGE`), Silico `silico-theme.css`, terminology map, FinOps cost-hiding, zero-template-branching guard | AC-19-06, 11, 13, 14 | `test_design_system.py` (evidence/silico/finops/templates) + `test_screening_pages.py`, `test_screening_disagree.py`, `test_cv_text_paths.py` pass | done | sonnet |
| [C-19-007](cards/C-19-007.md) | Guest zero-nav shell + compliance strip + sticky action bar + Silico white-label guest branding + `.claude/rules/web.md` & guest anonymity tests | AC-19-10, 12 | `test_design_system.py` (guest) + `test_guest_links.py`, `test_guest_role.py`, `test_cv_text_paths.py` pass | done | opus |
| [C-19-008](cards/C-19-008.md) | Remove ceiling + `CEILING-SHORTCUT-19`; `proof_19.sh` + `run_proofs.sh`; `HOW-TO.md`; full suite + all 19 proofs | AC-19-15 + all (PROOF) | Full pytest `0 failed`; `scripts/run_proofs.sh` 0 FAIL across all 19 proofs; logs clean | done | sonnet |
| [C-19-009](cards/C-19-009.md) | Fix during PROOF: shell and cards matched to the `docs/clinic/` preview files; Band C/D `run_id` bypass closed in `screening.low_band_info` | AC-19-01, 03, 06, 08b, 11 | `test_hitl_no_bypass_with_foreign_or_unknown_run_id` fails first then passes; full suite + all proofs 0 FAIL | done | opus |
| [C-19-010](cards/C-19-010.md) | UI matched to the `docs/clinic/` previews (side-by-side at 1440x900); Silico top nav one row at 1280 px; console right 280 px | AC-19-01, 03, 06, 10, 11, 12 | UI tests for touched pages pass; full suite and all proofs once before merge | done | sonnet |

## Trace check
- [x] Every AC (`AC-19-01`..`AC-19-15`, including `AC-19-08b`) has at least one card.
- [x] Every card names its ACs.
- [x] C-19-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in `CLAUDE.md` (htmx 4 + Jinja2 + plain CSS, vendored fonts with zero CDN, config-only white-label, one lock order, FORCE RLS pod-private table, ceiling held until PROOF; Silico guest brand exception documented in `.claude/rules/web.md`).
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py` passes) and no tenant names in `app/web/templates/` (`AC-19-13`).

## Human checks
### C-19-005 Shell and banners (steps: `docs/plan/cards/C-19-005.md`, "Human checks")
- **H-19-005-1** As Carbon Bank recruiter: verify Teal/Blue-Slate tokens, 220 px left rail collapsing to 56 px, 48 px top bar with `"RLS active"` chip, ICT timestamps with UTC tooltip on hover. Pause AI screening as HR exec → non-dismissible amber/slate banner appears; hold a hire under payroll lock → non-dismissible crimson payroll banner appears. ACs: AC-19-01..05.
  Result:

### C-19-006 AI-EvidenceCard, Band C/D HITL, and Silico white-label (steps: `docs/plan/cards/C-19-006.md`, "Human checks")
- **H-19-006-1** Open a screening run as Carbon Bank recruiter: verify `AI-EvidenceCard`s show locked band colours + mandatory labels, claim → quote, `"Missing signals"`, and `CV-INGEST-BADGE`. Try adding a Band C/D candidate from Pool → Shortlists without a reason → `409` warning; enter ≥ 20 chars → added. ACs: AC-19-06, 08, 08b.
  Result:
- **H-19-006-2** Switch to Silico Pod A: verify Electric Cobalt theme, Deep Graphite 56 px top nav (no left rail), comfortable density, Silico terminology (`Pod Demands`, `Client Pods`, `Internal Bench (Rolling Off)`), and zero cost pills on screening results (cost still in FDE Inspector). ACs: AC-19-11, 14.
  Result:

### C-19-007 Guest review pages (steps: `docs/plan/cards/C-19-007.md`, "Human checks")
- **H-19-007-1** Open a Silico guest link in a private window: verify Silico branding with zero Pragmati chrome, compliance strip (read-only, live expiry countdown, masked fields), and sticky bottom action bar on a candidate CV; open a Carbon Bank guest link and verify neutral branding with zero Carbon Bank / Silico text. ACs: AC-19-10, 12.
  Result:

**Merged on Hoang's instruction (Dec 12) with the four browser checks still open.** H-19-005-1, H-19-006-1, H-19-006-2 and H-19-007-1 have blank results: Hoang runs them after the merge, on a freshly reseeded demo DB. A blank result is not a pass; their ACs (AC-19-01..06, 08, 08b, 10..12) stand on the tests and proofs below until then.

## PROOF log
| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-19-01 | PASS | `test_tokens_*` (3/3) + `proof_19.sh` §1: `tokens.css` (`--prg-*` + 14 legacy vars mapped), 24 vendored `.woff2` + 4 OFL licences, zero CDN/blur/uppercase |
| AC-19-02 | PASS | `test_time_ict_timestamps_and_tabular_nums_on_demo_screens` + `proof_19.sh` §4: `<time class="prg-tabular" datetime="...Z" title="...Z">... ICT</time>` |
| AC-19-03 | PASS | `test_shell_left_rail_top_bar_rls_chip_and_hooks` + `proof_19.sh` §2: 220/56 px rail toggle, 48 px top bar, `"RLS active"` chip, banners slot, hooks preserved |
| AC-19-04 | PASS | `test_banners_ai_paused_per_tenant_and_non_dismissible` + `proof_19.sh` §2: non-dismissible `data-banner="ai-paused"` per tenant |
| AC-19-05 | PASS | `test_banners_payroll_lock_db_only_for_carbon_bank` + `proof_19.sh` §2: DB-only `data-banner="payroll-lock"` (zero HTTP calls), CB only |
| AC-19-06 | PASS | `test_evidence_card_bands_quotes_missing_signals_and_cv_badge` + `proof_19.sh` §4: locked band badges/labels, claim → quote, `data-missing-signals`, `data-cv-ingest-badge` |
| AC-19-07 | PASS | `test_hitl_band_a_and_b_advance_without_justification` + `proof_19.sh` §4: Band A/B advances 303 with 0 `screening_advances` rows |
| AC-19-08 | PASS | `test_hitl_band_d_refused_409_from_run_and_never_echoes_reason` + `test_hitl_combined_soft_lock_and_band_d_single_submit` + `proof_19.sh` §4: 409 `band_justification_required`, no echo, combined soft-lock + Band D single submit → 2 rows + 2 events |
| AC-19-08b | PASS | `test_hitl_no_bypass_from_pool_without_run_id` + `test_hitl_no_bypass_with_foreign_or_unknown_run_id` (C-19-009, Dec 12: an unknown `run_id` was a bypass, 303; now 409) + `proof_19.sh` §4: Pool → `/shortlists?add=<cid>` → POST without `run_id` still 409; valid ≥ 20 chars → 303 + PII-free event |
| AC-19-09 | PASS | `test_rls_screening_advances_*` + `test_erasure_deletes_and_counts_screening_advances_and_pii_scan_covers_reason` + guard tests: FORCE RLS, pod-private, append-only, erasure counts `rows.screening_advances`, `pii_scan` clean |
| AC-19-10 | PASS | `test_guest_compliance_strip_sticky_bar_and_white_label_boundary` + `proof_19.sh` §5: zero-nav shell, `data-guest-compliance`, `data-guest-action-bar`, 5 headers preserved |
| AC-19-11 | PASS | `test_silico_theme_terminology_and_top_nav` + `proof_19.sh` §3: `<html data-tenant="silico">`, `silico-theme.css` (`#2563EB`, `#18181B`, locked bands untouched), `Pod Demands` / `Internal Bench (Rolling Off)` |
| AC-19-12 | PASS | `test_guest_compliance_strip_sticky_bar_and_white_label_boundary` + `test_guest_links.py` + `proof_19.sh` §5: Silico guest shows `Silico`, zero `Pragmati`/CB/pod/internal IDs; CB neutral |
| AC-19-13 | PASS | `test_templates_no_tenant_name_branching`: 0 Jinja templates under `app/web/templates/` branch on `"silico"` or `"carbon_bank"` |
| AC-19-14 | PASS | `test_finops_silico_recruiter_sees_zero_cost_pills_while_cb_keeps_cost` + `proof_19.sh` §4: 0 `data-cost` pills on Silico recruiter screening pages; CB keeps cost |
| AC-19-15 | PASS | Before the merge (Dec 12, after C-19-010 and the Events fix): full pytest `0 failed, 2187 passed, 12 skipped` (10m28s); all proofs `0 FAIL` (PROOF-19 24/0, PROOF-06 37/0, PROOF-08 78/0, PROOF-09 144/0, PROOF-15 90/0, PROOF-16 63/0, PROOF-17 30/0, PROOF-deploy 41/0); `scan_logs.py`: 0 personal values, 0 API key prefixes; `HOW-TO.md` updated (§3.1, §3.8, §3.24, §5.1, Unverified) |

## Done check
- [x] PROOF approved by the human: merge instruction Dec 12 (browser checks H-19-005-1, H-19-006-1, H-19-006-2, H-19-007-1 still to be run).
- [x] `docs/guide/HOW-TO.md` updated for this row: section added or edited, new steps walked over HTTP, steps not walked marked UNVERIFIED, known issue added to the recording runbook box if the row adds one.
