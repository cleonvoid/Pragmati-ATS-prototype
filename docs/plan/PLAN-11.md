# PLAN-11: Interview scheduling + structured feedback

**Status:** Done (Dec 12: browser checks H-11-005-1..3 PASS, Hoang; merged into `full-app` Dec 11, `95a4c41`)  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-11](../spec/SPEC-11.md) (approved Dec 11) · **Branch:** `feat/11-interviews` (off `docs/readme-refresh`) · **Mode:** full workflow (Opus for DB/RLS/concurrency/guest/erasure; Sonnet for templates/proofs/docs)
**Migration:** `db/migrations/024_interviews.sql`. `docker-compose.yml` sets `MIGRATIONS_MAX: "023"` during build (C-11-002..C-11-006) and drops it at C-11-007 (PROOF-11).

## Files that change
- `README.md`: restore 1-line htmx-4.0.2 SHA-256 checksum for `test_foundation_web.py`.
- `app/db/migrate.py`: `create extension if not exists btree_gist schema public` in `prepare_schema`; `pragmati_panelist`, `pragmati_panelist_1`, `pragmati_panelist_2` in `ensure_roles`; schema usage for `pragmati_panelist`.
- `app/settings.py`, `.env.example`, `.env.prod.example`, `docker-compose.yml`, `docker-compose.prod.yml`: `PANELIST_1_DB_PASSWORD`, `PANELIST_2_DB_PASSWORD`, `panelist_dsn(login_role)`.
- `db/migrations/024_interviews.sql` (new): `shortlist_items_id_tenant_pod`, `panelists`, `interviews`, `interview_panelists`, `interview_slots` (`interview_slots_protect_history`), `panelist_bookings` (`EXCLUDE USING gist` + `sync_panelist_bookings`), `interview_scorecards` (`panelist_has_submitted` + blind RLS + actor trigger), `interview_client_feedback`, `panelist_assigned_interviews`, all `FORCE RLS` policies and grants for `pragmati_app`, `pragmati_panelist`, `pragmati_guest`, `pragmati_eraser`.
- `app/core/locks.py`: rank 12 `"interview"` and `interview_id` parameter in `lock_for_update`.
- `app/core/events.py`: 8 `interview_%` events + fixed code sets + `ERASED_TABLES` update.
- `app/config/tenants.py`: `cb_panelist_1`, `cb_panelist_2`, `PANELIST_DB_ROLES`, `panelist_db_role()`, `interview_ui`.
- `app/db/session.py`: `panelist_tx(persona)`.
- `app/core/interviews.py` (new, client-neutral): timezone helpers (`zoneinfo`), offer-and-pick scheduling, `ExclusionViolation` → `SlotConflict`, reschedule/no-show/cancel/complete, blind scorecards, guest slot pick/reschedule/feedback, internal views.
- `app/core/erasure.py` + `tests/pii_scan.py`: lock `interviews` (rank 12), delete all 6 interview tables on erasure, scan `interview_scorecards.comment` and `interview_client_feedback.comment`.
- `app/web/interviews.py` (new), `app/web/routes.py`, `app/web/guest.py`, `app/main.py`: 8 internal routes, panelist gate to `/interviews*`, `/events/recent` panelist routing, 3 guest interview POST routes + extended `GET /guest/items/{item_id}`, `POD_FREE_WRITES`.
- Templates: `interviews.html` (new), `interview.html` (new), `base.html`, `guest_item.html`, `candidate.html`, `shortlist.html`.
- Tests (new): `test_panelist_role.py`, `test_interviews_core.py`, `test_interviews_web.py`. Updated: `conftest.py`, `test_tenant_guard.py`, `test_pod_guard.py`, `test_guest_role.py`, `test_eraser_role.py`, `test_delivery_lead.py`, `test_lock_order.py`, `test_cv_text_paths.py`.
- `scripts/proof_11.sh` (new), `scripts/run_proofs.sh`, `docs/guide/HOW-TO.md`, `CLAUDE.md`, `docs/roadmap/ROADMAP-03.md`, `docs/proof/PROOF-11.md` (new).

## Order and risks
1. **C-11-001 tests fail first + README checksum (Opus)** — pin all ACs red before implementation; verify `test_foundation_web.py` goes green.
2. **C-11-002 migration 024 + roles + guards (Opus)** — risk: RLS recursion on `interview_scorecards` / `interview_panelists` (solved by `SECURITY DEFINER` helpers owned by `pragmati_owner`), `btree_gist` needs superuser (`prepare_schema`), `pragmati_guest` must never gain `SELECT` on `comment` (`RAW_NAME` catalog check), `MIGRATIONS_MAX: "023"` keeps existing pages working before C-11-007.
3. **C-11-003 core + locks + events + erasure (Opus)** — risk: `ExclusionViolation` (`23P01`) aborts the current SQL transaction, so `interview_slot_conflict` must be emitted in a fresh/savepoint-recovered transaction; `app/core/` must contain zero tenant/system names.
4. **C-11-004 internal & guest routes + gates (Opus)** — risk: panelist `/events/recent` must not touch `candidates.full_name` or `hires`; guest routes must avoid FastAPI validation echoing input and carry all 5 `GUEST_HEADERS`.
5. **C-11-005 templates & links (Sonnet)** — risk: preserve every existing `data-*` hook and keep existing pages safe under `MIGRATIONS_MAX=023` (`test_pages_at_each_migration.py`).
6. **C-11-006 `proof_11.sh` & docs (Sonnet)** — risk: `proof_11.sh` must run idempotently against the live stack and leave seeded data clean.
7. **C-11-007 full suite, proofs & `PROOF-11.md` (Opus)** — drop `MIGRATIONS_MAX`, reset & rebuild `ats-fullapp`, run full pytest + all proof scripts (`proof_00`..`proof_16` + `proof_11`), log/PII scan, draft `PROOF-11.md` leaving browser checks blank for Hoang.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-11-001 | Acceptance tests (fail first) + README htmx checksum | AC-11-01..09 | new tests fail for right reasons; `test_foundation_web.py` passes | done | opus |
| C-11-002 | Migration 024, `btree_gist`, panelist roles, RLS, guard tests | AC-11-02, 03, 05..08 | `test_panelist_role`, `test_tenant_guard`, `test_pod_guard`, `test_guest_role`, `test_eraser_role` pass | done | opus |
| C-11-003 | Core interviews, locks, events, personas/session, erasure, PII scan | AC-11-01..04, 06, 09 | `test_interviews_core`, `test_lock_order`, `test_no_core_branching`, `test_erasure` pass | done | opus |
| C-11-004 | Internal & guest routes, gates, route classification | AC-11-01..09 | `test_interviews_web`, `test_cv_text_paths`, `test_delivery_lead` pass | done | opus |
| C-11-005 | Templates, nav, guest slot/feedback UI, candidate/shortlist links | AC-11-01..08 | `test_interviews_web`, `test_pages_at_each_migration`, `test_guest_links` pass | done | sonnet |
| C-11-006 | `proof_11.sh`, `run_proofs.sh`, `HOW-TO.md`, `CLAUDE.md`, `ROADMAP-03.md` | AC-11-10 | files clean and `proof_11.sh` syntax-checked (`bash -n`) | done | sonnet |
| C-11-007 | Drop `MIGRATIONS_MAX`, reset stack, full pytest, all proofs, `PROOF-11.md` | AC-11-10 | pytest 0 failed, all proofs 0 FAIL, logs clean, `PROOF-11.md` drafted | done | opus |

## Trace check
- [x] Every AC has at least one card.
- [x] Every card names its ACs.
- [x] C-11-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md.
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py` passes).

## Human checks
### C-11-005 Interview & guest templates (steps: `docs/plan/cards/C-11-005.md`, "Human checks")
- **H-11-005-1** Blind scorecards: sign in as `cb_panelist_2` and submit a scorecard on a Carbon Bank interview; sign in as `cb_panelist_1`, open the interview and confirm peer scorecards are hidden ("Submit your scorecard to view the rest of the panel."); submit `cb_panelist_1`'s scorecard and confirm both scorecards appear immediately. ACs: AC-11-06.
  Result: PASS (Hoang, Dec 12, on `full-app`).
- **H-11-005-2** Double-booking & reschedule history: as `cb_recruiter`, schedule two interviews for `panelist_1` with overlapping times and confirm the second pick shows the plain conflict message; reschedule the first interview with a reason and confirm the prior slot stays in history and the freed time can now be booked. ACs: AC-11-02, AC-11-03.
  Result: PASS (Hoang, Dec 12, on `full-app`).
- **H-11-005-3** Silico guest timezone & pod-private feedback: as `silico_pod_a`, create a shortlist + guest link + interview with ICT slots; open the guest link, switch timezone to `America/New_York`, pick a slot and submit client feedback; confirm `silico_pod_a` sees the feedback comment on `/interviews/{id}` while `silico_pod_b` gets 404. ACs: AC-11-04, AC-11-07, AC-11-08.
  Result: PASS (Hoang, Dec 12, on `full-app`).

## PROOF log
(Full details in [PROOF-11.md](../proof/PROOF-11.md). Browser checks `H-11-005-1..3`: PASS, Hoang, Dec 12.)

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-11-01 | pass (auto) | `test_interviews_core`, `test_interviews_web`, `proof_11.sh` §1 (0 bookings pre-pick) |
| AC-11-02 | pass (auto) | `test_interviews_core` + `proof_11.sh` §1 (sequential `409` + concurrent `303 409`, `interview_slot_conflict`); human checked: `H-11-005-2` PASS (Dec 12) |
| AC-11-03 | pass (auto) | `test_interviews_core` + `proof_11.sh` §2 (reschedule frees window, 3 slot rows kept, trigger blocks edit); human checked: `H-11-005-2` PASS (Dec 12) |
| AC-11-04 | pass (auto) | `test_interviews_core` (EST/CET & EDT/CEST DST) + `proof_11.sh` §4 (`13:00 UTC` → `08:00 EST` / `14:00 CET`); human checked: `H-11-005-3` PASS (Dec 12) |
| AC-11-05 | pass (auto) | `test_panelist_role` (59 tests) + `proof_11.sh` §3–4 |
| AC-11-06 | pass (auto) | `test_panelist_role` + `test_interviews_web` + `proof_11.sh` §3 (0 rows pre-submit in SQL/HTTP, 2 post-submit, dup `409`, recruiter `403`); human checked: `H-11-005-1` PASS (Dec 12) |
| AC-11-07 | pass (auto) | `test_guest_role`, `test_cv_text_paths`, `proof_09.sh` (144/0), `proof_11.sh` §4; human checked: `H-11-005-3` PASS (Dec 12) |
| AC-11-08 | pass (auto) | `test_pod_guard`, `test_delivery_lead`, `proof_11.sh` §4 (Pod A sees comment, Pod B `404`, Delivery lead `403`, Approver `403`); human checked: `H-11-005-3` PASS (Dec 12) |
| AC-11-09 | pass (auto) | `test_interviews_core`, `test_eraser_role`, `test_zz_no_pii_in_events`, `proof_11.sh` §5, `scan_logs.py` (0 PII, 0 500s) |
| AC-11-10 | pass (auto) | pytest 1951 passed / 12 skipped / 0 failed; all 14 live proofs 0 FAIL (`proof_11.sh` 47/0); `HOW-TO.md` §3.19 updated |

## Done check
- [ ] PROOF approved by the human.
- [ ] `docs/guide/HOW-TO.md` updated for this row: section added or edited, new steps walked over HTTP, steps not walked marked UNVERIFIED.
