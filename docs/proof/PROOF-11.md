# PROOF-11: Interview scheduling + structured feedback

**Status:** Done (automated checks complete Dec 11; browser checks `H-11-005-1..3` PASS, Hoang, Dec 12)
**Branch:** `feat/11-interviews` (off `docs/readme-refresh`)
**Spec:** [SPEC-11](../spec/SPEC-11.md) · **Plan:** [PLAN-11](../plan/PLAN-11.md)

## Automated test suite
- Command: `docker compose -p ats-fullapp exec -T app pytest -q`
- Result: **1951 passed, 12 skipped, 0 failed** (duration: 6m41s; the 12 skipped are deferred Row 14b dashboard tests).
- Row 11 suites included: `tests/test_panelist_role.py`, `tests/test_interviews_core.py`, `tests/test_interviews_web.py`, plus updated guard suites (`test_tenant_guard.py`, `test_pod_guard.py`, `test_guest_role.py`, `test_approver_role.py`, `test_eraser_role.py`, `test_lock_order.py`, `test_cv_text_paths.py`, `test_delivery_lead.py`, `test_no_core_branching.py`, `test_foundation_core.py`, `test_foundation_web.py`, `test_pages_at_each_migration.py`, `test_zz_no_pii_in_events.py`).

## Live proof scripts (all 14 scripts, 0 FAIL)
| Script | Result |
| --- | --- |
| `scripts/proof_01.sh` | 61 PASS / 0 FAIL |
| `scripts/proof_02.sh` | 63 PASS / 0 FAIL |
| `scripts/proof_03.sh` | 129 PASS / 0 FAIL (includes `02`) |
| `scripts/proof_05.sh` | 27 PASS / 0 FAIL |
| `scripts/proof_06.sh` | 37 PASS / 0 FAIL |
| `scripts/proof_07.sh` | 78 PASS / 0 FAIL |
| `scripts/proof_08.sh` | 78 PASS / 0 FAIL |
| `scripts/proof_09.sh` | 144 PASS / 0 FAIL |
| `scripts/proof_10.sh` | 113 PASS / 0 FAIL |
| `scripts/proof_11.sh` | **47 PASS / 0 FAIL** |
| `scripts/proof_14.sh` | 62 PASS / 0 FAIL |
| `scripts/proof_15.sh` | 90 PASS / 0 FAIL |
| `scripts/proof_16.sh` | 63 PASS / 0 FAIL |
| `scripts/proof_deploy.sh` | 40 PASS / 0 FAIL |

## Logs & PII scan
- `docker compose -p ats-fullapp logs --no-color app sims worker | docker compose -p ats-fullapp exec -T app python tests/scan_logs.py`:
  `scan_logs: 435 log lines, 620 personal values checked, 0 found, 0 API key prefixes ('sk-or-') found`
- HTTP 500 count in `app` logs: `0`

## Acceptance check evidence
| AC | Status | Evidence |
| --- | --- | --- |
| AC-11-01 | PASS (automated) | `test_interviews_core.py`, `test_interviews_web.py`, `proof_11.sh` §1: offer-and-pick leaves 0 active `panelist_bookings` until confirmed. |
| AC-11-02 | PASS (automated; human checked `H-11-005-2` PASS, Dec 12) | `test_interviews_core.py` (sequential + 2-thread race), `proof_11.sh` §1 (sequential `409` + 2-way concurrent curl race `303 409` + `interview_slot_conflict` event). |
| AC-11-03 | PASS (automated; human checked `H-11-005-2` PASS, Dec 12) | `test_interviews_core.py`, `proof_11.sh` §2: reschedule frees window for re-booking, `no_show` keeps all 3 slot rows, DB trigger refuses terminal status edit. |
| AC-11-04 | PASS (automated; human checked `H-11-005-3` PASS, Dec 12) | `test_interviews_core.py` (winter EST/CET + summer EDT/CEST DST via `zoneinfo`), `proof_11.sh` §4 (`20:00 ICT` stored as `13:00:00 UTC`, rendered as `08:00 EST` and `14:00 CET`). |
| AC-11-05 | PASS (automated) | `test_panelist_role.py` (59 tests): exact catalog grants, 0 `RAW_NAME` columns, tenant-bound via `current_user`, `interview_%` events only, `403` on non-`/interviews*` routes; `proof_11.sh` §3–4. |
| AC-11-06 | PASS (automated; human checked `H-11-005-1` PASS, Dec 12) | `test_panelist_role.py::test_db_refuses_peer_scorecard_until_own_submitted`, `test_interviews_web.py`, `proof_11.sh` §3: 0 rows in SQL & hidden in HTTP pre-submit, 2 rows post-submit, duplicate `409`, recruiter `403`. |
| AC-11-07 | PASS (automated; human checked `H-11-005-3` PASS, Dec 12) | `test_guest_role.py`, `test_cv_text_paths.py`, `test_interviews_web.py`, `proof_09.sh` (144/0), `proof_11.sh` §4: guest picks slot, requests reschedule, submits feedback, never reads `comment` back. |
| AC-11-08 | PASS (automated; human checked `H-11-005-3` PASS, Dec 12) | `test_pod_guard.py`, `test_delivery_lead.py`, `test_interviews_web.py`, `proof_11.sh` §4: Pod A reads comment, Pod B gets `404`, Delivery lead gets `403`, Approver gets `403`. |
| AC-11-09 | PASS (automated) | `test_interviews_core.py::test_erasure_removes_interviews_scorecards_and_client_feedback`, `test_eraser_role.py`, `test_zz_no_pii_in_events.py`, `proof_11.sh` §5: erasure clears all 6 interview tables, 0 PII left anywhere, audit events preserved. |
| AC-11-10 | PASS (automated) | `proof_11.sh` 47/0, all 14 live proofs 0 FAIL, `HOW-TO.md` §3.19 updated, `CLAUDE.md` and `ROADMAP-03.md` updated. |

## Human checks (browser)
- **H-11-005-1** Blind scorecards (`cb_panelist_2` submits → `cb_panelist_1` sees blind placeholder → `cb_panelist_1` submits → both appear). ACs: AC-11-06.
  Result: PASS (Hoang, Dec 12, on `full-app`).
- **H-11-005-2** Double-booking `409` & reschedule/no-show history (`cb_recruiter`). ACs: AC-11-02, AC-11-03.
  Result: PASS (Hoang, Dec 12, on `full-app`).
- **H-11-005-3** Silico guest timezone (`America/New_York`) slot pick + pod-private client feedback (Pod A sees comment, Pod B gets 404). ACs: AC-11-04, AC-11-07, AC-11-08.
  Result: PASS (Hoang, Dec 12, on `full-app`).
