# SPEC-12: Offers + counter-offers

**Status:** Approved (Dec 11, Hoang)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** [INTENT-12](../intent/INTENT-12.md) (Approved Dec 11, Hoang; all leans)

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-12-01 | A recruiter or HR exec creates an offer for a visible, active candidate from a seeded tenant `offer_templates` grade template (role title, integer `base_salary`, `allowance`, `branch_code` checked via `HcmDirectoryPort.check_branch()`, `start_date`, `probation_days`, `notice_days`, `clauses`, optional `requisition_id`). Creates `offers` + immutable `offer_versions` `v1`. | OUT-12-01 |
| FR-12-02 | A recruiter or HR exec creates a counter-offer / revision on an open offer (`pending_approval`, `approved`, `rejected`, or `sent`), inserting immutable `offer_versions` `v(N+1)` with a `change_reason` code, incrementing `offers.current_version_no`, and resetting approval state to `pending_approval` (or `approved` if `ApprovalPort.offer_steps(in_band)` is empty). | OUT-12-01 |
| FR-12-03 | `offer_versions` is immutable in PostgreSQL: triggers refuse `DELETE`, `TRUNCATE`, and `UPDATE` for every role except `pragmati_eraser` scrubbing unhired candidates' compensation terms on erasure. The offer detail page shows side-by-side diffs between any two versions (`v1` vs `v2`, …) and renders a printable offer letter preview. | OUT-12-01 |
| FR-12-04 | Each version computes `in_band = (base_salary >= band_min and base_salary <= band_max)`. `ApprovalPort` gains `offer_steps(in_band: bool) -> tuple[str, ...]`: Carbon Bank `MatrixApproval` returns `("branch",)` for in-band offers (CL-3) and `("branch", "hq_risk")` for out-of-band offers; Silico `ClientErpApproval` returns `()`. | OUT-12-02 |
| FR-12-05 | Approvers (`cb_branch_manager`, `cb_risk_approver`, connecting via `approver_tx` / `pragmati_approver`) record append-only `offer_decisions` (`approve` or `reject` with fixed reason code) on the offer's current version in either order. Once every required step in `offer_steps(in_band)` approves, `offers.status` moves to `approved`; any reject moves `offers.status` to `rejected`. Separation of duties and step ownership are enforced in PostgreSQL (mirroring row 10). | OUT-12-02 |
| FR-12-06 | Sending an offer (`POST /offers/{id}/send`) moves `offers.status` from `approved` to `sent` and stamps `sent_at`. Both `app/core/offers.py` and a PostgreSQL `BEFORE UPDATE` trigger refuse moving `offers.status` to `sent` unless every required approval for the current version exists (so an out-of-band offer can never be sent without both Branch and HQ/Risk sign-offs, even in SQL). | OUT-12-02 |
| FR-12-07 | Accepting a `sent` offer (`POST /offers/{id}/accept`) takes `national_id` (plus `branch_code` and `start_date` from the accepted version), locks `offer` (rank 1), and calls the existing `app/core/hires.py` `record_offer(...)` inside the same transaction (zero second hire path). On `queued` result, sets `offers.status = 'accepted'`, `offers.hire_id = result.hire_id`, `accepted_at = now()`. Repeat or concurrent accepts return `409`; direct `/candidates/{id}/hires` (`proof_02.sh`, `proof_03.sh`) stays unchanged. | OUT-12-03 |
| FR-12-08 | Recruiters can mark a `sent` offer `declined` or any non-accepted open offer `withdrawn`, closing it without creating a hire. | OUT-12-03 |
| FR-12-09 | `pragmati_approver` widens route access to `(/requisitions*, /offers*)` and catalog grants to `offer_templates`, `offers`, `offer_versions`, `offer_decisions`, and `offer_%` events — while keeping **zero** access to `candidates`, `hires`, or any `RAW_NAME` PII column, and staying tenant-bound via `approval_steps` on `current_user`. | OUT-12-04 |
| FR-12-10 | All 9 `offer_%` events are allowlisted and carry zero salary, allowance, name, or free text. `app/core/erasure.py` (`pragmati_eraser`) scrubs `base_salary = 0, allowance = 0, clauses = '', erased_at = now()` on unhired candidates' `offer_versions` (hired candidates are already blocked by `hire_exists`) while preserving append-only `offer_decisions` (UUIDs/codes only). Zero client names in `app/core/`. Restore 1-line htmx SHA-256 in `README.md`. | OUT-12-04 |

## Data

### Migration `db/migrations/024_offers.sql`

1. **`offer_templates`** (reference table, no tenant PII, no RLS — mirrors `approval_steps`; added to `test_tenant_guard.py::REFERENCE_TABLES`):
   - `tenant_id text not null references tenants (id)`
   - `code text not null check (code ~ '^[a-z0-9_]{1,32}$')`
   - `grade text not null check (char_length(grade) between 1 and 32)`
   - `title text not null check (char_length(title) between 1 and 80)`
   - `currency text not null default 'VND' check (currency in ('VND', 'USD'))`
   - `min_salary bigint not null check (min_salary > 0)`
   - `max_salary bigint not null check (max_salary >= min_salary)`
   - `default_allowance bigint not null default 0 check (default_allowance >= 0)`
   - `probation_days int not null default 60 check (probation_days between 0 and 180)`
   - `notice_days int not null default 30 check (notice_days between 0 and 90)`
   - `clauses text not null check (char_length(clauses) between 1 and 1000)`
   - `primary key (tenant_id, code)`
   - Seeded: 4 Carbon Bank templates (`cb_g5_analyst` 18M–28M VND, `cb_g6_engineer` 35M–55M VND, `cb_g7_lead` 55M–80M VND, `cb_g8_branch` 25M–40M VND) + 1 Silico template (`si_contractor` 2500–5500 USD).

2. **`offers`** (pod-private, `ENABLE` + `FORCE ROW LEVEL SECURITY`):
   - `id uuid primary key default gen_random_uuid()`
   - `tenant_id text not null references tenants (id)`, `pod_id text not null` (composite FK to `pods`)
   - `candidate_id uuid not null references candidates (id)`
   - `requisition_id uuid` (composite FK to `requisitions (id, tenant_id, pod_id)`)
   - `template_code text not null` (composite FK to `offer_templates (tenant_id, code)`)
   - `current_version_no int not null default 1 check (current_version_no >= 1)`
   - `status text not null default 'pending_approval' check (status in ('pending_approval', 'approved', 'rejected', 'sent', 'accepted', 'declined', 'withdrawn'))`
   - `hire_id uuid unique references hires (id)` (`check ((status = 'accepted') = (hire_id is not null))`)
   - `requested_by text not null default ''` (stamped by `BEFORE INSERT` trigger)
   - `sent_at timestamptz`, `accepted_at timestamptz`, `closed_at timestamptz`
   - `created_at timestamptz not null default now()`, `updated_at timestamptz not null default now()`
   - `unique (id, tenant_id, pod_id)`
   - Partial unique index `offers_one_active_per_candidate on offers (tenant_id, pod_id, candidate_id) where status in ('pending_approval', 'approved', 'sent')`

3. **`offer_versions`** (pod-private, `FORCE RLS`, immutable):
   - `id uuid primary key default gen_random_uuid()`
   - `tenant_id text not null references tenants (id)`, `pod_id text not null` (composite FK to `pods`)
   - `offer_id uuid not null` (composite FK to `offers (id, tenant_id, pod_id)`)
   - `version_no int not null check (version_no >= 1)`
   - `template_code text not null` (composite FK to `offer_templates (tenant_id, code)`)
   - `role_title text not null check (char_length(role_title) between 1 and 120)`
   - `grade text not null check (char_length(grade) between 1 and 32)`
   - `currency text not null check (currency in ('VND', 'USD'))`
   - `base_salary bigint not null check (base_salary > 0 or erased_at is not null)`
   - `allowance bigint not null default 0 check (allowance >= 0)`
   - `band_min bigint not null check (band_min > 0)`, `band_max bigint not null check (band_max >= band_min)`
   - `in_band boolean not null` (`check (in_band = (base_salary >= band_min and base_salary <= band_max) or erased_at is not null)`)
   - `branch_code text`
   - `start_date date not null`
   - `probation_days int not null check (probation_days between 0 and 180)`
   - `notice_days int not null check (notice_days between 0 and 90)`
   - `clauses text not null check (char_length(clauses) between 0 and 1000)`
   - `change_reason text not null default 'initial' check (change_reason in ('initial', 'candidate_counter', 'band_adjustment', 'start_date_change', 'branch_change', 'other'))`
   - `created_by text not null default ''` (stamped by `BEFORE INSERT` trigger)
   - `created_at timestamptz not null default clock_timestamp()`
   - `erased_at timestamptz`
   - `unique (offer_id, version_no)`, `unique (id, offer_id, tenant_id, pod_id)`

4. **`offer_decisions`** (pod-private, `FORCE RLS`, append-only):
   - `id uuid primary key default gen_random_uuid()`
   - `tenant_id text not null references tenants (id)`, `pod_id text not null` (composite FK to `pods`)
   - `offer_id uuid not null`, `version_id uuid not null` (composite FK to `offer_versions (id, offer_id, tenant_id, pod_id)`)
   - `step text not null check (step ~ '^[a-z_]{1,32}$')`
   - `decision text not null check (decision in ('approve', 'reject'))`
   - `reason text` (`check ((decision = 'approve' and reason is null) or (decision = 'reject' and reason in ('above_pay_band', 'budget_not_available', 'terms_non_compliant', 'role_mismatch', 'other')))`)
   - `decided_by text not null default ''` (stamped by trigger to `current_user`)
   - `decided_at timestamptz not null default clock_timestamp()` (stamped by trigger)
   - `unique (version_id, step)`

### Triggers (enforced in Postgres)
- `offers_set_requester` (`BEFORE INSERT` on `offers`) and `offer_versions_set_creator` (`BEFORE INSERT` on `offer_versions`): stamp `current_user || ':' || app.role`.
- `offer_versions_immutable` (`BEFORE UPDATE OR DELETE` + `BEFORE TRUNCATE` on `offer_versions`): refuses `DELETE`/`TRUNCATE` for everyone; refuses `UPDATE` for everyone except `current_user = 'pragmati_eraser'` scrubbing `erased_at`, `base_salary = 0`, `allowance = 0`, `clauses = ''`.
- `offer_decisions_check_actor` (`BEFORE INSERT` on `offer_decisions`): stamps `decided_by := current_user`, `decided_at := clock_timestamp()`, refuses requester deciding on their own offer version, refuses same actor approving two steps of the same version.
- `offer_decisions_append_only` (`BEFORE UPDATE OR DELETE` + `BEFORE TRUNCATE` on `offer_decisions`): refuses all mutations for every role.
- `offers_check_send_approval` (`BEFORE UPDATE OF status` on `offers`): when `new.status = 'sent'`, verifies current version (`version_no = new.current_version_no`) has zero `'reject'` decisions and has `'approve'` decisions covering `'branch'` (if `in_band` and `approval_steps` has `'branch'` for `new.tenant_id`) or ALL `approval_steps` for `new.tenant_id` (if `not in_band`). Raises `check_violation` otherwise!

### RLS & grants
- Permissive `tenant_and_pod` on `offers`, `offer_versions`, `offer_decisions` (all with `nullif(current_setting('app.tenant_id', true), '')` and `nullif(current_setting('app.pod_id', true), '')`).
- Restrictive `approver_own_tenant_only` (`to pragmati_approver`) on `offers`, `offer_versions`, `offer_decisions` (tenant matched via `approval_steps` on `current_user`, mirroring `014_approver_tenant_bound.sql`).
- Restrictive `approver_step_is_the_login_roles` (`FOR INSERT TO pragmati_approver`) on `offer_decisions`.
- Replace `approver_requisition_events_only` on `events` with `approver_decision_events_only`: `event_name like 'requisition\_%' or event_name like 'offer\_%'`.
- Permissive `eraser_tenant` (`to pragmati_eraser`) on `offers` and `offer_versions`.
- **Grants:**
  - `pragmati_app`: `SELECT` on `offer_templates`, `offer_decisions`; `SELECT, INSERT` on `offers`, `offer_versions`; `UPDATE (current_version_no, status, hire_id, sent_at, accepted_at, closed_at, updated_at)` on `offers`. Zero `DELETE` grants.
  - `pragmati_approver`: `SELECT` on `offer_templates`, `offers`, `offer_versions`, `offer_decisions`; `UPDATE (status, closed_at, updated_at)` on `offers`; `INSERT` on `offer_decisions`. Zero access to `candidates`, `hires`, or any `RAW_NAME` column.
  - `pragmati_eraser`: `SELECT` + `UPDATE (updated_at)` on `offers`; `SELECT` + `UPDATE (base_salary, allowance, clauses, erased_at)` on `offer_versions`.

### Lock order (`app/core/locks.py`)
Insert `"offer": 1` right after `"requisition": 0` (shifting `shortlist`..`screening run` to `2..12`) and add `offer_id: str | None = None` to `lock_for_update` (and `offers` to `LOCKED_TABLES` in `tests/test_lock_order.py`).
- `offers.accept`: `offer` (1) → `candidate` (6) → `hire` (7) → `submittals` (8). Monotonic!
- `erasure.erase`: `offer` (1) → `shortlist` (2) → `guest link` (3) → `import row` (5) → `candidate` (6) → `hire` (7) → `screening result` (9). Monotonic!

## Flows

### Flow 1: Carbon Bank in-band offer (CL-3 fast path)
1. `cb_recruiter` opens `/offers` (or candidate page), picks candidate + template (`cb_g6_engineer`, 35M–55M VND), sets `base_salary = 45_000_000`, `branch_code = CB-HN-01`, `start_date`, submits `POST /offers`.
2. Core checks branch via `HcmDirectoryPort.check_branch()`, classifies `in_band = True`, `offer_steps(True) == ("branch",)`, creates `offers` (`pending_approval`) + `offer_versions` `v1`, emits `offer_created`.
3. `cb_branch_manager` signs in → opens `/offers/{id}` (sees grade/salary/band/clauses, never candidate name/contacts) → clicks **Approve** (`POST /offers/{id}/decisions`). `offer_decisions` records `(v1, 'branch', 'approve')`, `offers.status` moves to `approved`, emits `offer_decision_recorded` + `offer_approved`.
4. `cb_recruiter` clicks **Send offer** (`POST /offers/{id}/send`) → `offers.status = 'sent'`, `sent_at = now()`, emits `offer_sent`.

### Flow 2: Out-of-band counter-offer + dual sign-off
1. Candidate counters at `62_000_000` VND (above `55_000_000` `band_max`). `cb_recruiter` submits `POST /offers/{id}/versions` (`change_reason = 'candidate_counter'`).
2. Core locks `offer` (1), inserts immutable `v2` (`in_band = False`), updates `offers.current_version_no = 2, status = 'pending_approval', sent_at = null`, emits `offer_version_created`. Side-by-side compare view shows `v1` (45M, in-band) vs `v2` (62M, out-of-band, +17M).
3. Attempting `POST /offers/{id}/send` now → `409` (`not_approved`).
4. `cb_branch_manager` approves `v2` → `offers.status` stays `pending_approval` (1 of 2). Attempting `POST /offers/{id}/send` STILL → `409` (both core AND DB trigger refuse sending out-of-band without `hq_risk`!).
5. `cb_risk_approver` approves `v2` (works in either order: Risk-then-Branch or Branch-then-Risk!) → `offers.status` becomes `approved`. Now `POST /offers/{id}/send` succeeds (`303`, `status = 'sent'`).

### Flow 3: Acceptance → single hires core → PeopleCore hand-off
1. On a `sent` offer, `cb_recruiter` enters `national_id` and submits `POST /offers/{id}/accept`.
2. Core locks `offer` (1), verifies `status == 'sent'` and `hire_id is None`, calls `hires.record_offer(conn, candidate_id, HireFields(national_id, branch_code, start_date), directory, approval, ui_trigger="offer_accept", locks_candidate=locks_candidate)` in the SAME transaction.
3. If `result.status == 'queued'`: updates `offers set status = 'accepted', hire_id = result.hire_id, accepted_at = now()`, emits `offer_accepted`, redirects `303 → /hires` (or `/offers/{id}` with link to `/hires`). Worker picks up the `hire.handoff` outbox row and runs row 02's PeopleCore hand-off (holding if locked, sending within 5 s when unlocked!).
4. **Failure paths:** if `hires.record_offer` returns `rejected` (e.g. malformed national ID or duplicate HCM ID), the offer stays `sent` (recruiter sees the exact row 02 validation error message and retries cleanly without duplicating offers; any rejected hire row is reused/updated on retry by `hires.record_offer`!). Repeat or concurrent `POST /offers/{id}/accept` → `409` (`already_accepted`), creating **zero** second hires.

## API contract

| Method & Path | Who | Request | Responses |
| --- | --- | --- | --- |
| `GET /offers` | recruiter, hr_exec, approver | Query `?status=` | `200` HTML list (`data-testid="offers-list"`). |
| `POST /offers` | recruiter, hr_exec | Form: `candidate_id`, `template_code`, `role_title?`, `base_salary`, `allowance?`, `branch_code?`, `start_date`, `requisition_id?` | `303 → /offers/{id}`; `403` (approver/delivery lead); `404`; `409` (active offer exists); `422` (bad salary/date/branch); `503` (directory unavailable). |
| `GET /offers/{offer_id}` | recruiter, hr_exec, approver | Query `?left=&right=` (version numbers to compare) | `200` HTML detail + version history + side-by-side diff + letter preview (`data-testid="offer-detail"`). Approvers see 0 candidate PII. |
| `POST /offers/{offer_id}/versions` | recruiter, hr_exec | Form: `base_salary`, `allowance?`, `branch_code?`, `start_date`, `change_reason`, `role_title?`, `clauses?` | `303 → /offers/{id}`; `403`; `404`; `409` (offer closed/accepted); `422`; `503`. |
| `POST /offers/{offer_id}/decisions` | approver only | Form: `decision` (`approve`\|`reject`), `reason?` | `303 → /offers/{id}`; `403` (non-approver / wrong step / requester); `404`; `409` (not pending / already decided); `422` (missing reject reason). |
| `POST /offers/{offer_id}/send` | recruiter, hr_exec | Form: none | `303 → /offers/{id}`; `403`; `404`; `409` (`not_approved` / wrong state). |
| `POST /offers/{offer_id}/accept` | recruiter, hr_exec | Form: `national_id` | `303 → /offers/{id}` (with link to hire); `403`; `404`; `409` (not sent / already accepted / hire conflict); `422` (validation error from hires core); `503`. |
| `POST /offers/{offer_id}/close` | recruiter, hr_exec | Form: `status` (`declined`\|`withdrawn`) | `303 → /offers/{id}`; `403`; `404`; `409` (already closed/accepted); `422`. |

### Events allowlist (`app/core/events.py`, all `offer_%`, zero salary/PII)
- `offer_created`: `offer_id`, `candidate_id`, `version_no`, `in_band`, `steps`
- `offer_version_created`: `offer_id`, `version_no`, `in_band`, `change_reason`, `steps`
- `offer_decision_recorded`: `offer_id`, `version_no`, `step`, `decision`, `reason?`
- `offer_decision_refused`: `offer_id`, `code`
- `offer_approved`: `offer_id`, `version_no`, `in_band`
- `offer_rejected`: `offer_id`, `version_no`, `step`
- `offer_sent`: `offer_id`, `version_no`, `in_band`
- `offer_accepted`: `offer_id`, `version_no`, `hire_id`
- `offer_closed`: `offer_id`, `version_no`, `status` (`declined`\|`withdrawn`)

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input | now | Non-integer or ≤0 `base_salary`, negative `allowance`, invalid date, unknown template or branch code, missing reject reason → `422` (nothing written). |
| Duplicates | now | Second active offer for the same candidate in the same pod → `409` (`offers_one_active_per_candidate`). Duplicate approval on same `(version_id, step)` → `409` (`already_decided`). Repeat accept → `409` (`already_accepted`). |
| Two people at once | now | Two approvers deciding simultaneously serialize on `lock_for_update(conn, offer_id=...)` (rank 1): second reads first's decision and exactly one emits `offer_approved`. Two concurrent accepts serialize on `offer` (rank 1): first creates 1 hire and sets `accepted`; second sees `accepted` and returns `409`. |
| Failure and retry | now | Directory check failure (`DirectoryUnavailable`) → `503`, nothing written, safe to retry. Malformed national ID on accept → `422` with row 02 message, offer stays `sent` for retry. Once queued, hand-off retries follow row 02's worker & PeopleCore lock unchanged. |
| Permissions | now | Approvers reach only `/requisitions*` and `/offers*`; `403` on all other routes and on offer create/revise/send/accept/close. Non-approvers get `403` on `POST /offers/{id}/decisions`. Delivery lead gets `403` on all offer POSTs (`needs_pod`) and sees 0 rows in offer tables. Other pod → `404`. |
| Money / time | now | Integer `bigint` VND/USD only (no floats). All timestamps from DB clock (`clock_timestamp()` / `now()`), rendered in ICT (`UTC+7`) in UI. |

## Security
- **Tenant & pod isolation:** `offers`, `offer_versions`, `offer_decisions` all carry `tenant_id` FK to `tenants`, composite `(tenant_id, pod_id)` FK to `pods`, `ENABLE` + `FORCE ROW LEVEL SECURITY`, and `nullif(...)` policies; registered in `test_tenant_guard.py`, `test_pod_guard.py`, `test_delivery_lead.py`.
- **Approver boundary:** `pragmati_approver` stays tenant-bound on `current_user` via `approval_steps`, has 0 access to `candidates`/`hires` and 0 `RAW_NAME` columns in catalog (`test_approver_role.py`).
- **Immutability & audit:** `offer_versions` refuses edits/deletes via trigger (only `pragmati_eraser` may scrub unhired comp terms); `offer_decisions` is strictly append-only for every role with zero PII/salary.
- **No PII in events/logs:** salary, allowances, clauses, national ID, and candidate names never enter `events`, logs, or URLs (`test_zz_no_pii_in_events.py`, `test_cv_text_paths.py`, `scan_logs.py`).

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-12-01 | `cb_recruiter` creates an offer from template `cb_g6_engineer` (45M VND, in-band) → `offers` (`pending_approval`) + `offer_versions` `v1` created; branch checked via `HcmDirectoryPort`; bad branch → `422`. | FR-12-01, FR-12-04 |
| AC-12-02 | Counter-offer creates `v2` (62M VND, out-of-band), resets status to `pending_approval`, and side-by-side compare shows `v1` vs `v2` diffs; direct SQL `UPDATE` and `DELETE` on `offer_versions` are refused by DB trigger (even as owner/app). | FR-12-02, FR-12-03 |
| AC-12-03 | In-band `v1` sends (`303`) after only `cb_branch_manager` approves (CL-3); out-of-band `v2` is refused (`409`) on send with 0 approvals and with only Branch approved — and direct SQL `UPDATE offers SET status = 'sent'` is refused by DB trigger — then succeeds after both Branch and HQ/Risk approve (tested in both orders: Branch→Risk and Risk→Branch). | FR-12-04, FR-12-05, FR-12-06 |
| AC-12-04 | Rejection by either approver requires a reason code (`422` without), sets `offers.status = 'rejected'`, and records append-only `offer_decisions` (DB refuses `UPDATE`/`DELETE` on `offer_decisions`). | FR-12-05 |
| AC-12-05 | Accepting a `sent` offer calls existing `hires.record_offer()` in the same tx, creates exactly 1 hire linked via `offers.hire_id`, refuses repeat & 2-thread concurrent accepts (`409`), and worker completes PeopleCore hand-off (including payroll-lock hold → unlock send); `scripts/proof_02.sh` and `proof_03.sh` pass untouched. | FR-12-07 |
| AC-12-06 | Declining or withdrawing an offer closes it with 0 hires created; Silico offers (`ClientErpApproval`) open `approved` immediately (0 approval steps). | FR-12-04, FR-12-08 |
| AC-12-07 | `pragmati_approver` catalog grants match exact allowlist with 0 `RAW_NAME` columns, stay tenant-bound if `app.tenant_id` is switched to `silico`, see `requisition_%` + `offer_%` events only, get `403` on non-`/requisitions*` / non-`/offers*` routes and on offer create/send/accept; Delivery lead gets `403` on all offer POSTs. | FR-12-09 |
| AC-12-08 | Erasing an unhired candidate with a declined/withdrawn offer scrubs `offer_versions` (`base_salary=0`, `allowance=0`, `clauses=''`, `erased_at` set) while preserving append-only `offer_decisions`; `test_zz_no_pii_in_events.py`, `test_lock_order.py`, `test_no_core_branching.py`, `test_cv_text_paths.py`, `test_tenant_guard.py`, `test_pod_guard.py`, `test_approver_role.py`, `test_eraser_role.py`, `test_foundation_web.py` all pass. | FR-12-10 |
| AC-12-09 | `scripts/proof_12.sh` proves AC-12-01..AC-12-08 against the live stack with 0 FAIL, all existing `proof_01`..`proof_16` + `proof_deploy` remain 0 FAIL (specifically `proof_02.sh`), and `docs/guide/HOW-TO.md` documents Row 12. | FR-12-10 |
