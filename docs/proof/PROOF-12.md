# PROOF-12: Offers + counter-offers

**Date:** Dec 11, 2026 · **Branch:** `feat/12-offers` (off `docs/readme-refresh`) · **Plan:** [PLAN-12](../plan/PLAN-12.md) · **Spec:** [SPEC-12](../spec/SPEC-12.md)
**Stack:** `ats-fullapp` (`docker-compose.yml` with `MIGRATIONS_MAX` removed; migration `024_offers.sql` applied on demo and test DBs).

## Automated test suite
- Full suite (`docker compose -p ats-fullapp exec -T app pytest -q`): **1864 passed, 12 skipped, 0 failed** (`exit 0`, 6m03s).
- Zero tenant/client names in `app/core/` (`tests/test_no_core_branching.py` passes).
- `pragmati_approver` catalog grants remain strictly allowlisted with zero `RAW_NAME` columns and tenant-bound on `current_user` (`tests/test_approver_role.py` passes).
- Lock order (`"offer": 1` before `"candidate": 6`) passes static and runtime guards (`tests/test_lock_order.py`).
- PII/event allowlist, CV path safety, tenant RLS, pod RLS, delivery lead, eraser role, and foundation web checksum guards all pass.

## Live proof scripts (all 14 — 0 FAIL)
| Script | Result | Notes |
| --- | --- | --- |
| `scripts/proof_01.sh` | **61 PASS / 0 FAIL** | Pool, pod isolation, merge, submittals |
| `scripts/proof_02.sh` | **63 PASS / 0 FAIL** | Direct hire & PeopleCore hand-off untouched (ROADMAP-03 Done-when) |
| `scripts/proof_03.sh` | **129 PASS / 0 FAIL** | Bench ERP + Payroll hand-off |
| `scripts/proof_05.sh` | **27 PASS / 0 FAIL** | Job-board imports |
| `scripts/proof_06.sh` | **37 PASS / 0 FAIL** | Retention & erasure |
| `scripts/proof_07.sh` | **78 PASS / 0 FAIL** | Guest links |
| `scripts/proof_08.sh` | **78 PASS / 0 FAIL** | Blind CV masking (fixture p95 4.84 ms, 28k long CV p95 49.1 ms) |
| `scripts/proof_09.sh` | **141 PASS / 0 FAIL** | AI screening |
| `scripts/proof_10.sh` | **113 PASS / 0 FAIL** | Requisitions & approver role (updated for Row 12 offer grants & nav) |
| `scripts/proof_12.sh` | **41 PASS / 0 FAIL** | Offers + counter-offers, immutability, approvals, accept → PeopleCore, erasure |
| `scripts/proof_14.sh` | **62 PASS / 0 FAIL** | Stand-in & live safety |
| `scripts/proof_15.sh` | **90 PASS / 0 FAIL** | Hardening & security |
| `scripts/proof_16.sh` | **63 PASS / 0 FAIL** | Demo controls, AI pause, Inspector, tricky CVs |
| `scripts/proof_deploy.sh` | **40 PASS / 0 FAIL** | Deploy smoke checks |

## Log & PII scan
- `docker compose -p ats-fullapp logs --no-color app sims worker | docker compose -p ats-fullapp exec -T app python tests/scan_logs.py`:
  `scan_logs: 181 log lines, 620 personal values checked, 0 found, 0 API key prefixes ('sk-or-') found`
- `docker compose -p ats-fullapp logs --no-color app | grep -c "status=500"`: **`0`**

## Acceptance check evidence
| AC | Status | Evidence |
| --- | --- | --- |
| AC-12-01 | pass | `test_offers_core.py`, `test_offers_web.py`; `proof_12.sh` §1: `cb_recruiter` creates in-band `cb_g6_engineer` offer (45M VND, `CB-HN-01`) → `pending_approval` + `v1`; bad branch `CB-NOPE-99` → `422`. |
| AC-12-02 | pass | `test_offers_core.py`, `test_offers_web.py`, `test_offer_audit.py`; `proof_12.sh` §2: counter-offer `v2` (62M VND, out-of-band) resets status to `pending_approval`, side-by-side compare renders `v1` vs `v2` diffs; direct SQL `UPDATE` and `DELETE` on `offer_versions` refused by `offer_versions_immutable`. |
| AC-12-03 | pass | `test_offers_core.py`, `test_approval_port.py`, `test_offer_audit.py`; `proof_12.sh` §1–§2: in-band `v1` sends (`303`) with Branch approval alone (`CL-3`); out-of-band `v2` refused (`409`) with 0 approvals and with Branch-only approval, direct SQL `UPDATE offers SET status = 'sent'` refused by `offers_check_send_approval`, then sends after both Branch and HQ/Risk approve (both orders tested in `test_offers_core.py`). |
| AC-12-04 | pass | `test_offers_core.py`, `test_offers_web.py`, `test_offer_audit.py`; `proof_12.sh` §4: reject without reason → `422`; reject with fixed reason sets `offers.status = 'rejected'`; direct SQL `UPDATE`/`DELETE` on `offer_decisions` refused by `offer_decisions_append_only`. |
| AC-12-05 | pass | `test_offers_core.py`, `test_offers_web.py`; `proof_12.sh` §3: accepting `sent` `v2` calls `hires.record_offer()` in the same transaction, links `offers.hire_id`, refuses repeat accept (`409`, 2-thread concurrent accept tested in `test_offers_core.py`), holds while PeopleCore payroll lock is on and sends once unlocked; `proof_02.sh` (`63 PASS / 0 FAIL`) and `proof_03.sh` (`129 PASS / 0 FAIL`) pass untouched. |
| AC-12-06 | pass | `test_offers_core.py`, `test_offers_web.py`; `proof_12.sh` §4: declining/withdrawing closes with 0 hires; Silico offer (`ClientErpApproval`) opens `approved` immediately (0 steps) and sends directly. |
| AC-12-07 | pass | `test_approver_role.py`, `test_delivery_lead.py`; `proof_12.sh` §1–§2, §4 & `proof_10.sh` (`113 PASS / 0 FAIL`): `pragmati_approver` grants match exact allowlist with 0 `RAW_NAME` columns, stays tenant-bound under `app.tenant_id = 'silico'`, sees `requisition_%` + `offer_%` events only, gets `403` on non-`/requisitions*`/non-`/offers*` routes and offer write actions, zero candidate PII on `/offers/{id}`; Delivery lead gets `403` on all offer POSTs. |
| AC-12-08 | pass | `test_erasure.py`, `test_eraser_role.py`, `test_zz_no_pii_in_events.py`, `test_lock_order.py`, `test_no_core_branching.py`, `test_cv_text_paths.py`, `test_tenant_guard.py`, `test_pod_guard.py`, `test_foundation_web.py`; `proof_12.sh` §4–§5: erasing unhired Silico candidate with withdrawn offer scrubs `offer_versions` (`base_salary=0, allowance=0, clauses='', erased_at` set) while preserving append-only `offer_decisions`; 0 PII in events and logs. |
| AC-12-09 | pass | `proof_12.sh` (`41 PASS / 0 FAIL`), all 14 proofs `0 FAIL` (including `proof_02.sh`), full pytest `1864 passed, 12 skipped, 0 failed`, `docs/guide/HOW-TO.md` updated with §3.19; H-12-005-1..3 PASS (Dec 11, Hoang). |

## Human browser checks (Hoang, Dec 11, 2026)
- **H-12-005-1** In-band fast path & out-of-band counter-offer (`cb_recruiter` → `v1` 45M VND Branch-only send; `v2` 62M VND side-by-side compare + dual sign-off):
  Result: PASS, Dec 11, 2026 (Hoang, browser)
- **H-12-005-2** Approver PII-free view (`cb_branch_manager` & `cb_risk_approver` on `/offers/{id}`: zero candidate name/contacts/CV, approve/reject works):
  Result: PASS, Dec 11, 2026 (Hoang, browser)
- **H-12-005-3** Accepted offer → PeopleCore hand-off (`cb_recruiter` accepts sent offer with 12-digit national ID → 1 hire on `/hires`, holds while locked, sends when unlocked):
  Result: PASS, Dec 11, 2026 (Hoang, browser)
