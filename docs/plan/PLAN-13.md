# PLAN-13: Job posting to boards

**Status:** Done (Dec 11, Hoang approved PROOF-13)  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-13](../spec/SPEC-13.md) (approved Dec 11) · **Branch:** `feat/13-job-posting` (off `docs/readme-refresh`) · **Mode:** full workflow (Opus for DB/RLS/triggers/sims/ports/outbox/locks/core; Sonnet for web templates/proofs/docs)
**Migration:** `db/migrations/024_job_postings.sql`. `docker-compose.yml` sets `MIGRATIONS_MAX: "023"` during build (C-13-002..C-13-006) and drops it at C-13-007 (PROOF-13).

## Files that change
- `README.md`: restore 1-line htmx-4.0.2 SHA-256 checksum for `test_foundation_web.py`.
- `db/migrations/024_job_postings.sql` (new): `'closed'` on `requisitions.status` + `requisitions_check_transition` trigger + `pragmati_app` `update (status, closed_at)`; `job_postings` (`FORCE RLS`, `unique (requisition_id, channel)`, `job_postings_require_open_requisition` trigger, grants); nullable `source_tag`/`posting_id` on `import_jobs`/`candidate_sources`; `sim_board_postings` & `sim_board_faults` (`sim_role`).
- `docker-compose.yml`: temporary `MIGRATIONS_MAX: "023"` during build, removed at C-13-007.
- `app/seed.py`: reset `sim_board_postings` and `sim_board_faults` in `--reset`.
- `app/sims/boards.py` (new), `app/sims/main.py`: job board simulators (`itviec`, `topdev`, `linkedin`, `careers`), HTML inspector (`/sim/boards`), fault controls, sample tagged applicant export, link on `sims /`.
- `app/ports/hiring_events.py`, `app/ports/job_boards.py` (new), `app/ports/__init__.py`: optional `external_id` on `Delivery`; `JobBoardPort` protocol.
- `app/adapters/job_boards/__init__.py` (new), `app/adapters/job_boards/sim_boards.py` (new), `app/config/tenants.py`: HTTP `SimJobBoards` adapter (no DB), `posting_channels` per tenant.
- `app/core/locks.py`, `app/core/events.py`, `app/core/postings.py` (new, client-neutral), `app/worker.py`: lock rank `"job posting": 4`, 7 allowlisted events, publish/close/retry/worker handlers.
- `app/adapters/inbound/boards.py`, `app/adapters/inbound/rest_api.py`, `app/adapters/inbound/unified_import.py`, `app/core/imports.py`, `app/core/pool.py`: optional `source_tag` attribution flowing into `candidate_sources`.
- `app/web/requisitions.py`, `app/web/careers.py` (new), `app/web/imports.py`, `app/main.py`, templates (`requisition.html`, `careers.html`, `_import_panel.html`, `candidate.html`).
- Tests (new): `test_postings_core.py`, `test_postings_web.py`, `test_postings_sim.py`, `test_postings_import.py`. Updated: `test_tenant_guard.py`, `test_pod_guard.py`, `test_approver_role.py`, `test_lock_order.py`, `test_cv_text_paths.py`, `test_delivery_lead.py`.
- `scripts/proof_13.sh` (new), `scripts/run_proofs.sh`, `docs/guide/HOW-TO.md`, `CLAUDE.md`, `docs/roadmap/ROADMAP-03.md`, `docs/proof/PROOF-13.md` (new).

## Order and risks
1. **C-13-001 tests fail first + README checksum (Opus)** — pin all ACs red before implementation; verify `test_foundation_web.py` passes.
2. **C-13-002 migration 024 + triggers + RLS + guard tests (Opus)** — risk: `pragmati_app` gaining `UPDATE (status, closed_at)` on `requisitions` must NOT weaken Row 10's approval gate (`requisitions_check_transition` allows only `open → closed`); `job_postings_require_open_requisition` must block non-`open` postings in SQL.
3. **C-13-003 board simulators + JobBoardPort + SimJobBoards (Opus)** — risk: outbound adapter must never touch DB (`test_adapters_no_db.py`) and must set `Delivery.retryable` on every return; `sims /` must keep existing `/sim/peoplecore` & `/sim/bench-erp` links and zero fault link (`test_sims_landing.py`).
4. **C-13-004 core postings + locks + events + worker + import source_tag (Opus)** — risk: lock order `requisition (0) → outbox (3) → job posting (4)` must be monotonic; zero client/board names in `app/core/`; existing fixture import counts (`42 / 21 / 2`) must remain identical.
5. **C-13-005 web routes + careers page + templates + route classification (Sonnet)** — risk: `GET /careers/{tenant_id}` must work unauthenticated with zero PII, zero pod names, zero DB access; keep every existing `data-*` hook intact.
6. **C-13-006 `proof_13.sh` & docs (Sonnet)** — risk: prove all ACs live against `ats-fullapp` and leave demo DB cleanly reset.
7. **C-13-007 full suite, all 14 proofs & `PROOF-13.md` (Opus)** — drop `MIGRATIONS_MAX`, reset & rebuild `ats-fullapp`, full pytest (`0 failed`), all 14 live proofs (`0 FAIL`), log/PII scan (`0` found, `0` 500s), draft `PROOF-13.md` leaving browser checks blank for Hoang.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-13-001 | Failing acceptance tests + README htmx checksum | AC-13-01..08 | new tests fail for right reasons; `test_foundation_web.py` passes | done | opus |
| C-13-002 | Migration 024, triggers, RLS, `seed.py` reset, guard tests | AC-13-01, 07, 08 | `test_tenant_guard`, `test_pod_guard`, `test_approver_role`, `test_eraser_role`, `test_migration_checksums`, `test_migration_ceiling` pass | done | opus |
| C-13-003 | `app/sims/boards.py`, `JobBoardPort`, `SimJobBoards`, `tenants.py` | AC-13-02..05, 08 | `test_postings_sim`, `test_adapters_no_db`, `test_sims_landing` pass | done | opus |
| C-13-004 | `locks.py`, `events.py`, `app/core/postings.py`, `worker.py`, import `source_tag` | AC-13-01..06, 08 | `test_postings_core`, `test_postings_import`, `test_lock_order`, `test_no_core_branching`, `test_zz_no_pii_in_events` pass | done | opus |
| C-13-005 | Web routes (`requisitions`, `careers`, `imports`, `rest_api`), templates, route classification | AC-13-01..08 | `test_postings_web`, `test_cv_text_paths`, `test_delivery_lead`, `test_async_routes`, `test_pages_at_each_migration` pass | done | sonnet |
| C-13-006 | `proof_13.sh`, `run_proofs.sh`, `HOW-TO.md`, `CLAUDE.md`, `ROADMAP-03.md` | AC-13-09 | `bash -n` clean; docs match implementation | done | sonnet |
| C-13-007 | Drop `MIGRATIONS_MAX`, reset stack, full pytest, all 14 live proofs, `PROOF-13.md` | AC-13-09 | pytest 0 failed, all 14 proofs 0 FAIL, logs clean, `PROOF-13.md` drafted | done | opus |

## Trace check
- [x] Every AC has at least one card.
- [x] Every card names its ACs.
- [x] C-13-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md.
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py` passes).

## Human checks
### C-13-005 Job posting & careers UI (steps: `docs/plan/cards/C-13-005.md`, "Human checks")
- **H-13-005-1** Publish to boards & careers page: as `cb_recruiter`, open an approved (`open`) requisition and publish to all 4 channels (`itviec`, `topdev`, `linkedin`, `careers`); verify `/sim/boards` shows 4 live ads and logged-out `GET /careers/carbon_bank` shows the live role with zero PII or pod names. ACs: AC-13-02, AC-13-07.
  Result: PASS, Dec 11, 2026 (Hoang, browser)
- **H-13-005-2** Close requisition & automatic takedown: as `cb_recruiter`, click **Close requisition** on `/requisitions/{id}`; verify status becomes `Closed`, `/sim/boards` marks all 4 ads `removed`, and the role disappears from `GET /careers/carbon_bank`. ACs: AC-13-04.
  Result: PASS, Dec 11, 2026 (Hoang, browser)
- **H-13-005-3** Source tag attribution on import: download the sample tagged export from `/sim/boards` (or select a posting's `source_tag` on `/imports`), upload it, and verify the imported candidate's Sources tab shows the `source_tag` badge (`data-source-tag`). ACs: AC-13-06.
  Result: PASS, Dec 11, 2026 (Hoang, browser)

## PROOF log
Dec 11, on `feat/13-job-posting` (off `docs/readme-refresh`), `ats-fullapp` with migration `024_job_postings.sql` applied (no `MIGRATIONS_MAX`). Full suite: **1855 passed, 12 skipped, 0 failed**. All 14 live proofs **0 FAIL** (`proof_01` 61, `proof_02` 63, `proof_03` 129, `proof_05` 27, `proof_06` 37, `proof_07` 78, `proof_08` 78, `proof_09` 141, `proof_10` 113, `proof_13` 39, `proof_14` 62, `proof_15` 90, `proof_16` 63, `proof_deploy` 40). Logs: `scan_logs.py` 0 found / 0 API key prefixes; `status=500` count `0`. Detailed report: [PROOF-13.md](../proof/PROOF-13.md).
| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-13-01 | pass | `test_postings_core.py`, `test_postings_web.py`; `proof_13.sh` §1 (pending → `409`, DB triggers refuse non-open insert & `pragmati_app` approval bypass). |
| AC-13-02 | pass | `test_postings_core.py`, `test_postings_sim.py`, `test_postings_web.py`; `proof_13.sh` §2 (4 channels live, repeat publish & worker reruns keep 4 ads). |
| AC-13-03 | pass | `test_postings_web.py`, `test_no_core_branching.py`, `test_adapters_no_db.py`; `proof_13.sh` §3 (Silico `linkedin`/`careers` live, `itviec` `422`). |
| AC-13-04 | pass | `test_postings_core.py`, `test_postings_web.py`; `proof_13.sh` §6 (close → all 4 ads removed on `/sim/boards` & gone from `/careers/carbon_bank`). |
| AC-13-05 | pass | `test_postings_core.py`, `test_postings_sim.py`; `proof_13.sh` §4 (`503` ×3 → `failed` → manual Retry → `live`, `round=2`; permanent `400` fails after 1 try). |
| AC-13-06 | pass | `test_postings_import.py`, `test_shared_pool_import.py`; `proof_13.sh` §5 (row-level & job-level `source_tag` → `candidate_sources` + `data-source-tag`; fixtures keep `42/21/2`). |
| AC-13-07 | pass | `test_postings_web.py`, `test_approver_role.py`, `test_delivery_lead.py`; `proof_13.sh` §2–§3 (approvers `403`/0 grants, Delivery lead `403`, other pod `404`, public `/careers/carbon_bank` 0 PII/pod IDs). |
| AC-13-08 | pass | All 11 guard test files pass in full suite; `proof_13.sh` §7 `pii_scan` = `0`. |
| AC-13-09 | pass | `proof_13.sh` (39/0), all 14 live proofs 0 FAIL, pytest 1855/12/0, `HOW-TO.md` §3.19 updated; human browser checks H-13-005-1..3 PASS (Dec 11, Hoang). |

## Done check
- [x] PROOF approved by the human (Dec 11, Hoang).
- [x] `docs/guide/HOW-TO.md` updated for this row: section added or edited, new steps walked over HTTP, steps not walked marked UNVERIFIED.
