# PLAN-12: Offers + counter-offers

**Status:** Done (Dec 11, Hoang approved PROOF-12)  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-12](../spec/SPEC-12.md) (approved Dec 11) · **Branch:** `feat/12-offers` (off `docs/readme-refresh`) · **Mode:** full workflow (Opus for DB/RLS/immutability/ApprovalPort/hires integration/erasure; Sonnet for templates/proofs/docs)
**Migration:** `db/migrations/024_offers.sql`. `docker-compose.yml` sets `MIGRATIONS_MAX: "023"` during build (C-12-002..C-12-006) and drops it at C-12-007 (PROOF-12).

## Files that change
- `README.md`: restore 1-line htmx-4.0.2 SHA-256 checksum for `test_foundation_web.py`.
- `db/migrations/024_offers.sql` (new): `offer_templates` (reference table, seeded), `offers`, immutable `offer_versions` (`offer_versions_immutable`), append-only `offer_decisions` (`offer_decisions_check_actor`, `offer_decisions_append_only`), `offers_check_send_approval` trigger, `FORCE RLS`, `pragmati_approver` grants + `approver_decision_events_only` + tenant-bound policies, `pragmati_eraser` grants & policies.
- `app/ports/approval.py`, `app/adapters/carbon_bank/approval.py`, `app/adapters/silico/approval.py`: add `offer_steps(in_band: bool) -> tuple[str, ...]`.
- `app/core/locks.py`: add `"offer": 1` to `RANKS` and `offer_id` to `lock_for_update`.
- `app/core/events.py`: allowlist all 9 `offer_%` events + fixed code sets + update `ERASED_TABLES`.
- `app/config/tenants.py`: add `offer_ui` per tenant.
- `app/core/offers.py` (new, client-neutral): template reads, create offer, counter-offer version, version diff helper, approver decide, send, accept → `hires.record_offer()`, close (`declined`/`withdrawn`).
- `app/core/erasure.py`: lock `offers` (rank 1) and scrub unhired `offer_versions` (`base_salary=0, allowance=0, clauses='', erased_at=now()`).
- `app/web/offers.py` (new), `app/web/routes.py`, `app/main.py`: 8 internal routes, widen `current_persona` approver gate to `(/requisitions*, /offers*)`, mount router.
- Templates: `offers.html` (new), `offer.html` (new, side-by-side compare + letter preview + approver PII-free view), `base.html`, `candidate.html`.
- Tests (new): `test_offers_core.py`, `test_offers_web.py`, `test_offer_audit.py`. Updated: `test_tenant_guard.py`, `test_pod_guard.py`, `test_approver_role.py`, `test_eraser_role.py`, `test_delivery_lead.py`, `test_lock_order.py`, `test_cv_text_paths.py`, `test_approval_port.py`.
- `scripts/proof_12.sh` (new), `scripts/run_proofs.sh`, `docs/guide/HOW-TO.md`, `CLAUDE.md`, `docs/roadmap/ROADMAP-03.md`, `docs/proof/PROOF-12.md` (new).

## Order and risks
1. **C-12-001 tests fail first + README checksum (Opus)** — pin all ACs red before implementation; verify `test_foundation_web.py` goes green.
2. **C-12-002 migration 024 + RLS + guard tests (Opus)** — risk: `pragmati_approver` must gain zero `RAW_NAME` columns and stay tenant-bound on `current_user`; `offer_versions_immutable` must block even owner/superuser while allowing `pragmati_eraser` scrub; `offers_check_send_approval` must refuse out-of-band sends even in direct SQL.
3. **C-12-003 core + ApprovalPort + locks + events + erasure (Opus)** — risk: `"offer": 1` must precede `"candidate": 6` so `offers.accept → hires.record_offer()` and `erasure.erase` are strictly monotonic; `hires.record_offer()` rejection must leave offer `sent` without creating duplicates; zero tenant/system names in `app/core/`.
4. **C-12-004 web routes + approver gate + route classification (Opus)** — risk: approvers must never see candidate names/contacts on `/offers*` or `/events/recent`; `test_async_routes.py` requires plain `def` routes for DB transactions.
5. **C-12-005 templates & links (Sonnet)** — risk: preserve every existing `data-*` hook and keep existing pages safe under `MIGRATIONS_MAX=023`.
6. **C-12-006 `proof_12.sh` & docs (Sonnet)** — risk: `proof_12.sh` must prove full PeopleCore hand-off from an accepted offer (lock → hold → unlock → sent) while leaving demo DB clean.
7. **C-12-007 full suite, all proofs & `PROOF-12.md` (Opus)** — drop `MIGRATIONS_MAX`, reset & rebuild `ats-fullapp`, full pytest (`0 failed`), all 14 live proofs (`0 FAIL`, explicitly checking `proof_02.sh`), log/PII scan, write `PROOF-12.md` leaving browser checks blank for Hoang.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-12-001 | Acceptance tests (fail first) + README htmx checksum | AC-12-01..08 | new tests fail for right reasons; `test_foundation_web.py` passes | done | opus |
| C-12-002 | Migration 024, immutability & send-approval triggers, RLS, guard tests | AC-12-02..04, 07, 08 | `test_offer_audit`, `test_approver_role`, `test_tenant_guard`, `test_pod_guard`, `test_eraser_role` pass | done | opus |
| C-12-003 | `ApprovalPort.offer_steps`, `app/core/offers.py`, locks, events, erasure | AC-12-01..08 | `test_offers_core`, `test_approval_port`, `test_lock_order`, `test_no_core_branching`, `test_erasure` pass | done | opus |
| C-12-004 | `app/web/offers.py`, approver gate widening, route classification | AC-12-01..08 | `test_approver_role`, `test_delivery_lead`, `test_async_routes`, `test_cv_text_paths` pass | done | opus |
| C-12-005 | Offer templates (side-by-side compare, letter preview, PII-free approver), nav & candidate link | AC-12-01..07 | `test_offers_web`, `test_cv_text_paths`, `test_pages_at_each_migration` pass | done | sonnet |
| C-12-006 | `proof_12.sh`, `run_proofs.sh`, `HOW-TO.md`, `CLAUDE.md`, `ROADMAP-03.md` | AC-12-09 | `bash -n` clean; docs match implementation | done | sonnet |
| C-12-007 | Drop `MIGRATIONS_MAX`, reset stack, full pytest, all proofs, `PROOF-12.md` | AC-12-09 | pytest 0 failed, all proofs 0 FAIL (incl. `proof_02.sh`), logs clean, `PROOF-12.md` drafted | done | opus |

## Trace check
- [x] Every AC has at least one card.
- [x] Every card names its ACs.
- [x] C-12-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md.
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py` passes).

## Human checks
### C-12-005 Offer templates and compare UI (steps: `docs/plan/cards/C-12-005.md`, "Human checks")
- **H-12-005-1** In-band fast path & out-of-band counter-offer: as `cb_recruiter`, create an in-band offer (`v1`, 45M VND) and verify Branch manager approval alone lets it be sent (`CL-3`); create an out-of-band counter-offer (`v2`, 62M VND), inspect side-by-side diff (`v1` vs `v2`), confirm Send is blocked until both Branch and HQ/Risk approve. ACs: AC-12-01, AC-12-02, AC-12-03.
  Result: PASS, Dec 11, 2026 (Hoang, browser)
- **H-12-005-2** Approver PII-free view: sign in as `cb_branch_manager` and `cb_risk_approver`, open `/offers/{id}` and confirm comp/band/clauses display with zero candidate name, email, phone, national ID or CV, and approve/reject works cleanly. ACs: AC-12-04, AC-12-07.
  Result: PASS, Dec 11, 2026 (Hoang, browser)
- **H-12-005-3** Accepted offer → PeopleCore hand-off: as `cb_recruiter`, accept a sent approved offer with a valid 12-digit national ID and confirm 1 hire appears on `/hires` and completes PeopleCore hand-off (holding while locked, sending once unlocked). ACs: AC-12-05.
  Result: PASS, Dec 11, 2026 (Hoang, browser)

## PROOF log
Dec 11, on `feat/12-offers` (off `docs/readme-refresh`), `ats-fullapp` with migration `024_offers.sql` applied (no `MIGRATIONS_MAX`). Full suite: **1864 passed, 12 skipped, 0 failed**. All 14 live proofs **0 FAIL** (`proof_01` 61, `proof_02` 63, `proof_03` 129, `proof_05` 27, `proof_06` 37, `proof_07` 78, `proof_08` 78, `proof_09` 141, `proof_10` 113, `proof_12` 41, `proof_14` 62, `proof_15` 90, `proof_16` 63, `proof_deploy` 40). Logs: `scan_logs.py` 0 found / 0 API key prefixes; `status=500` count `0`. Detailed report: [PROOF-12.md](../proof/PROOF-12.md).
| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-12-01 | pass | `test_offers_core.py`, `test_offers_web.py`; `proof_12.sh` §1 (in-band `v1` 45M VND created, bad branch `422`). |
| AC-12-02 | pass | `test_offers_core.py`, `test_offers_web.py`, `test_offer_audit.py`; `proof_12.sh` §2 (counter-offer `v2` 62M VND, side-by-side compare, DB refuses `UPDATE`/`DELETE` on `offer_versions`). |
| AC-12-03 | pass | `test_offers_core.py`, `test_approval_port.py`, `test_offer_audit.py`; `proof_12.sh` §1–§2 (in-band `CL-3` Branch-only send; out-of-band refused in app & SQL until Branch + HQ/Risk both approve; both orders tested). |
| AC-12-04 | pass | `test_offers_core.py`, `test_offers_web.py`, `test_offer_audit.py`; `proof_12.sh` §4 (reject requires fixed reason `422`, sets `rejected`, DB refuses `UPDATE`/`DELETE` on `offer_decisions`). |
| AC-12-05 | pass | `test_offers_core.py`, `test_offers_web.py`; `proof_12.sh` §3 (accept → `hires.record_offer()` same tx, 1 hire linked, repeat & concurrent `409`, PeopleCore lock→hold→unlock→sent); `proof_02.sh` (63/0) & `proof_03.sh` (129/0) untouched. |
| AC-12-06 | pass | `test_offers_core.py`, `test_offers_web.py`; `proof_12.sh` §4 (decline/withdraw closes with 0 hires; Silico `ClientErpApproval` opens `approved` with 0 steps). |
| AC-12-07 | pass | `test_approver_role.py`, `test_delivery_lead.py`; `proof_12.sh` §1–§2, §4 & `proof_10.sh` (113/0): exact `pragmati_approver` allowlist, 0 `RAW_NAME` columns, tenant-bound, 0 PII on `/offers/{id}`, Delivery lead `403` on offer POSTs. |
| AC-12-08 | pass | `test_erasure.py`, `test_eraser_role.py`, `test_zz_no_pii_in_events.py`, `test_lock_order.py`, `test_no_core_branching.py`, `test_cv_text_paths.py`, `test_tenant_guard.py`, `test_pod_guard.py`, `test_foundation_web.py`; `proof_12.sh` §4–§5 (erasure scrubs unhired `offer_versions`, preserves `offer_decisions`, 0 PII in events/logs). |
| AC-12-09 | pass | `proof_12.sh` (41/0), all 14 live proofs 0 FAIL, pytest 1864/12/0, `HOW-TO.md` §3.19 updated; human browser checks H-12-005-1..3 PASS (Dec 11, Hoang). |

## Done check
- [x] PROOF approved by the human (Dec 11, Hoang).
- [x] `docs/guide/HOW-TO.md` updated for this row: section added or edited, new steps walked over HTTP, steps not walked marked UNVERIFIED.
