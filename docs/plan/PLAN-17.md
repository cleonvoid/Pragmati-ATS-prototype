# PLAN-17: First-look UX

**Status:** Proof — next: Hoang PROOF approval (browser checks H-17-003-1, H-17-005-1, H-17-006-1 PASS, Dec 12)  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-17](../spec/SPEC-17.md) (approved Dec 11, all leans Q1–Q4) · **Branch:** `feat/17-first-look` (from `docs/readme-refresh`) · **Mode:** full workflow (model per card: Opus for personal data, RLS, DB, events and permissions; Sonnet for copy, templates, proofs and guide)
**Constraint:** No visual restyle (design system arrives Dec 12). Keep every existing `data-*` hook.
**Migration:** `db/migrations/024_screening_disagreements.sql`. `docker-compose.yml` sets `MIGRATIONS_MAX: "023"` from `C-17-002` until `C-17-007` (PROOF-17), which deletes the ceiling line together with `CEILING-SHORTCUT-17` (a helper treating a missing `screening_disagreements` table as no disagreements and hiding the disagree form on the un-migrated local demo DB). The test DB always runs `024`.

## Files that change
- `db/migrations/024_screening_disagreements.sql` (new): `screening_disagreements` table (`FORCE RLS`, `tenant_pod_and_candidate` + `eraser_tenant` policies, `UNIQUE (run_id, candidate_id)`, composite FKs to `screening_runs` and `pods`, `CHECK` on reason, `ON DELETE CASCADE` from `screening_results`; `pragmati_app` `SELECT, INSERT` only; `pragmati_eraser` `SELECT, DELETE` only).
- `docker-compose.yml`: `MIGRATIONS_MAX: "023"` during build (removed in `C-17-007`).
- `app/core/events.py`: `DISAGREE_REASONS`, event `screening_disagreed` `{run_id, candidate_id, reason}`, `"screening_disagreements"` in `ERASED_TABLES`.
- `app/core/erasure.py`: delete `screening_disagreements` for erased candidate right before `screening_results` (under the rank-8 `screening_results` lock) and count it in `candidate_erased.rows`.
- `app/config/tenants.py`: Carbon Bank `hire_ui.nav` → `"Accepted offers"` (Silico stays `"Placements"`), page hints (`page_hints`), Start-here task copy (`start_here_ui`), and shortlist share button/default label (`share_ui`: `"Share with hiring manager"` / `"Hiring manager"` for Carbon Bank; `"Share with client"` / `"Client reviewer"` for Silico).
- `app/core/pool.py`: extend `PoolHit` and `Profile` with `pipeline_status`, `primary_shortlist_id`, and `restricted`, computed in SQL under caller's RLS using `placement_locks_candidate` passed in by the web layer.
- `app/core/shortlists.py`: extend internal `shortlist_view()` items with `email` and `phone` from `candidates` (under `tenant_tx` RLS; zero change to guest queries).
- `app/core/screening.py`: `disagree()` (validates reason, checks result status in `('scored', 'insufficient_evidence')`, `INSERT ... ON CONFLICT DO NOTHING`, emits `screening_disagreed`), `load_run()` joins disagreements, plus `CEILING-SHORTCUT-17` (`disagreements_installed(conn)`).
- `app/web/routes.py`: `home()` computes live persona task counts for Start here while keeping scope summary (`notes`, `candidates`, `restricted`, `visible_count`).
- `app/web/pool.py`: `GET /pool` renders initial `pool.search()` results without emitting `pool_search`; passes `placement_locks_candidate` to `pool.search()` and `pool.get_profile()`.
- `app/web/shortlists.py`: `POST /shortlists/{sid}/items` redirects to `/shortlists/{sid}?added=<item_id>` (UUID only); `GET /shortlists/{sid}` parses optional `added` UUID; `POST /shortlists/{sid}/links` applies tenant default `reviewer_label` when blank and renders `shortlist.html` (`200` + `LINK_HEADERS`) with one-time `new_link` callout.
- `app/web/screening.py`: `POST /requisitions/{rid}/screenings/{run_id}/results/{cid}/disagree`; plain-English `status_text()` for `failed` codes and `HALT_TEXT`.
- Templates: `base.html`, `home.html`, `pool.html`, `_pool_results.html`, `candidate.html`, `shortlist.html`, `shortlists.html`, `imports.html`, `hires.html`, `requisitions.html`, `_screening_results.html`, `impact.html`.
- Tests (new): `tests/test_first_look_ux.py`, `tests/test_shortlist_contacts.py`, `tests/test_screening_disagree.py`.
- Tests (changed): `tests/test_tenant_guard.py`, `tests/test_pod_guard.py`, `tests/test_eraser_role.py`, `tests/test_delivery_lead.py`, `tests/conftest.py` (`FAILED_TEXT`), `tests/test_screening_pages.py`, `tests/test_screening_worker.py`.
- Proofs & guide: `scripts/proof_16.sh` (plain failure text), `scripts/proof_17.sh` (new), `scripts/run_proofs.sh` (+ `17`), `docs/guide/HOW-TO.md`.

## Order and risks
1. `C-17-001` acceptance tests first — risk: changing `FAILED_TEXT` here would break existing tests before `C-17-003`; keep existing test files untouched in `C-17-001` so only the new test files fail first, then update existing failure-text assertions inside `C-17-003`.
2. `C-17-002` migration `024`, events, erasure, guard tests — risk: four existing guard tests (`test_tenant_guard`, `test_pod_guard`, `test_eraser_role`, `test_delivery_lead`) enforce exhaustive table/grant coverage; update all four in this card and run the full suite before committing. Risk: `test_zz_no_pii_in_events.py` checks every event in `ALLOWED` is seen; add a temporary or direct emission check in `C-17-002` (or emit in `test_screening_disagree.py` once `C-17-003` lands — verify `test_zz_no_pii_in_events.py` passes in `C-17-002` by testing `emit(conn, "screening_disagreed", ...)` in the DB card test).
3. `C-17-003` screening disagreement + plain failure wording — risk: concurrent disagree and erasure serialize on `screening_results` (rank 8: FK `FOR KEY SHARE` vs `FOR UPDATE`); prove with a real race test showing the wait (`pg_blocking_pids`). Risk: `CEILING-SHORTCUT-17` must follow the marker pattern checked by `tests/test_ceiling_shortcuts.py`.
4. `C-17-004` pipeline status, Pool initial load, *"Not given by the board"*, Candidate header **Add to shortlist** — risk: `app/core/pool.py` must never name a client (`test_no_core_branching.py`); pass `placement_locks_candidate` from `app/web/pool.py`. Risk: `GET /pool` initial load must NOT emit `pool_search` so existing search-event counts don't shift.
5. `C-17-005` shortlist contacts + one-click Share — risk: contacts must never leak into guest pages, `pragmati_guest`, redirect `Location` headers (`?added=<item_id>` UUID only), logs, or events; `POST /shortlists/{sid}/links` rendering `shortlist.html` must keep all 5 `LINK_HEADERS`, `data-guest-url`, and 0 token occurrences on `GET /shortlists/{sid}`.
6. `C-17-006` nav labels, page hints, Start here, empty states — risk: `test_foundation_web.py` checks `Candidates visible: 15/16/40`, pod notes, and HR restricted block on `/`, and `test_handoff_web.py` checks `href="/hires"`; keep the compact "Your access scope" block and every `data-nav` + bare `<main>` intact.
7. `C-17-007` remove ceiling & shortcut, proofs, HOW-TO — risk: forgetting `CEILING-SHORTCUT-17` breaks `test_ceiling_shortcuts.py`; updating `proof_16.sh` line 120 must match the new plain timeout wording; full pytest + `scripts/run_proofs.sh` run at PROOF.

## Cards
<!-- Model: opus for a card touching signatures, concurrency, RLS, migrations, the outbox or a 500 ms path; sonnet for
     pages, templates, fixtures, README, and cards whose tests are already written. Opus wins when both apply. -->
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| [C-17-001](cards/C-17-001.md) | Acceptance tests from `SPEC-17` (fail first) | `AC-17-01`–`12` | New test files run and fail for the right reason (missing table, route, attributes, or text); existing suite untouched | done | opus |
| [C-17-002](cards/C-17-002.md) | Migration `024_screening_disagreements.sql` (`FORCE RLS`, grants, `MIGRATIONS_MAX=023`), `events.py` allowlist, `erasure.py` delete + count, guard tests | `AC-17-08`, `AC-17-10` | DB/RLS/eraser/guard tests + full suite pass (`0 failed`) | done | opus |
| [C-17-003](cards/C-17-003.md) | `screening.disagree()` + `POST .../disagree` + `CEILING-SHORTCUT-17`; plain `status_text()` & `HALT_TEXT` + `data-reason-code` + update old failure-text tests | `AC-17-09`, `AC-17-11` | `test_screening_disagree.py`, `test_screening_pages.py`, `test_screening_worker.py`, `test_sim_faults.py`, `test_zz_no_pii_in_events.py` pass | done | opus |
| [C-17-004](cards/C-17-004.md) | `pool.py` pipeline status + next action (RLS-safe, `placement_locks_candidate`); `GET /pool` initial load (no `pool_search` event); *"Not given by the board"*; Candidate header **Add to shortlist** | `AC-17-02`, `AC-17-04`, `AC-17-05` | `test_first_look_ux.py` (status/pool), `test_shared_pool_web.py`, `test_placement_lock.py`, `test_delivery_lead.py`, `test_no_core_branching.py` pass | done | opus |
| [C-17-005](cards/C-17-005.md) | Internal `shortlist.html` email/phone + Copy + `?added=<item_id>` highlight (0 guest leaks); one-click Share (`tenants.py` `share_ui`, optional label, inline `200` + `LINK_HEADERS` + `data-guest-url` + Copy) | `AC-17-06`, `AC-17-07`, `AC-17-12` | `test_shortlist_contacts.py`, `test_shortlists.py`, `test_guest_links.py`, `test_guest_role.py`, `test_cv_text_paths.py` pass | done | opus |
| [C-17-006](cards/C-17-006.md) | Nav labels (`Start here`, `Board imports`, `Accepted offers`/`Placements`), `data-page-hint` on all internal pages, **Start here** (`/`) with persona tasks + preserved RLS scope block, actionable empty states | `AC-17-01`, `AC-17-03`, `AC-17-05` | `test_first_look_ux.py`, `test_foundation_web.py`, `test_handoff_web.py`, `test_inspector.py` pass | done | sonnet |
| [C-17-007](cards/C-17-007.md) | Remove `MIGRATIONS_MAX` + `CEILING-SHORTCUT-17`, update `scripts/proof_16.sh`, add `scripts/proof_17.sh` to `scripts/run_proofs.sh`, update & HTTP-walk `docs/guide/HOW-TO.md` | `AC-17-13` | Full pytest (`0 failed`), `scripts/run_proofs.sh` (`0 FAIL` across all 14 proofs), `test_ceiling_shortcuts.py` pass | done | sonnet |

## Trace check
- [x] Every AC (`AC-17-01`–`13`) has at least one card.
- [x] Every card names its ACs.
- [x] `C-17-001` is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in `CLAUDE.md` (no new dependency; client copy in `tenants.py`; `pragmati_app` keeps no `UPDATE` on `screening_results`; disagree FK serializes with erasure on rank 8; `MIGRATIONS_MAX` ceiling held until PROOF).
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py` passes).

## Human checks
### C-17-003 Screening trust & plain failures (steps: `docs/plan/cards/C-17-003.md`, "Human checks")
- **H-17-003-1** On a finished screening run, flag a scored CV with **Disagree with this score** (fixed reason) → badge persists after reload; timed-out CV reads *"The AI didn't answer in time. Use Retry failed CVs."* ACs: `AC-17-09`, `AC-17-11`.
  Result: PASS (Hoang, Dec 12, on `full-app` @ `4ed1586`). Setup the steps lacked: open a Pod A seat in Bench ERP first; fault timeout ×6 for the 2-CV run (×3 is shared between CVs: B-58); one criterion starting with a word the CVs contain (`Go experience in production`), since the sim quotes on the first word.

### C-17-005 Shortlist contacts & one-click share (steps: `docs/plan/cards/C-17-005.md`, "Human checks")
- **H-17-005-1** Shortlist a candidate as Carbon Bank Recruiter → highlighted row shows email & phone with working **Copy** button; click **Share with hiring manager** → one-time URL callout appears with working **Copy link** button; reload shortlist → URL gone; open link in private window → masked CV with 0 contact info. ACs: `AC-17-06`, `AC-17-07`, `AC-17-12`.
  Result: PASS (Hoang, Dec 12, on `full-app` @ `4ed1586`). The contacts show on `/shortlists/<id>?added=…` after **Add to shortlist** → **Add here**, not in the Pool. The added row carries `data-added-item` but has no visible highlight (AC-17-06 asks only for the marker); a CSS highlight follows FIX-06 as a small change (Hoang, Dec 12).

### C-17-006 First-look navigation, Start here & Pool (steps: `docs/plan/cards/C-17-006.md`, "Human checks")
- **H-17-006-1** Sign in as Carbon Bank Recruiter → **Start here** shows 3 plain tasks + scope summary; **Pool** loads immediately with Status, Next action, and *"Not given by the board"*; nav labels and page hints read clearly with no layout breaks. ACs: `AC-17-01`, `AC-17-02`, `AC-17-03`, `AC-17-04`, `AC-17-05`.
  Result: PASS (Hoang, Dec 12, on `full-app` @ `4ed1586`): Carbon Bank Recruiter, Silico Pod A and Delivery lead.

## PROOF log
Dec 11, on `feat/17-first-look`, demo DB with migration `024_screening_disagreements.sql` applied (no ceiling, no `CEILING-SHORTCUT-17`).
Full pytest suite: **`1857 passed, 12 skipped, 1 warning in 410.61s`** (`0 failed`).
All 14 proof scripts (`scripts/run_proofs.sh`): **0 FAIL** — `01` (61), `02` (63), `03` (129, includes `02`), `05` (27), `06` (37), `07` (78), `08` (78), `09` (141), `10` (113), `14` (62), `15` (90), `17` (30), `16` (63), `deploy` (40).
Human checks (Hoang, Dec 12, on `full-app` @ `4ed1586`, row 17 already merged): `H-17-003-1` PASS, `H-17-005-1` PASS (no visible highlight on the added row; CSS small change after FIX-06), `H-17-006-1` PASS. Details in "Human checks".

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-17-01 | pass (human checked: H-17-006-1, Dec 12) | `test_first_look_ux.py` (`test_nav_labels_*`), `test_carbon_bank_unchanged.py`, `proof_17.sh` section 1 |
| AC-17-02 | pass (human checked: H-17-006-1, Dec 12) | `test_first_look_ux.py` (`test_pipeline_status_*`), `test_delivery_lead.py`, `proof_17.sh` sections 2–3 |
| AC-17-03 | pass (human checked: H-17-006-1, Dec 12) | `test_first_look_ux.py` (`test_start_here_*`), `test_foundation_web.py`, `proof_17.sh` section 1 |
| AC-17-04 | pass (human checked: H-17-006-1, Dec 12) | `test_first_look_ux.py` (`test_blank_seniority_*`), `proof_17.sh` section 2 |
| AC-17-05 | pass (human checked: H-17-006-1, Dec 12) | `test_first_look_ux.py` (`test_pool_initial_load_*`, `test_empty_states_*`), `test_withdrawn_banner.py`, `proof_06.sh` (37/0), `proof_17.sh` section 2 |
| AC-17-06 | pass (human checked: H-17-005-1, Dec 12) | `test_shortlist_contacts.py` (`test_shortlist_shows_contacts_*`), `proof_17.sh` section 3 |
| AC-17-07 | pass (human checked: H-17-005-1, Dec 12) | `test_shortlist_contacts.py` (guest HTML, `pragmati_guest`, URL, events), `test_guest_role.py`, `test_cv_text_paths.py`, `proof_09.sh` (141/0), `proof_17.sh` sections 3 & 5 |
| AC-17-08 | pass | `test_screening_disagree.py` (`test_screening_disagreements_table_rls_and_grants`), `test_tenant_guard.py`, `test_pod_guard.py`, `test_eraser_role.py`, `test_delivery_lead.py` |
| AC-17-09 | pass (human checked: H-17-003-1, Dec 12) | `test_screening_disagree.py` (`test_disagree_happy_path_*`, `test_disagree_blocks_recruiter_*`, `test_screening_disagreed_event_allowlist`), `test_zz_no_pii_in_events.py`, `proof_17.sh` section 4 |
| AC-17-10 | pass | Migration `025_disagreement_fk_drop.sql` drops redundant `candidate_id` FK (eliminating AB-BA deadlock with erasure); `test_screening_disagree.py` (`test_erasure_deletes_and_counts_disagreements`, `test_disagree_and_erase_serialize_on_screening_result` with candidate-first lock + `pg_blocking_pids`, `test_disagree_does_not_deadlock_while_erasure_holds_candidate_lock`), `proof_17.sh` section 4 |
| AC-17-11 | pass (human checked: H-17-003-1, Dec 12) | `test_screening_disagree.py` (`test_plain_english_*`, `test_run_page_exposes_*`), `test_screening_pages.py`, `test_screening_worker.py`, `test_screening_retry.py`, `test_sim_faults.py` (all against pinned `SPEC_FAILED_TEXT` in `conftest.py`), `proof_16.sh` (63/0) |
| AC-17-12 | pass (human checked: H-17-005-1, Dec 12) | `test_shortlist_contacts.py` (`test_one_click_share_*`, incl. Share hidden on empty shortlist), `test_shortlists.py`, `proof_09.sh` (141/0), `proof_17.sh` section 3 |
| AC-17-13 | pass (human checks done Dec 12; proofs as recorded in merge `4ed1586`: all 14, 0 FAIL) | Full suite after review fixes: `0 failed / 1858 passed, 12 skipped` (Dec 11, with migration `025`); earlier full run of all 14 proofs `0 FAIL` (live proof rerun skipped per Hoang after review-fix template edits); `test_no_core_branching.py` & `test_ceiling_shortcuts.py` pass; `docs/guide/HOW-TO.md` updated and HTTP-walked by `proof_17.sh` |

## Done check
- [ ] PROOF approved by the human.
- [ ] `docs/guide/HOW-TO.md` updated for this row: section added or edited, new steps walked over HTTP, steps not walked marked UNVERIFIED, known issue added to the recording runbook box if the row adds one.
