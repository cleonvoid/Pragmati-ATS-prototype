# SPEC-10: Requisition approval (Carbon Bank matrix) and standalone seat requests (Silico)

**Status:** Approved (Dec 7, Hoang: Q1 A + a dedicated DB role, Q2 A, Q3 A; see "Decided by Hoang")  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** [INTENT-10](../intent/INTENT-10.md) · **Mode:** fast lane, Opus · **Branch:** `feat/10-approvals` off `full-app`
**Migration:** 013 (under the `MIGRATIONS_MAX` ceiling, `"012"`, until PROOF-10)
**Builds on:** SPEC-03 (`POST /v1/erp/events`, signing, `pragmati_integration`, the receive-then-work pattern), SPEC-02
(`HcmDirectoryPort`, branch codes), SPEC-09 (lock helper ranks), ADR-2026-002 (scope). All CLAUDE.md Rules still apply.

## Decided by Hoang (Dec 7, at the SPEC STOP)
- **Q1: A, plus a dedicated DB role.** Two picker personas (Branch manager `branch_manager`, HQ/Risk approver
  `risk_approver`, pod `cb-ta`). Their requests run as a new DB role, **`pragmati_approver`**, with grants only on the
  requisition and approval tables (and the narrow `events` access below): nothing on candidates, CV text, contacts,
  submittals or hires. The old KL-10-01 (web-layer-only) is closed at the database level and deleted. New ACs: AC-10-15,
  AC-10-16.
- **Q2: A.** Hires keep today's behaviour until row 12 (`is_approved` still yes for hires in both adapters); no seed change. *FIX-07 (Dec 12): `is_approved` removed; approval lives at the offer stage (row 12).*
  to hires.
- **Q3: A.** Append-only by grants and a trigger, DB clock. Hash chain → backlog [B-36](../backlog/B-36.md). Known limit
  KL-10-02 below.
- **Models:** Opus for the role, trigger and migration cards (row 10 touches roles and RLS).

## Decided by Hoang (Dec 7, before C-10-001, after a side review)
The step check must not trust `app.role`, which the web code sets: with one shared DB role, a web bug could record both
steps under one persona.
- **Roles:** `pragmati_approver` is a **group role** (NOLOGIN) holding the grants. Two **login roles** inherit it:
  `pragmati_branch_approver` (Branch manager persona) and `pragmati_risk_approver` (HQ/Risk approver persona). Each persona
  connects as its own role. The database step check uses **`current_user`**, never `app.role`.
- **Separation of duties in the database:** each decision's actor is set by the database (`decided_by = current_user`,
  forced by the insert trigger, whatever the insert says); each requisition's requester likewise (`requested_by =
  current_user || ':' || app.role`, forced on insert). A trigger refuses an approval whose actor already approved another
  step of the same requisition, or whose actor is the requester. Tested both ways (refused, and allowed for different actors).
- **New ACs:** AC-10-18 (the branch role can't record the risk step even with `app.role` set to the risk approver's),
  AC-10-19 (the same actor can't approve both steps), AC-10-20 (the requester can't approve), AC-10-21 (the approver's
  event console shows only requisition events and runs no candidate, hire or import-row lookup).
- **Known limit KL-10-03:** without real auth (parked), a persona is the identity: the prototype proves two **DB roles**
  signed off, not two humans. The web layer still picks the connection from the verified persona JWT.
  **AC-10-19 and AC-10-20 hold today because of the role mapping** (Hoang, after C-10-001): the requester is always
  `pragmati_app` (approver roles can't insert requisitions), and each approver role maps to one step, so one actor can't
  reach two steps. The actor-based triggers become meaningful with real user ids (real auth, parked); until then their
  tests reach them only through planted rows (a test-only `approval_steps` row, an owner-planted `requested_by`).

## Decided already (CLAUDE.md Rules; not open)
- No tenant or client-system name in `app/core/`; the difference lives in the `ApprovalPort` adapters and `tenants.py`.
- PII never leaves the database. Requisitions hold no personal data (a job title, a headcount, a branch code, a seat id),
  and events still carry ids, codes and counts only: never the title.
- Every new table: tenant FK, `(tenant_id, pod_id)` FK to `pods`, RLS by tenant **and pod** (pod-private, like hires),
  FORCE RLS, `nullif(current_setting(...), '')`. New migration 013; checksums; ceiling until PROOF.
- `POST /v1/erp/events`: verify the HMAC, reply `202` in under 500 ms, then work in the worker. The route connects as
  `pragmati_integration` only. A Resend of an event id behaves as the roll-off does (duplicate / requeued / mismatch).
- An `async def` route runs no transaction on the event loop (`run_in_threadpool`); ordering timestamps use `clock_timestamp()`.
- Fail closed: no valid persona → `401`; a role that may not do a thing → refused, and the refusal is an event.
- A template or CSS change reruns every proof (01–03, 05–09, and the new 10) before merge.

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-10-01 | **B-02, first card:** a test sends N = 50 signed roll-off events at the same moment; every reply is `202` in < 500 ms, the p95 is printed, each event id has exactly one outbox row and is processed once. PROOF-10 repeats it over real HTTP against the stack, 25 roll-offs + 25 seat events. | OUT-10-03 |
| FR-10-02 | `ApprovalPort` gains `steps() -> tuple[str, ...]` (the steps that must all approve before a requisition opens; `()` = it opens at once) and `step_for(role) -> str | None`. `is_approved` (hires) is unchanged and still answers yes in both adapters (row 12). *Removed by FIX-07 (Dec 12): row 12 approves offers, not hires.* | OUT-10-04 |
| FR-10-03 | Adapters: Carbon Bank `MatrixApproval`: steps `("branch", "hq_risk")`, `branch_manager` → `branch`, `risk_approver` → `hq_risk`. Silico `ClientErpApproval`: steps `()` (the client opened the seat in its own ERP). `AutoApprove` is deleted; `tenants.py` names the new ones. | OUT-10-04 |
| FR-10-04 | A Carbon Bank recruiter or HR exec creates a requisition: title (1–120 characters), headcount (1–50), branch code. The branch code is checked through `HcmDirectoryPort.check_branch` (new; PeopleCore: in the simulator's branch list; NoHcm: always valid). It starts `pending_approval`. | OUT-10-01 |
| FR-10-05 | An approver records **approve** or **reject** (reject needs a reason code from a fixed list) on **their own step** of a `pending_approval` requisition. One decision per step, final. | OUT-10-01 |
| FR-10-06 | After each decision, in the same transaction (requisition row locked): any `reject` → `rejected`; every step approved → `open` with `opened_at = clock_timestamp()`; otherwise it stays `pending_approval`. Order of the two approvals doesn't matter. | OUT-10-01 |
| FR-10-07 | A decision can't be changed or deleted: the app role has only `insert`, `select` on `requisition_decisions`, and a trigger refuses `update` and `delete` for every role, the owner included. `decided_at` is set by the database (`clock_timestamp()`), never by the request. | OUT-10-01 |
| FR-10-08 | The database refuses a decision on a step that isn't mapped to the **login role** (`approval_steps (tenant_id, step, db_role)` + RLS `with check` on `current_user`). What this guarantees: a connection as `pragmati_branch_approver` can record only the branch step, whatever `app.role` says, so the two steps need two DB roles. What it does not: which human holds a persona (KL-10-03). A test compares `approval_steps` with each adapter's `steps()` / `step_for()`. | OUT-10-01 |
| FR-10-16 | Separation of duties (database): `decided_by` and `requested_by` are set by triggers from `current_user`; an approval by an actor who already approved another step of the requisition, or who is its requester, is refused. | OUT-10-01 |
| FR-10-09 | The Bench ERP sends a signed `seat.opened` event to `POST /v1/erp/events` (same scheme as the roll-off; `Idempotency-Key` = the ERP's event id): `{"type", "seat_id" ("ERP-SEAT-0001"), "pod_id", "title", "headcount"}`. The route checks the body, puts one outbox row (`requisition.seat_opened`) and answers `202`. | OUT-10-02 |
| FR-10-10 | The worker creates one requisition: `source = 'erp'`, `external_ref = seat_id`, that pod, no branch code, status from the tenant's `ApprovalPort` (`()` → `open` at once). The same seat id again (another event id) creates nothing and emits `requisition_seat_duplicate`. | OUT-10-02 |
| FR-10-11 | The Bench ERP simulator page gets an **Open seat** form (pod, title, headcount) and a Resend per seat; it shows the ATS's answer and round trip, like Roll off. | OUT-10-02 |
| FR-10-12 | Pages: `/requisitions` (your pod's list: title, headcount, status, each step's state and time), `/requisitions/{id}` (timeline of decisions with the DB time and the step, never a person's name), a create form (Carbon Bank only, from `tenants.py`), Approve / Reject only for the approver of a step still open. | OUT-10-01, 02 |
| FR-10-13 | Two new Carbon Bank personas in the picker: **Branch manager** (`branch_manager`) and **HQ/Risk approver** (`risk_approver`), pod `cb-ta`. Each persona's requests run as its own login role, **`pragmati_branch_approver`** or **`pragmati_risk_approver`** (both members of the group role `pragmati_approver`; `approver_tx`), never `pragmati_app`. They reach only `/requisitions*`, `/login`, `/healthz` and the event console; every other internal route answers `403` for them (one dependency; a test classifies every route). | OUT-10-01 |
| FR-10-15 | `pragmati_approver` (group role; its two login members inherit) grants (exact, tested like `pragmati_integration`): `select` on `requisitions`, `requisition_decisions`, `approval_steps`; `update (status, opened_at, closed_at)` on `requisitions` (also what lets it lock the row); `insert` on `requisition_decisions`; `insert` and `select` on `events`, its `select` limited by a restrictive policy to `requisition_%` events of its tenant. Nothing on any other table. RLS (tenant + pod, and the step check) applies to it as to the app. | OUT-10-01 |
| FR-10-14 | Events (allowlist in `app/core/events.py`): `requisition_created` (requisition_id, source, steps), `requisition_decision_recorded` (requisition_id, step, decision, reason), `requisition_decision_refused` (requisition_id, code), `requisition_opened` (requisition_id, source, `duration_sec` from created), `requisition_rejected` (requisition_id, step), `requisition_seat_duplicate` (seat_id, outbox_id), `requisition_seat_requeued` (seat_id, outbox_id: a Resend brought a dead seat row back), `requisition_seat_failed` (seat_id, outbox_id, reason: the seat's outbox row went dead). Never the title. | all |

## Data (migration 013)
- **`requisitions`**: `id` uuid, `tenant_id`, `pod_id` ((tenant, pod) FK), `title` text (1–120), `headcount` int (1–50),
  `branch_code` text null, `source` (`app` | `erp`), `external_ref` text null (check: set iff `source = 'erp'`),
  `status` (`pending_approval` | `open` | `rejected`), `requested_by` (set by trigger: `current_user || ':' || app.role`), `created_at`, `opened_at`, `closed_at`.
  Unique `(tenant_id, source, external_ref)` where `external_ref` is not null. RLS tenant + pod (worker `system` excepted, as
  `hires`). App role: `select`, `insert` (create). Approver role: `select`, `update (status, opened_at, closed_at)`. Worker: `select`, `insert`.
- **`requisition_decisions`**: `id`, `tenant_id`, `pod_id`, `requisition_id` FK, `step`, `decision` (`approve` | `reject`),
  `reason` (null for approve; one of `budget_not_available`, `headcount_freeze`, `duplicate_request`, `role_not_justified`,
  `other` for reject: check), `decided_by` (the login role, set by the trigger), `decided_at` default `clock_timestamp()`. Unique `(requisition_id, step)`.
  App role: `select` only. Approver role: `select`, `insert` only. Trigger: `update` or `delete` raises for everyone. RLS tenant + pod; `with check` also
  requires a row in `approval_steps` for (tenant, step, `current_user`). A second trigger refuses an approval by an actor who
  already approved another step of this requisition or who is its requester (FR-10-16).
- **`pragmati_approver`** (new group role, NOLOGIN) with grants as FR-10-15 and a restrictive policy on `events`
  (`event_name like 'requisition\_%'`) for that role; login members **`pragmati_branch_approver`** and
  **`pragmati_risk_approver`** (created by `ensure_roles`, passwords in `.env.example`), INHERIT.
- **`approval_steps`** (`tenant_id`, `step`, `db_role`), seeded: `carbon_bank` · `branch` · `pragmati_branch_approver`;
  `carbon_bank` · `hq_risk` · `pragmati_risk_approver`. Read-only for every app role.
- **`pragmati_integration`**: its restrictive outbox policy (010) is replaced by one allowing the kinds
  `availability.released` and `requisition.seat_opened` (still no hire hand-off).
- **`sim_bench_seats`** (sim-owned): seat id, pod, title, headcount, event id, last answer. Granted to `sim_role` only.
- Lock order: a new first rank, **requisition row → shortlist row → …**, through `lock_for_update(requisition_id=)`. Only
  the decision path locks it; the seat handler inserts (it locks no existing row).
- Seed: 2 Carbon Bank requisitions (one `pending_approval` with no decision, one with the branch approved) and 2 Silico
  seats in the simulator not yet sent.

## Flows
1. **Carbon Bank, happy path:** the recruiter creates "Teller, Hai Phong branch" (headcount 2, branch HP-01) →
   `pending_approval`, `requisition_created`. The HQ/Risk approver approves → still pending (1 of 2). The branch manager
   approves → `open`, `requisition_opened` with `duration_sec`.
2. **Reject:** either approver rejects with a reason → `rejected` at once; the other step's buttons disappear; a later
   decision is refused `not_pending`.
3. **Silico seat:** the ERP sim's Open seat → signed `seat.opened` → `202 accepted` → the worker creates an `open`
   requisition in that pod → it shows on that pod's `/requisitions` (not other pods').
4. **Failures:** bad signature → `401`; a body that isn't a valid seat → `422` with field names; same event id → `202
   duplicate`; same seat, new event id → no second requisition, `requisition_seat_duplicate`; the worker fails 3 times →
   `dead`, and Resend requeues it as for roll-offs.

## API contract
- `POST /v1/erp/events` (existing): the `type` picks the event kind. `seat.opened` → `202` `{"status": "accepted" | "duplicate"
  | "requeued"}`, `401` `bad_signature` / `clock_skew`, `409` `event_mismatch`, `422` `{"error": "invalid_event", "fields": [...]}`
  (unknown pod, a title outside 1–120 characters or with control characters, a headcount outside 1–50, a seat id not matching
  `ERP-SEAT-\d{4,6}`). An unknown `type` → `422` `fields: ["type"]`.
- `GET /requisitions`, `GET /requisitions/{id}` (404 for another pod's or tenant's), `POST /requisitions` (303; 422 the form
  again; 403 where the tenant has no in-app create), `POST /requisitions/{id}/decisions` (`decision`, `reason`): 303; 403
  `not_an_approver`; 409 `already_decided` / `not_pending`; 422 a reject without a reason.

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input | now | Title, headcount, branch, reason and the seat body checked; errors name the field, never echo the value. |
| Duplicates | now | Same event id → duplicate; same seat id → one requisition; same step twice → `409 already_decided` (unique index). |
| Two people at once | now | Both approvers at the same moment: the requisition row lock orders them; exactly one `requisition_opened`. A race test shows the wait (`pg_blocking_pids`). |
| Failure and retry | now | Seat handler: 3 attempts, then `dead`; Resend requeues. The decision path is one transaction: all or nothing. |
| Permissions | now | Recruiter or HR exec can't decide (`403`); an approver can't create or reach any other page (`403`); the DB refuses a step that isn't the role's; another pod's requisition is `404`. |
| Money / time | now / n/a | `decided_at` and `opened_at` from the DB clock. No money (budget check: out). |
| Edit a decision | now | Refused by grants and by a trigger, the owner included (tested as owner). |
| Seat for a pod that isn't the tenant's | now | `422 fields: ["pod_id"]`, nothing stored. |
| Cancel / close a requisition | later | Row 12. |

## Security
- Approver roles exist only as picker personas; their `step` is enforced in the database, not only in the web layer.
- `requisition_decisions` is append-only for every role; the trigger is in the migration, so a superuser would have to
  drop it, which leaves a schema change.
- `pragmati_integration` gains exactly one outbox kind; `tests/test_integration_role.py` is extended (still refused on
  hires, candidates, submittals, pod notes, and now requisitions: it never touches them, the worker does).
- The seat title is client data, not personal data; it stays out of events and logs anyway (allowlist).
- Approver requests run as `pragmati_approver`, which can read nothing about candidates: a route mistake still reads 0
  personal data (permission error), not just a filtered page.
- **Known limit (KL-10-03, Hoang, Dec 7):** without real auth, persona = identity: the prototype proves two DB roles
  signed off, not two humans; the web layer maps the verified persona JWT to a login role. AC-10-19 and AC-10-20 hold
  today through the role mapping; the actor triggers matter once real user ids exist (see "Decided by Hoang").
- **Known limit (KL-10-02, accepted by Hoang, Dec 7):** the append-only trigger stops every role that uses the tables
  (app, approver, worker, integration); the table owner (`pragmati_owner`, which runs migrations) and a superuser can
  disable or drop it. Guard: a test checks after all migrations that the trigger exists and is enabled, and the
  migration checksums show any edit to 013. A hash chain (B-36) would make a bypass detectable afterwards.

## Done when: tests (C-10-002 writes them first, failing)
- `test_requisitions.py`: either order opens; reject closes; one decision per step; a recruiter's decision is `403` and an
  event; another pod's requisition `404`; the timeline shows DB times.
- `test_requisition_audit.py`: `update` and `delete` on `requisition_decisions` fail as the app role, the approver role
  **and as the owner** (the trigger; the owner could still disable it: KL-10-02, so the trigger's presence and `tgenabled` are
  checked too);
  as `pragmati_branch_approver` with `app.role` set to the risk approver's, inserting `hq_risk` fails; separation of duties
  both ways: the same actor approving both steps (a test-only extra `approval_steps` row lets one role reach both) is
  refused while two actors succeed; an approval by the requester (a requisition planted by the owner with that actor as
  `requested_by`) is refused; `decided_by` and `requested_by` ignore what the insert sends.
- `test_seat_events.py`: one signed seat event → exactly one `open` requisition with no branch code; same id → duplicate;
  same seat, new id → still one; bad bodies → `422`; the integration role can insert a seat row but still can't see a hand-off.
- `test_erp_burst.py` (C-10-001, B-02): 50 at once, all `202` < 500 ms, p95 printed, each processed once.
- `test_approver_role.py`: the exact grants of `pragmati_approver`; as that role, `select` on `candidates`, on every contact
  and CV column (read from the catalog), and on `candidate_sources`, `hires`, `submittals`, `pod_notes`, `import_rows`,
  the shortlist tables fails with a permission error; a decision on another step's or another tenant's requisition fails.
- `test_approval_port.py`: `approval_steps` equals each adapter's steps; no core branching (existing scan covers the new files).

## Done when: `scripts/proof_10.sh`
Fresh reset; the Carbon Bank flow over HTTP as the three personas (both orders, a rejection, every refusal); the seat flow
from the simulator's button; 25 + 25 concurrent signed events with curl (p95 of the 202); the PII and log scans; the
`requisition_opened` `duration_sec` and the seat latency printed. Totals line `PROOF-10: N PASS / M FAIL`.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-10-01 | 50 concurrent signed events: all `202`, each < 500 ms, p95 reported; one outbox row and one completion each | FR-10-01 |
| AC-10-02 | Branch then HQ/Risk, and HQ/Risk then branch: both end `open`, one `requisition_opened` each | FR-10-05, 06 |
| AC-10-03 | One approval only: still `pending_approval`; a reject: `rejected` and no further decision accepted | FR-10-06 |
| AC-10-04 | `update` / `delete` on a decision fail as `pragmati_app` and as the owner; `decided_at` ignores any time sent | FR-10-07 |
| AC-10-05 | The DB refuses a decision whose step isn't mapped to the login role (`current_user`) | FR-10-08 |
| AC-10-06 | One seat event → one `open` Silico requisition in that pod, no branch code; repeat id → duplicate; same seat → one | FR-10-09, 10 |
| AC-10-07 | Bad signature 401; invalid seat bodies 422 naming fields only; unknown type 422 | FR-10-09 |
| AC-10-08 | Recruiter / HR exec deciding → 403 + `requisition_decision_refused`; approver personas get 403 on every non-requisition route | FR-10-13 |
| AC-10-09 | Another pod's or tenant's requisition → 404; Pod B never sees Pod A's seat | FR-10-12 |
| AC-10-10 | No title, name or contact in events, logs or outbox other than the seat's own outbox payload; allowlist enforced | FR-10-14 |
| AC-10-11 | Two approvers at the same moment: one waits (`pg_blocking_pids`), one `requisition_opened` | FR-10-06 |
| AC-10-12 | `approval_steps` matches the adapters; no client name in `app/core/`; `AutoApprove` gone | FR-10-02, 03 |
| AC-10-13 | The integration role inserts `requisition.seat_opened` rows but still can't select a hire hand-off | FR-10-09 |
| AC-10-15 | As `pragmati_approver`: `select` on `candidates`, on every contact and CV column, and on `candidate_sources`, `hires`, `submittals`, `pod_notes`, `import_rows` and the shortlist tables fails with a permission error; its grants are exactly FR-10-15's | FR-10-13, 15 |
| AC-10-16 | As `pragmati_approver`: a decision on a step that isn't its role's, or on another tenant's requisition, fails (with-check violation or 0 rows), and nothing is written | FR-10-08, 15 |
| AC-10-17 | The append-only trigger exists and is enabled after all migrations (KL-10-02 guard) | FR-10-07 |
| AC-10-18 | As `pragmati_branch_approver` with `app.role` set to the risk approver's, recording the `hq_risk` step fails | FR-10-08 |
| AC-10-19 | The same actor can't approve both steps of one requisition (refused); two different actors can | FR-10-16 |
| AC-10-20 | The requester can't approve their own requisition; `requested_by` / `decided_by` ignore inserted values | FR-10-16 |
| AC-10-21 | An approver's `/events/recent` shows only `requisition_*` events and runs no lookup on candidates, hires or import rows (statement spy) | FR-10-13, 15 |
| AC-10-14 | The simulator's Open seat shows `202 in N ms`, and the seat appears on that pod's `/requisitions` (human check) | FR-10-11, 12 |

## CLAUDE.md changes on approval (written when the SPEC is approved)
- Ports table: `ApprovalPort` row → `MatrixApproval` (Carbon Bank) / `ClientErpApproval` (Silico), "Build".
- Tenancy: `pragmati_approver` (grants FR-10-15; approver personas only). Personas: add Branch manager and HQ/Risk approver; the pod-scoping list: `requisitions` and `requisition_decisions` by pod.
- Lock order: requisition row first.
- Rule: "Requisition decisions are append-only for every role (grants + trigger); the database checks the step against the role."
- Telemetry: the six new events.

## Questions (answered Dec 7; see "Decided by Hoang")
- **Q1 Who are the approvers?** (A, recommended) two new picker personas, route-gated (FR-10-13, KL-10-01). (B) Approvers
  decide through a signed one-time link, like row 09 (no persona; about one card more). (C) The HR exec records decisions
  on their behalf (no separation of duties; weak for SBV).
- **Q2 Hires and requisitions:** (A, recommended) independent in row 10; hires keep today's flow until row 12. (B) A hire
  must point to an open requisition (changes the seed and PROOF-02/03; about two cards more).
- **Q3 Audit strength:** (A, recommended) append-only with grants and a trigger, DB clock; hash chain as a backlog item.
  (B) A hash chain now (each decision stores the SHA-256 of the previous one per requisition; about one card more).

**Estimate:** about 10.5 h in 7 cards: C-10-001 burst test (B-02) 45 m, C-10-002 acceptance tests 90 m, C-10-003 migration
013 120 m, C-10-004 port, adapters and core 90 m, C-10-005 seat events, worker and simulator 90 m, C-10-006 pages,
personas and route gate 90 m, C-10-007 `proof_10` and reruns 90 m. Cut: Dec 14 EOD (ICT).

## Change log
- Dec 7: draft (fast lane, Opus).
- Dec 7: approved by Hoang. Q1 A + `pragmati_approver` (FR-10-15, AC-10-15, AC-10-16; KL-10-01 deleted), Q2 A, Q3 A
  (KL-10-02, AC-10-17; B-36 hash chain).
- Dec 7, before C-10-001 (Hoang, after a side review of the shared role): group role + two login roles, step check on
  `current_user`, separation of duties in the database (FR-10-16), AC-10-18…21, KL-10-03; FR-10-08 reworded to what
  it guarantees.
- Dec 8, C-10-004 approval (Hoang): refusals the database raises on a decision (requester, same actor twice, a step
  that isn't the login role's) are recorded as `requisition_decision_refused` with their own codes
  (`requester_cannot_decide`, `same_actor_twice`, `step_not_allowed`).
- Dec 8, C-10-005 approval (Hoang): FR-10-14 gains `requisition_seat_requeued` and `requisition_seat_failed` (the
  seat's twins of `rolloff_requeued` and `rolloff_failed`). The simulator's Open seat takes the pod as a typed field
  (the page names no pod). New regression test `tests/test_pages_at_each_migration.py`: every page proofs 01–09 open
  answers 200 with the DB at the ceiling (012) and with every migration (013).
- Dec 8, PROOF-10 finding (Hoang): the approver login roles are tenant-bound for reads and writes too. Migration 014 adds
  a restrictive policy for `pragmati_approver` on `requisitions`, `requisition_decisions` and `events`: a row only if
  `approval_steps` gives `current_user` a step in the row's tenant (never granted by `app.tenant_id`). AC-10-16 now
  also covers reads: with `app.tenant_id` switched to another tenant, an approver role reads 0 of its rows.
