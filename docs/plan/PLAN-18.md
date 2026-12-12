# PLAN-18: Cross-pod soft lock (double-pitch warning)

**Status:** Done  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-18](../spec/SPEC-18.md) (approved Dec 12, leans Q1–Q4; own-submittal skip and AC-18-13 added at this STOP) · **Branch:** `feat/18-soft-lock` (from `full-app`) · **Mode:** fast lane (PLAN and PROOF keep their STOPs)
**Migration:** `db/migrations/036_submittal_acknowledgements.sql`. `docker-compose.yml` sets `MIGRATIONS_MAX: "035"` from C-18-002 until C-18-006 (PROOF-18), which deletes the line together with `CEILING-SHORTCUT-18` (no table → no soft-lock check, no warning). The test DB always runs `036`.
**Timebox:** done today (Dec 12). If late, C-18-005 (`/impact` tile) is cut first (ROADMAP-03 cut order, item 2).

## Design (one paragraph each)
- **One check, in the core:** `placements.soft_lock(conn, candidate_id, action, *, acknowledge, reason)` in `app/core/placements.py` (the multi-pod lock already lives there). Called after the placed check, under the candidate lock, by `pool.log_contact` and `shortlists.add_item` (after its existing refusals). Returns at once when: no `app.pod_id`; the acting pod holds its own active submittal (Hoang, PLAN STOP); no other pod holds an active submittal; or the pod is *covered* (Q2: an acknowledgement of this pod with `created_at >=` the newest other-pod active submittal's `created_at`; pod-scoped RLS means only its own rows are read). Otherwise: no valid acknowledgement (`acknowledge == "yes"`, trimmed reason 20–500) → raise `NeedsAcknowledgement(problem, age_days)`, the transaction rolls back, nothing written, no event. Valid → insert one `submittal_acknowledgements` row and emit `submittal_collision_acknowledged {candidate_id, pod_id, action, other_pods}`.
- **Info:** `placements.collision_info(conn, candidate_id)` → `(other_pods, age_days, needs_ack)` for pages; `age_days` from SQL `now() - max(created_at)` (no clock in Python). Pages render "today" / "1 day ago" / "N days ago".
- **Locks:** Log contact already locks the candidate (rank 8) first. `add_item` gains `lock_for_update(conn, candidate_id)` after its shortlist lock (rank 2 → 8, the order erasure already uses), so a concurrent Log contact or placement can't slip past its placed and collision checks. Inserting an acknowledgement locks nothing; erasure deletes them under the candidate lock (no new rank).
- **Status:** `_pipeline_status` gains `active_in_other_pods`; `submitted_elsewhere` only where it would return `in_pool` (FR-18-08 precedence unchanged; a pod with its own active submittal reads "Submitted").

## Files that change
- `db/migrations/036_submittal_acknowledgements.sql` (new): table per SPEC Data, FORCE RLS `tenant_and_pod` (as `pod_notes`), `eraser_tenant` policy, index `(candidate_id)`, `pragmati_app` select+insert, `pragmati_eraser` select+delete.
- `docker-compose.yml`: `MIGRATIONS_MAX: "035"` (C-18-002 → removed C-18-006).
- `app/core/events.py`: `submittal_collision_acknowledged` allowlist (action code set `{log_contact, shortlist_add}`), `submittal_acknowledgements` in `ERASED_TABLES`.
- `app/core/erasure.py`: delete + count `submittal_acknowledgements` beside `pod_notes`.
- `app/core/placements.py`: `soft_lock`, `collision_info`, `NeedsAcknowledgement`, `CEILING-SHORTCUT-18`.
- `app/core/pool.py`: `log_contact(..., acknowledge, reason)`; `_pipeline_status` `submitted_elsewhere`; `Profile` gains `collision_age_days`, `needs_acknowledgement`.
- `app/core/shortlists.py`: `add_item(..., acknowledge, reason)`, candidate lock, `soft_lock` after the refusals.
- `app/core/impact.py`: `pitch_figures(conn)` (two event counts since the latest `demo_reset`).
- `app/config/tenants.py`: Silico `impact_tiles` + `"pitch"`, its labels.
- `app/web/pool.py`: form fields, 409 fragment, OpenAPI 409, `STATUS_LABELS["submitted_elsewhere"]`. `app/web/shortlists.py`: same fields, 409 re-shows the picker with the warning. `app/web/impact.py`: the tile.
- Templates: `_collision_warning.html` (new partial, `data-collision-warning="ask"|"info"`, `data-needs-acknowledgement` on the 409), `candidate.html`, `shortlists.html`, `_pool_results.html` (status label only), `impact.html`.
- Tests: `tests/test_soft_lock.py` (new); changed: `test_eraser_role.py`, `test_tenant_guard.py`, `test_pod_guard.py`, `test_ceiling_shortcuts.py` (`NEEDS["18"] = 36`), `tests/pii_scan.py` (`submittal_acknowledgements.reason`), and any guard test that lists tables exhaustively (found in C-18-002 by the full suite).
- Proofs and guide: `scripts/proof_18.sh` (new), `scripts/run_proofs.sh` (+18), `docs/guide/HOW-TO.md`.

## Order and risks
1. C-18-001 tests first. Risk: the race test must show the wait (`pg_blocking_pids`), not just the end state.
2. C-18-002 DB. Risk: exhaustive guard tests (grants, FORCE RLS, eraser) and `test_zz_no_pii_in_events.py` (every allowlisted event must be seen): emit the new event once in a C-18-002 DB test. Full suite before commit.
3. C-18-003 check + routes. Risk: the new candidate lock in `add_item` changes an existing path: `test_lock_order.py`, `test_shortlists.py`, `test_erasure.py` must pass; full suite (locks).
4. C-18-004 pages. Risk: another pod's id or name leaking into a page or fragment (AC-18-06 scans for "pod-a"/"Pod A"); existing `data-flag`/`data-status` hooks must stay.
5. C-18-005 `/impact` tile (cut first if late). Risk: none new; counts from events like the other tiles.
6. C-18-006 PROOF prep. Risk: forgetting `CEILING-SHORTCUT-18` fails `test_ceiling_shortcuts.py`; templates changed → every proof script runs.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| [C-18-001](cards/C-18-001.md) | Acceptance tests from SPEC-18 (fail first), incl. AC-18-13 own-submittal skip and the race | all | `tests/test_soft_lock.py` runs and fails for the right reason (missing table / 303 instead of 409 / missing attributes); existing suite untouched | done | opus |
| [C-18-002](cards/C-18-002.md) | Migration 036 (FORCE RLS, grants), ceiling 035, events allowlist, erasure delete + count, PII scan, guard tests | AC-18-07, AC-18-10 | DB / RLS / eraser / guard tests pass; full suite `0 failed` | done | opus |
| [C-18-003](cards/C-18-003.md) | `soft_lock` (+ own-submittal skip, Q2 cover, shortcut) wired into Log contact and shortlist add; candidate lock in `add_item`; form fields, 409 fragment, OpenAPI | AC-18-01–05, 11, 12, 13 | `test_soft_lock.py` (action ACs), `test_shortlists.py`, `test_placement_lock.py`, `test_lock_order.py`, `test_shared_pool_web.py`, `test_no_core_branching.py` pass; full suite (locks) | done | opus |
| [C-18-004](cards/C-18-004.md) | `submitted_elsewhere` status; profile collision fields; `_collision_warning.html` on the candidate page and the shortlist picker (ask / info) | AC-18-06, 08, 13 | `test_soft_lock.py` (page ACs), `test_first_look_ux.py`, `test_shared_pool_web.py`, `test_delivery_lead.py` pass | done | opus |
| [C-18-005](cards/C-18-005.md) | `/impact` "pitch" tile, Silico only | AC-18-09 | `test_soft_lock.py` (impact), `test_impact_panel.py` pass | done | sonnet |
| [C-18-006](cards/C-18-006.md) | Remove ceiling + `CEILING-SHORTCUT-18`; `proof_18.sh` + `run_proofs.sh`; HOW-TO walked over HTTP | AC-18-11 + all (PROOF) | Full pytest `0 failed`; `scripts/run_proofs.sh` 0 FAIL; `test_ceiling_shortcuts.py` pass | done | sonnet |

## Trace check
- [x] Every AC (AC-18-01–13) has at least one card.
- [x] Every card names its ACs.
- [x] C-18-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md (no new dependency; check in the core, tenant config in `tenants.py`; one lock order; append-only pod-private table; ceiling held until PROOF).
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py` passes).

## Human checks
### C-18-004 Warning, status and acknowledged pitch (steps: `docs/plan/cards/C-18-004.md`, "Human checks")
- **H-18-004-1** As Pod A, Log contact on a Silico engineer. As Pod B, open that engineer: the warning ("Already submitted by another pod today…") with a reason box and the status "Submitted in another pod"; Log contact without a reason → the warning stays, nothing logged; tick and give a 20+ character reason → back on the profile, status "Submitted"; Pod A's name or id appears nowhere. Then as the Carbon Bank recruiter, Log contact on any candidate → lands back on the profile (the button now posts through htmx; success is `HX-Redirect`). ACs: AC-18-01, 03, 06, 08, 11.
  Result: pass (Hoang, 2026-12-12)
- **H-18-004-2** Back as Pod A: the engineer shows the warning as information (no reason box), status "Submitted"; Log contact goes through at once. ACs: AC-18-13.
  Result: pass (Hoang, 2026-12-12)

## PROOF log
Full suite: `2156 passed, 12 skipped` (`0 failed`), Gemini's run and re-run in review, Dec 12. `scripts/proof_18.sh`: `30 PASS / 0 FAIL` (re-run in review). `scripts/run_proofs.sh`: all 18 proofs `0 FAIL` as recorded by Gemini; not re-run after the review commit `789e818`: Hoang reruns later (Dec 12). Logs and DB clean under `pii_scan` and `tests/scan_logs.py`.

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-18-01 | pass (HTTP / pytest; human checked: H-18-004-1, 2026-12-12: pass) | `test_action_log_contact_without_acknowledgement_is_409`; `proof_18.sh` step 1 (409, 0 submittals, 0 ack rows) |
| AC-18-02 | pass | `test_action_log_contact_bad_acknowledgement_is_409_and_never_echoes_reason` (6 cases); `proof_18.sh` step 1 (409, reason absent) |
| AC-18-03 | pass (HTTP / pytest; human checked: H-18-004-1, 2026-12-12: pass) | `test_action_log_contact_valid_acknowledgement_commits_submittal_row_and_event`; `proof_18.sh` step 1 (303, 1 ack row, 1 allowlisted event) |
| AC-18-04 | pass | `test_action_shortlist_add_soft_lock_refuses_and_accepts`; `test_action_q2_acknowledgement_covers_until_newer_other_pod_submittal`; `proof_18.sh` step 3 |
| AC-18-05 | pass | `test_action_placed_wins_even_with_valid_acknowledgement`; `proof_18.sh` step 4 (409 placed, 0 new ack rows) |
| AC-18-06 | pass (HTTP / pytest; human checked: H-18-004-1, 2026-12-12: pass) | `test_page_anonymity_never_reveals_other_pod_id_or_name`; `proof_18.sh` step 6 (0 `pod-a`/`Pod A` across profile, pool, 409s, picker, console) |
| AC-18-07 | pass | `test_rls_acknowledgements_pod_private_and_role_grants`; `test_tenant_guard.py`, `test_pod_guard.py`, `test_eraser_role.py`, `test_delivery_lead.py`; `proof_18.sh` step 7 |
| AC-18-08 | pass (HTTP / pytest; human checked: H-18-004-1, 2026-12-12: pass) | `test_page_status_submitted_elsewhere_and_warning_ui`; `proof_18.sh` step 1 (`submitted_elsewhere` → `submitted`) |
| AC-18-09 | pass | `test_impact_pitch_tile_matches_sql_since_demo_reset_silico_only`; `test_impact_panel.py`; `proof_07.sh` (78 PASS), `proof_18.sh` step 8 |
| AC-18-10 | pass | `test_erasure_deletes_acknowledgements_and_pii_scan_covers_reason`; `test_zz_no_pii_in_events.py`; `proof_18.sh` step 9 (`pii_scan` 0 hits, logs clean) |
| AC-18-11 | pass (human checked: H-18-004-1, 2026-12-12: Carbon Bank Log contact lands on the profile) | `test_action_carbon_bank_never_answers_needs_acknowledgement`; `proof_01.sh` (61 PASS), `proof_02.sh` (63 PASS), `proof_18.sh` step 5 |
| AC-18-12 | pass | `test_race_pod_b_plain_post_after_pod_a_contact_gets_409`; `test_race_concurrent_contact_waits_on_candidate_lock_and_gets_409`; `test_race_concurrent_shortlist_add_waits_on_candidate_lock_and_gets_409` (`pg_blocking_pids`) |
| AC-18-13 | pass (HTTP / pytest; human checked: H-18-004-2, 2026-12-12: pass) | `test_action_and_page_own_submittal_skips_ask_and_shows_info_warning`; `proof_18.sh` step 2 (info-only, no inputs, 303 with 0 Pod A ack rows) |

## Done check
- [x] PROOF approved by the human (Hoang, Dec 12).
- [x] `docs/guide/HOW-TO.md` updated for this row: section added or edited, new steps walked over HTTP, steps not walked marked UNVERIFIED, known issue added to the recording runbook box if the row adds one.
