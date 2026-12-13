# PROOF-13: Job posting to boards

**Date:** Dec 11, 2026 · **Branch:** `feat/13-job-posting` (off `docs/readme-refresh`) · **Plan:** [PLAN-13](../plan/PLAN-13.md) · **Spec:** [SPEC-13](../spec/SPEC-13.md)
**Stack:** `ats-fullapp` (`docker-compose.yml` with `MIGRATIONS_MAX` removed; migration `024_job_postings.sql` applied on demo and test DBs).

## Automated test suite
- Full suite (`docker compose -p ats-fullapp exec -T app pytest -rN --no-header -o addopts=""`): **1855 passed, 12 skipped, 0 failed** (`exit 0`, 5m53s).
- Zero tenant/client/board names in `app/core/` (`tests/test_no_core_branching.py` passes).
- Outbound `SimJobBoards` adapter never touches DB and sets `Delivery.retryable` on every return (`tests/test_adapters_no_db.py` passes).
- Lock order (`"job posting": 4` right after `"outbox row": 3`) passes static and runtime guards (`tests/test_lock_order.py`).
- `pragmati_approver` retains exact allowlisted grants with zero access to `job_postings` (`tests/test_approver_role.py`).
- Tenant RLS, pod RLS, delivery lead, CV route classification, PII/event allowlist, sims landing page, and foundation web checksum guards all pass.

## Live proof scripts (all 14 — 0 FAIL)
| Script | Result | Notes |
| --- | --- | --- |
| `scripts/proof_01.sh` | **61 PASS / 0 FAIL** | Pool, pod isolation, merge, submittals |
| `scripts/proof_02.sh` | **63 PASS / 0 FAIL** | Direct hire & PeopleCore hand-off |
| `scripts/proof_03.sh` | **129 PASS / 0 FAIL** | Bench ERP + Payroll hand-off |
| `scripts/proof_05.sh` | **27 PASS / 0 FAIL** | Job-board imports |
| `scripts/proof_06.sh` | **37 PASS / 0 FAIL** | Retention & erasure |
| `scripts/proof_07.sh` | **78 PASS / 0 FAIL** | Guest links |
| `scripts/proof_08.sh` | **78 PASS / 0 FAIL** | Blind CV masking |
| `scripts/proof_09.sh` | **141 PASS / 0 FAIL** | AI screening |
| `scripts/proof_10.sh` | **113 PASS / 0 FAIL** | Requisitions & approver role |
| `scripts/proof_13.sh` | **39 PASS / 0 FAIL** | Job posting to boards, careers page, close/takedown, fault retry, source_tag attribution |
| `scripts/proof_14.sh` | **62 PASS / 0 FAIL** | Stand-in & live safety |
| `scripts/proof_15.sh` | **90 PASS / 0 FAIL** | Hardening & security |
| `scripts/proof_16.sh` | **63 PASS / 0 FAIL** | Demo controls, AI pause, Inspector, tricky CVs |
| `scripts/proof_deploy.sh` | **40 PASS / 0 FAIL** | Deploy smoke checks |

## Log & PII scan
- `docker compose -p ats-fullapp logs --no-color app sims worker | docker compose -p ats-fullapp exec -T app python tests/scan_logs.py`:
  `scan_logs: 169 log lines, 620 personal values checked, 0 found, 0 API key prefixes ('sk-or-') found`
- `docker compose -p ats-fullapp logs --no-color app | grep -c "status=500"`: **`0`**

## Acceptance check evidence
| AC | Status | Evidence |
| --- | --- | --- |
| AC-13-01 | pass | `test_postings_core.py`, `test_postings_web.py`; `proof_13.sh` §1: pending requisition publish → `409`; direct SQL `INSERT INTO job_postings` for pending req refused by `job_postings_require_open_requisition`; `pragmati_app` direct SQL `UPDATE requisitions SET status = 'open'` refused by `requisitions_check_transition`. |
| AC-13-02 | pass | `test_postings_core.py`, `test_postings_sim.py`, `test_postings_web.py`; `proof_13.sh` §2: publishing open Carbon Bank req to all 4 channels delivers 4 live postings to `/sim/boards` and `GET /careers/carbon_bank`; repeat publish and repeated worker runs leave exactly 4 rows in `job_postings` and 4 in `sim_board_postings`. |
| AC-13-03 | pass | `test_postings_web.py`, `test_no_core_branching.py`, `test_adapters_no_db.py`; `proof_13.sh` §3: Silico open seat publishes to `linkedin` + `careers` (`303`, 2 live); requesting `itviec` for Silico → `422`. |
| AC-13-04 | pass | `test_postings_core.py`, `test_postings_web.py`; `proof_13.sh` §6: `POST /requisitions/{id}/close` sets `closed`, worker removes all 4 postings in `job_postings` and `sim_board_postings`, role disappears from `GET /careers/carbon_bank`, posting closed req → `409`. |
| AC-13-05 | pass | `test_postings_core.py`, `test_postings_sim.py`; `proof_13.sh` §4: `topdev` `503` ×3 → 3 attempts → `failed` (`http_503`), manual **Retry** → `live` (`round = 2`); permanent `400` fails after 1 attempt (`test_postings_core.py`). |
| AC-13-06 | pass | `test_postings_import.py`, `test_shared_pool_import.py`; `proof_13.sh` §5: row-level `source_tag` (sample export from `/sim/boards`) and job-level `source_tag` (`POST /v1/candidates/import`) both write `(source_tag, posting_id)` to `candidate_sources` and render `data-source-tag` on `/candidates/{id}?tab=sources`; existing 3 fixtures keep exact `42 / 21 / 2` counts. |
| AC-13-07 | pass | `test_postings_web.py`, `test_approver_role.py`, `test_delivery_lead.py`; `proof_13.sh` §2–§3: approvers `403` + 0 DB grants on `job_postings`; `silico_delivery_lead` `403`; other pod `404`; logged-out `GET /careers/carbon_bank` `200` with 0 pod IDs & 0 emails; unknown tenant `404`. |
| AC-13-08 | pass | All guard tests pass in full suite (`test_tenant_guard`, `test_pod_guard`, `test_approver_role`, `test_delivery_lead`, `test_lock_order`, `test_adapters_no_db`, `test_no_core_branching`, `test_cv_text_paths`, `test_zz_no_pii_in_events`, `test_foundation_web`, `test_sims_landing`); `proof_13.sh` §7 `pii_scan` = `0`. |
| AC-13-09 | pass | `proof_13.sh` (`39 PASS / 0 FAIL`), all 14 live proofs `0 FAIL`, full pytest `1855 passed, 12 skipped, 0 failed`, `scan_logs.py` `0 found`, `0` 500s, `docs/guide/HOW-TO.md` updated with §3.19; H-13-005-1..3 PASS (Dec 11, Hoang). |

## Human browser checks (Hoang, Dec 11, 2026)
- **H-13-005-1** Publish to boards & careers page (`cb_recruiter` publishes open req to all 4 channels → `/sim/boards` shows 4 live ads; logged-out `/careers/carbon_bank` shows live role with 0 PII / 0 pod names):
  Result: PASS, Dec 11, 2026 (Hoang, browser)
- **H-13-005-2** Close requisition & automatic takedown (`cb_recruiter` clicks Close requisition → status `Closed`, `/sim/boards` marks all 4 `removed`, role disappears from `/careers/carbon_bank`):
  Result: PASS, Dec 11, 2026 (Hoang, browser)
- **H-13-005-3** Source tag attribution on import (download sample export from `/sim/boards` or select `source_tag` on `/imports`, upload → candidate Sources tab shows `data-source-tag`):
  Result: PASS, Dec 11, 2026 (Hoang, browser)

## Known limits
- **B-57 (Silico ERP seat close):** Closing a Silico seat in the ATS removes its LinkedIn/Careers ads but leaves the seat open in Bench ERP until Bench ERP emits a signed `seat.closed` event ([B-57.md](../backlog/B-57.md)). Button copy in `tenants.py` makes this explicit.
- **KL-13-01 (Lock held during board HTTP call):** `postings.run_publish` and `postings.run_remove` hold the outbox row (3) and `job_postings` row (4) locks during the HTTP call to `sims` (up to the 3 s timeout), matching `KL-03-01`.
