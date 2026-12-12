# PLAN-20: Demo cases pack + names on the run page

**Status:** Done (PROOF Dec 13; merged into full-app on Hoang's instruction; browser checks H-20-004-1, H-20-004-2, H-20-005-1, H-20-006-1 still open)  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-20](../spec/SPEC-20.md) (approved Dec 12 with SPEC STOP changes 1 and 4; PLAN STOP proposes changes A and B below) · **Branch:** `feat/20-demo-pack` (from `full-app`) · **Mode:** fast lane (PLAN and PROOF keep their STOPs)
**Migration:** none. **Timebox:** Dec 13. If late, cut to the 3 cases (ROADMAP-03 cut order, item 1): C-20-002 writes only the Credit Director, the Java Architect and the Go/K8s engineer; FR-20-07 stays.

## SPEC changes at this STOP
- **A. Chunks (decided, Hoang, Dec 12; SPEC and INTENT reworded).** `CHUNK_CHARS` stays 120,000, so the 11k and 14k CVs are one chunk each. AC-20-05 and AC-20-06 now read: the CV is read in full, the ingest badge shows its full character count, and at least one cited quote starts after character 4,096 (page 3 or later).
- **B. Injection phrase (decided, Hoang, Dec 12): fix it now.** B-65 is pulled into this row as **C-20-007** (FR-20-08, AC-20-12): the detector learns rank/percentile phrasing, rules version d2 → d3, and the AppSec CV uses the Data Room's original "Rank 99%" line.

## Design (one paragraph each)
- **Pack file.** `scripts/build_demo_pack.py` writes `fixtures/demo/demo_pack.json` once (committed; edit the script, not the JSON, like `tricky_cvs.csv`). Shape: `{"carbon_bank": {"requisition": {title, headcount, branch_code, criteria}, "candidates": [...]}, "silico": {"requisition": {title, pod_id, criteria}, "candidates": [...], "submittals": [{case, pod_id, contacted_days_ago}]}}`. A candidate is `{case, name, email, phone, skills, seniority, cv}`; `case` (`cb-01`…, `si-01`…) goes into the marker. Contacts: `test.<slug>.pack@example.vn`, phones `0912000301`… (tricky uses …201–208). CV pages are hand-written bilingual text, not the seed's generator, so they read like a real CV.
- **Loader** (`app/seed.py`, next to `run`): `load_demo_pack(start_runs=False)`. It refuses if `candidates` is empty, returns "already loaded" if any `candidate_sources.external_ref like 'demo-pack:%'`, validates the file (required keys, the selection skill on every run case, no key or value named score/band/quote), then in **one transaction** as superuser inserts candidates and sources with the existing `insert_candidate` / `insert_source` (`board='seed'`, `external_ref='demo-pack:<case>'`) and the Silico submittals. For requisitions: Carbon Bank via `seed_requisitions`' `as_role` pattern (app creates, branch and hq_risk approve, so the existing trigger opens it), then sets criteria as the app role. Silico via the same insert `open_from_seat` does (`source='erp'`, `external_ref='demo-pack:si-req'`, `status='open'`). Then `emit(demo_pack_loaded, {candidates, requisitions, submittals})` once per tenant, under that tenant's context, with only its own counts (Hoang, C-20-003 STOP). A failure rolls back and prints only the exception class and the constraint name.
- **Pre-run (hosted only).** With `start_runs=True`, after the commit, for each tenant: `tenant_tx(Persona(tenant, pod, "recruiter"))` as `pragmati_app`, `plan_run(conn, req_id, scorer, skill=<selection skill>)`, then `start_run(conn, plan, scorer)`, with the scorer from `app.adapters.scoring` exactly as the web Start route builds it. `Refused` prints its code and exits 1. Same functions, same events, same outbox as the button.
- **Run page.** `load_run` adds `c.full_name, c.seniority, c.skills` to its existing `left join candidates` (RLS decides). `_screening_results.html` shows `r.full_name` and the role line (`seniority · first 3 skills`) where it shows "Candidate {{ loop.index }}" today, in the summary row and the card header, and falls back to that text when `full_name` is none. No new `data-*`; none removed.
- **Scripts.** `fullapp_mode.sh demo` runs `docker compose exec -T app python -m app.seed --demo-pack` after its env check. `demo_reset.sh` runs `--demo-pack --start-runs` after `--reset`. `require_proof_env.sh` adds one `psql` count of `demo-pack:` source rows and refuses when it is > 0.
- **Tests.** A pack test can't leave pack rows in `pragmati_test` (seed counts): `tests/test_demo_pack.py` uses `fresh_db` and ends with `reset_database()` in a fixture finalizer. Model-request checks use `AI_SCORING=sim` against the test sims on :8101, as `test_screening_worker.py` does.

## Files that change
- `scripts/build_demo_pack.py` (new), `fixtures/demo/demo_pack.json` (new, generated), `fixtures/demo/README.md` (pack section).
- `app/seed.py`: `load_demo_pack`, `--demo-pack`, `--start-runs`, docstring.
- `app/core/events.py`: `demo_pack_loaded` in `ALLOWED` (counts only).
- `app/core/screening.py`: `load_run` selects three more columns; `IMPERATIVE` rank/percentile phrasing, `INJECTION_RULES_VERSION = "d3"` (C-20-007).
- `app/web/templates/_screening_results.html`: name + role, with the fallback.
- `scripts/fullapp_mode.sh`, `scripts/demo_reset.sh`, `scripts/require_proof_env.sh`, `scripts/proof_deploy.sh` (pack + runs check).
- `tests/test_demo_pack.py` (new), `tests/pii_scan.py` (`demo_pack_pii()`, used wherever `tricky_sample_pii()` is), `tests/test_zz_no_pii_in_events.py` (sees `demo_pack_loaded`), `tests/test_screening_pages.py` (names).
- `scripts/proof_20.sh` (new), `scripts/run_proofs.sh` (+20), `docs/guide/HOW-TO.md` (1.5, 1.6, 3.13, new 3.25, known issues), `docs/deploy/RUNBOOK.md` (demo_reset line).

## Order and risks
1. C-20-001 tests first. Risk: a pack test that forgets the reset breaks later count tests: the finalizer is part of the card's done-check.
2. C-20-007 detector (B-65). Risk: a false positive on ordinary CV lines removes their evidence; the ordinary list in the tests is the guard. A version bump turns every cached score into a miss (intended, FR-15-25); any test that pins "s1-d2" changes with it.
2b. C-20-002 pack file. Risk: a pack CV value the masker misses (a footer phone form, the GitHub URL) → leftover check holds it back; the card runs the masker and the leftover check over every pack CV, and only `cb-05` (disguised email) may be held.
3. C-20-003 loader + pre-run. Risk: the Carbon Bank requisition must be opened by the real approver roles (the trigger refuses the superuser); `start_run` takes the requisition lock (rank 1) in its own transaction, nothing else held.
4. C-20-004 run page names. Risk: a name in the polled fragment's URL or an `hx-*` attribute (it must be in text only); L9 fallback.
5. C-20-005 scripts. Risk: `require_proof_env.sh` is sourced by every proof: one wrong exit code blocks them all. Full suite + `run_proofs.sh` on the plain seed.
6. C-20-006 PROOF prep. Risk: `proof_deploy.sh` takes long and needs the throwaway project; run it once at PROOF.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| [C-20-001](cards/C-20-001.md) | Acceptance tests from SPEC-20 (fail first), with the DB reset finalizer | all | `tests/test_demo_pack.py` runs and fails for the right reason (no pack file / no `load_demo_pack` / "Candidate 1" instead of a name); later tests' counts unchanged | todo | opus |
| [C-20-008](cards/C-20-008.md) | **Added at the C-20-006 STOP (Hoang):** pack CV wording only, so the outcomes tell the demo story: cb-01 top Band A, the partial fits (cb-03, si-05) Band B with visible missing signals, none "Manual Review Required" | AC-20-05, 06, 13 | `test_demo_pack.py` outcome test (fake model), `proof_20.sh` 0 FAIL; no scorer change | done | sonnet |
| [C-20-007](cards/C-20-007.md) | **Built second**, before C-20-002: injection detector catches rank/percentile phrasing (B-65), rules version d3 | AC-20-12 | detector tests fail first, then pass; `test_screening_validate.py`, `test_screening_worker.py`, `test_leftover_check.py`, `test_masking.py` pass; `proof_15.sh`, `proof_16.sh` 0 FAIL (injection proofs) | todo | opus |
| [C-20-002](cards/C-20-002.md) | `build_demo_pack.py` + `demo_pack.json` (5 + 6 cases, 2 requisitions' criteria), README, `demo_pack_pii()` | AC-20-01, 04, 05, 06, 09 | file tests pass: no score keys, contacts unique vs seed + tricky, selection skills absent from the seed, masker + leftover check over every pack CV (only `cb-05` held), AppSec line flagged | todo | opus |
| [C-20-003](cards/C-20-003.md) | `load_demo_pack` + `--demo-pack` / `--start-runs`, `demo_pack_loaded` event | AC-20-02, 03, 05, 06, 07, 10 (runs) | loader tests pass (once, twice, empty DB, planted collision, runs started by `start_run` and finished by the worker); `test_zz_no_pii_in_events.py`, `test_screening_runs.py` pass | todo | opus |
| [C-20-004](cards/C-20-004.md) | Names + role on the run page (`load_run`, `_screening_results.html`) | AC-20-08, 09 | name tests pass (owning pod, L9 fallback, erased fallback, other pod 404, hooks); `test_screening_pages.py`, `test_screening_isolation.py`, `test_design_system*` pass; `proof_15.sh`, `proof_19.sh` | todo | opus |
| [C-20-005](cards/C-20-005.md) | `fullapp_mode.sh demo`, `demo_reset.sh`, `require_proof_env.sh` guard, `proof_deploy.sh` check | AC-20-01, 10 | shared scripts: full suite `0 failed`; `run_proofs.sh` refuses with the pack loaded and passes after `--reset` | todo | opus |
| [C-20-006](cards/C-20-006.md) | `proof_20.sh`, `run_proofs.sh`, HOW-TO, RUNBOOK | AC-20-11, 13, 14 | `proof_20.sh` 0 FAIL; HOW-TO steps walked over HTTP | todo | sonnet |

## Trace check
- [x] Every AC has at least one card.
- [x] Every card names its ACs.
- [x] C-20-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md: no migration, no new dependency; the loader uses the real roles for requisitions and the real `plan_run` / `start_run` for runs; `app/core/` changes are one SELECT and one allowlist entry, naming no tenant.
- [x] No tenant names in `app/core/` (the loader lives in `app/seed.py`, outside the core).

## Human checks
### C-20-004 Names on the run page (steps: `docs/plan/cards/C-20-004.md`, "Human checks")
- **H-20-004-1** Demo mode, Carbon Bank recruiter: Start screening on "Corporate Credit Director" with skill `Corporate Lending`; each card and summary row shows a Vietnamese name and role; the Credit Director's ingest badge shows its full character count (~11k) and a cited quote starts after character 4,096 (page 3+); one card shows Missing signals; the disguised-email CV reads "Not screened: personal data left…". ACs: AC-20-05, AC-20-08.
  Result:
- **H-20-004-2** Same for Silico Pod A on "Principal Java Architect" with `Spring Boot`: the Java Architect's badge shows its full count (~14k) with a cited quote after character 4,096; no footer phone or GitHub URL in any quote, the AppSec card shows "possible instructions in CV", no "demo" text or chip on any profile. ACs: AC-20-02, AC-20-06.
  Result:
### C-20-006 Run table (steps: `docs/plan/cards/C-20-006.md`)
- **H-20-006-1** Demo mode, Carbon Bank recruiter, a normal window (about 1440 px): on the "Corporate Credit Director" run page every table column (Candidate, AI confidence band, CV extraction, Status) is fully visible; names and roles are readable with a capital ("Lead · …"); one row says "Held for review: possible hidden contact". Same for Pod A's run. ACs: AC-20-13.
  Result:
### C-20-005 Hosted pre-run (steps: `docs/plan/cards/C-20-005.md`, "Human checks")
- **H-20-005-1** After `scripts/demo_reset.sh` on the hosted demo: both run pages already show evidence cards with names. ACs: AC-20-10.
  Result:

## PROOF log
| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-20-01 | pass | test_demo_pack_plain_seed_has_none, _plain_seed_never_loads_it, _proof_guard_*; proof_20 §0 (plain seed: 0 pack rows, 0 runs); run_proofs 0 FAIL |
| AC-20-02 | pass | test_demo_pack_loads_once_with_no_runs, _second_load_changes_nothing; proof_20 §1 (5 + 6 candidates, 2 open requisitions, 0 runs, event per tenant) |
| AC-20-03 | pass | test_demo_pack_refuses_an_empty_database, _collision_rolls_back_and_names_no_one |
| AC-20-04 | pass | test_demo_pack_holds_no_score_band_or_quote |
| AC-20-05 | pass | test_demo_pack_carbon_bank_run_reads_long_cv_in_full; proof_20 §2 (badge = full count, quote past 4,096, Missing signals, leftover_email, 4 model requests) |
| AC-20-06 | pass | test_demo_pack_silico_run_masks_flags_and_misses; proof_20 §3 (badge, quote past 4,096, one instructions flag, no phone/GitHub/name in any model request) |
| AC-20-07 | pass | test_demo_pack_go_engineer_soft_lock; proof_20 §5 (409 needs_acknowledgement, no pod name) |
| AC-20-08 | pass | test_demo_pack_run_page_names_and_roles, _other_pod_and_tenant_404, _l9_name_only_for_hr_exec, _erased_candidate_unnamed; proof_20 §2–4 |
| AC-20-09 | pass | test_demo_pack_names_reach_no_model_event_outbox_or_log; proof_20 §6 (events, outbox 0; scan_logs 0 found) |
| AC-20-10 | pass | test_demo_pack_start_runs_uses_the_normal_start_path, _scripts_load_it_where_the_spec_says; proof_deploy 44 PASS (demo_reset loads the pack, both runs finish within 60 s); hosted run on the real server: H-20-005-1 open |
| AC-20-11 | pass | Dec 13: full suite 2215 passed, 12 skipped, 0 failed; run_proofs.sh (all 20 scripts) exit 0, every proof 0 FAIL (proof_20 49, proof_deploy 44); HOW-TO 3.25 new, 1.5, 1.6, 3.13, 4.3, 5.1, known issues and Unverified updated; RUNBOOK 4 |
| AC-20-12 | pass | test_demo_pack_detector_flags_rank_instructions, _leaves_rank_achievements_alone, _rules_version_d3; proof_15 and proof_16 injection checks 0 FAIL |
| AC-20-13 | pass | test_demo_pack_run_table_capitalises_role_and_labels_held_back_cv; proof_20 §2; screenshots docs/design-compare/20-cb-run.png, 20-si-run.png (gitignored) at 1440 px: every table column visible; browser check H-20-006-1 open |
| AC-20-14 | pass | test_demo_pack_fake_model_quotes_share_words_with_their_claim, _fake_model_evidence_rules, _demo_story_outcomes (C-20-008); test_openrouter_adapter, test_screening_worker, test_prompt_injection updated to the new scores |

## Done check
- [x] PROOF approved by the human (Hoang, Dec 13: ordered the merge after the suite and proofs; the four browser Human checks above are still open, with blank results).
- [x] `docs/guide/HOW-TO.md` updated for this row: section added or edited, new steps walked over HTTP, steps not walked marked UNVERIFIED, known issue added to the recording runbook box if the row adds one.
