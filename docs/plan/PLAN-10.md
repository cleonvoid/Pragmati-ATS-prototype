# PLAN-10: Requisition approval (Carbon Bank matrix) and standalone seat requests (Silico)

**Status:** Building (C-10-006 done, human checks H-10-005-1, H-10-006-1, -2 wait for the migration ceiling to be lifted) — next: C-10-007 proof_10 and reruns, after Hoang's OK  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-10](../spec/SPEC-10.md) (approved Dec 7) · **Branch:** `feat/10-approvals` (off `full-app`) · **Mode:** fast lane, Opus
**Estimate:** about 11 h (C-001 45 m, C-002 90 m, C-003 150 m (+30 m: the approver role), C-004 105 m, C-005 90 m,
C-006 75 m, C-007 + reruns 90 m). Cut: Dec 14 EOD (ICT).
**Migration:** `db/migrations/013_requisitions.sql`. `docker-compose.yml` sets `MIGRATIONS_MAX: "012"` in the shared
environment from C-10-003 until PROOF-10, whose step deletes the line (CLAUDE.md Rules). The test DB always has 013.

## Files that change
- `db/migrations/013_requisitions.sql` (new): `requisitions`, `requisition_decisions` (append-only trigger), `approval_steps`
  (seeded, `db_role`), their policies (tenant + pod; worker `system` excepted on `requisitions`; the step `with check` on
  `current_user`), the actor triggers (`decided_by`, `requested_by` forced; separation of duties), the
  `pragmati_approver` grants and its restrictive `events` policy, the app and worker grants, `integration_rolloffs_only`
  replaced by a policy allowing `availability.released` and `requisition.seat_opened`, `sim_bench_seats` for `sim_role`.
- `app/db/migrate.py`: `ensure_roles` creates the group role `pragmati_approver` (NOLOGIN) and the login roles
  `pragmati_branch_approver`, `pragmati_risk_approver` (members, INHERIT); schema usage for the group.
- `app/settings.py`: `approver_dsn(role)` and one password per login role. `docker-compose.yml` (`BRANCH_APPROVER_DB_PASSWORD`,
  `RISK_APPROVER_DB_PASSWORD`,
  `MIGRATIONS_MAX: "012"`), `.env.example`.
- `app/db/session.py`: `approver_tx(persona)` (connects as that persona's own login role, from a fixed persona → role map;
  tenant, pod, role from the verified persona).
- `app/ports/approval.py`: `steps()`, `step_for(role)`; `is_approved` unchanged. `app/adapters/carbon_bank/`
  `MatrixApproval`, `app/adapters/silico/` `ClientErpApproval`; `app/adapters/auto_approve.py` deleted.
- `app/ports/hcm_directory.py`: `check_branch(branch_code) -> HireCheck`; both directory adapters implement it
  (PeopleCore: the simulator's branch list over HTTP, as `check_hire` does; NoHcm: always ok).
- `app/core/requisitions.py` (new, client-neutral): `create`, `decide`, `open_from_seat`, list and timeline reads.
- `app/core/locks.py`: `lock_for_update(..., requisition_id=None)`, rank 0 (before the shortlist row).
- `app/core/events.py`: the six FR-10-14 events, codes (sources, steps, decisions, reasons, refusal codes) in `ALLOWED`;
  `SEAT_REF_PATTERN` (`ERP-SEAT-\d{4,6}`).
- `app/adapters/inbound/erp_events.py`: `read_event` dispatches on `type`; `seat.opened` → `requisitions.receive_seat`
  (same duplicate / requeued / mismatch rules as `availability.receive`, kind `requisition.seat_opened`).
- `app/worker.py` (or its handler map): `requisition.seat_opened` → `requisitions.open_from_seat` (`outbox_id=`).
- `app/sims/bench_erp.py` + its template: Open seat form, Resend per seat, answer shown.
- `app/config/tenants.py`: adapters `approval`; `requisition_ui` (Carbon Bank: `create_in_app: True`, branch field; Silico:
  `False`); two personas `cb_branch_manager`, `cb_risk_approver`.
- `app/web/requisitions.py` (new): the routes; chooses `approver_tx` for an approver persona, `tenant_tx` otherwise.
  `app/web/routes.py`: the approver route gate (one dependency on every internal router); `/events/recent` runs as the
  approver role for approvers and skips its candidate, hire and import-row lookups when nothing asks for them.
- Templates (new): `requisitions.html`, `requisition.html`. Changed: `base.html` (nav link; approvers see only it).
- `app/seed.py`: two Carbon Bank requisitions (one pending, one with the branch approved), two simulator seats.
- Tests (new): `test_erp_burst.py`, `test_requisitions.py`, `test_requisition_audit.py`, `test_approver_role.py`,
  `test_seat_events.py`, `test_approval_port.py`. Changed: `test_integration_role.py`, `test_tenant_guard.py`,
  `test_pod_guard.py`, `test_lock_order.py`, `test_cv_text_paths.py` (route classes), `test_no_core_branching.py` (if a
  word list grows), `conftest.py` (`approver_dsn`, personas, a seat-event signer).
- `scripts/proof_10.sh` (new); `scripts/run_proofs.sh` gains 10.
- `CLAUDE.md` (SPEC-10 "CLAUDE.md changes on approval"): ports table, Tenancy (`pragmati_approver`), personas, pod-scoped
  tables, lock order, the append-only rule, telemetry.

## Order and risks
1. **C-10-001 burst test (B-02)** — on today's code, roll-offs only. Risks: 50 threads against one TestClient measure the
   app, not the network; PROOF-10 repeats it over real HTTP with curl. A failure is triaged before row 10 goes on.
2. **C-10-002 tests fail first** — risk: the catalog-driven "no other table" test for `pragmati_approver` must first
   assert, as the owner, that rows exist in each table it probes (a permission error must not be an empty table).
3. **C-10-003 migration 013 and the approver roles (Opus)** — risks: a policy `to pragmati_approver` must apply to its
   login members (checked here, by a test as each login role); the actor triggers must override what an insert sends;
   the separation-of-duties test needs a test-only `approval_steps` row so one role can reach both steps; replacing the integration policy (drop + create in
   013, never edit 010); a `for update` on `requisitions` needs an `update` grant (column-level is enough, checked here);
   the trigger must also fire for the owner (it does: triggers aren't skipped for owners; only `disable trigger` or
   `session_replication_role = replica` skip it, and only the owner or a superuser can do either: KL-10-02);
   `test_tenant_guard` / `test_pod_guard` need every new policy in the `nullif(...)` form. The ceiling: with
   `MIGRATIONS_MAX: "012"` the demo DB has no requisition tables, so no page proofs 01–09 open may query them (the nav
   link is static; the seed skips requisitions when the table is missing).
4. **C-10-004 port, adapters, core, personas, gate (Opus)** — risks: the decision race (two approvers at once) must show a
   wait on the requisition row (`pg_blocking_pids`) and end with one `requisition_opened`; the runtime lock-order check
   gets rank 0; `/events/recent` as the approver must not query `candidates` (permission error), so empty lookups are
   skipped; `check_branch` over HTTP is a `DirectoryUnavailable` on failure, as for hires.
5. **C-10-005 seat events (Opus, the 500 ms path)** — risks: the route must still do one short transaction (one insert);
   the seat title is checked for length and control characters before anything is stored; a seat for a pod not in the
   tenant is `422` at the route, so the worker never sees it.
6. **C-10-006 pages (Sonnet)** — risk: template change, so every proof reruns at C-10-007. htmx 4: plain forms and `303`, no
   `hx-*` needed.
7. **C-10-007 `proof_10.sh` and reruns (Opus)** — risks: 50 concurrent curls (`xargs -P 50`) need fresh event ids and
   real signatures from the host (`python -c` in the app container signs them; the secret stays in the container env);
   PROOF deletes the `MIGRATIONS_MAX` line right before the browser checks.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-10-001 | B-02: `test_erp_burst.py`, 50 signed roll-offs at once, p95 printed, each processed once | 01 | Passes on today's code (or the finding is triaged at its STOP); full suite `0 failed` | done (STOP) | opus |
| C-10-002 | Acceptance tests from SPEC-10 (fail first), incl. the approver-role ACs (15–16), the trigger checks (04, 17) and the decision race | all | Tests run and fail for the right reason (missing relation, role, module, route); every existing test passes | done (STOP) | opus |
| C-10-003 | Migration 013 (tables, append-only, actor and separation-of-duties triggers, `approval_steps` on `current_user`, policies, the group role `pragmati_approver`, its two login roles and the grants, integration policy, `sim_bench_seats`), `ensure_roles`, settings, compose, `.env.example`, `approver_tx`, `MIGRATIONS_MAX: "012"` | 04, 05, 13, 15, 16, 17, 18, 19, 20 | `test_requisition_audit.py`, `test_approver_role.py`, `test_integration_role.py`, `test_tenant_guard.py`, `test_pod_guard.py`, `test_migration_*` pass | done (STOP) | opus |
| C-10-004 | `ApprovalPort` + `MatrixApproval` / `ClientErpApproval` (`AutoApprove` deleted), `check_branch`, `app/core/requisitions.py` (`create`, `decide`), lock rank 0, events allowlist, the two personas, the approver route gate, `/events/recent` for approvers (only requisition events; no candidate, hire or import-row lookup) | 02, 03, 05, 08, 11, 12, 21 | Core tests in `test_requisitions.py` pass incl. the race; `test_approval_port.py`, `test_lock_order.py`, `test_no_core_branching.py` pass | done (STOP) | opus |
| C-10-005 | Seat events: `read_event` dispatch, `receive_seat`, worker handler `open_from_seat`, simulator Open seat + Resend, seed seats | 01, 06, 07, 13, 14 | `test_seat_events.py` passes; `test_erp_burst.py` gains a mixed 25 + 25 case and passes | done (STOP) | opus |
| C-10-006 | Pages: `/requisitions`, `/requisitions/{id}` (timeline, Approve / Reject), create form (Carbon Bank), nav; route classes; seed requisitions | 08, 09, 14 | `test_requisitions.py` (web) and `test_cv_text_paths.py` pass; full suite `0 failed` | done (STOP) | sonnet |
| C-10-007 | `proof_10.sh` (three personas over HTTP, both orders, a rejection, every refusal, the seat flow, 25 + 25 concurrent curls with p95, PII and log scans), `run_proofs.sh` gains 10, reruns of proofs 01–09, full suite; at PROOF delete `MIGRATIONS_MAX` | 01, 10 (and every AC live) | `PROOF-10: N PASS / 0 FAIL` (p95 < 500 ms, n = 50); each `PROOF-0N` 0 FAIL; pytest `0 failed, M passed` | todo | opus |

## Trace check
- [x] Every AC has at least one card (AC-10-01…17): 01 (001, 005, 007), 02 (004), 03 (004), 04 (003), 05 (003, 004),
      06 (005), 07 (005), 08 (004, 006), 09 (006), 10 (007), 11 (004), 12 (004), 13 (003, 005), 14 (005, 006),
      15 (003), 16 (003), 17 (003), 18 (003), 19 (003), 20 (003), 21 (004); all in C-10-002.
- [x] Every card names its ACs.
- [x] C-10-002 is the acceptance tests (C-10-001 is the pulled backlog item B-02, a test on today's code, per ROADMAP-03).
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md: no new dependency or service; one new DB role like
      `pragmati_integration` (exact-grants test); migration 013 new, under the ceiling until PROOF; lock order: one new
      rank (requisition row, first), only through `lock_for_update`; the outbox row of a seat is held by the worker, then
      an insert (no existing row locked); events through the allowlist; outbound adapters still get no DB connection
      (`check_branch` goes over HTTP); every compose command names `-p ats-fullapp`; every proof reruns (templates change).
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py` runs in every card's suite).

## Human checks
### C-10-006 Requisition pages (steps: `docs/plan/cards/C-10-006.md`, "Human checks")
- **H-10-006-1** As the Carbon Bank recruiter, create a requisition. As the HQ/Risk approver, approve; as the branch
  manager, approve: it reads Open, the timeline shows both steps with times and no person's name. ACs: AC-10-02, AC-10-14.
  Result:
- **H-10-006-2** As the branch manager: the nav shows only Requisitions; `/pool`, `/hires` and a candidate URL give 403;
  the event console shows only requisition events. Create a second requisition and reject it as the HQ/Risk approver:
  the branch manager's buttons are gone. ACs: AC-10-03, AC-10-08.
  Result:
### C-10-005 Seat events (steps: `docs/plan/cards/C-10-005.md`, "Human checks")
- **H-10-005-1** In the Bench ERP simulator, Open seat for Pod A: the page shows `202 in N ms`; Pod A's `/requisitions`
  lists it as Open within a few seconds; Pod B's doesn't. Resend: still one. ACs: AC-10-06, AC-10-09, AC-10-14.
  Result:

## PROOF log
(Results of the Human checks are copied in here with their dates: evidence "human checked: H-10-00X-N, <date>: <what was seen>".)

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-10-01 | | |
