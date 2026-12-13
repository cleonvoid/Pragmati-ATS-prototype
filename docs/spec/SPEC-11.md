# SPEC-11: Interview scheduling + structured feedback

**Status:** Approved (Dec 11, Hoang)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** [INTENT-11](../intent/INTENT-11.md) (Approved Dec 11, Hoang; all leans)

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-11-01 | A recruiter or HR exec creates an interview for a visible, active candidate (optionally linked to a shortlist item and/or requisition) and assigns 0–N panelist keys from the tenant's `panelists` list. | OUT-11-01 |
| FR-11-02 | Scheduling uses **offer-and-pick** only: offering slots creates `offered` rows and never books a panelist until a slot is explicitly picked (CL-1). | OUT-11-01 |
| FR-11-03 | Picking a slot transitions the slot and interview to `scheduled` and records active `panelist_bookings` for every assigned panelist. PostgreSQL refuses any overlapping active booking for the same `(tenant_id, panelist_key)` via a GIST exclusion constraint (`btree_gist`), returning HTTP `409` on conflict even under concurrent requests. | OUT-11-01 |
| FR-11-04 | Rescheduling, no-shows, cancellations and completions update the slot's terminal status with a fixed `reason_code`, release its active `panelist_bookings` (freeing those times for re-booking), and keep every prior slot row intact (no overwrite, no delete). | OUT-11-01 |
| FR-11-05 | Every slot timestamp is stored in UTC (`timestamptz`) and formatted in each party's IANA timezone via Python stdlib `zoneinfo` (default `Asia/Ho_Chi_Minh` internally; selectable timezone via `?tz=` on internal and guest pages). | OUT-11-02 |
| FR-11-06 | Two Carbon Bank panelist personas (`cb_panelist_1`, `cb_panelist_2`) connect via their own least-privilege DB login roles (`pragmati_panelist_1`, `pragmati_panelist_2`) inheriting from `pragmati_panelist`. Each is tenant-bound via `panelists` on `current_user`, gated to `/interviews*` in HTTP, and sees zero raw candidate PII columns. | OUT-11-03 |
| FR-11-07 | Assigned panelists submit a lightweight plain-HTML scorecard (3 ratings `1..5`, `recommendation`, optional `comment` ≤ 500 chars; one submission per panelist per interview, immutable after submit). PostgreSQL RLS refuses a panelist from reading any peer's scorecard on that interview until their own scorecard is submitted. | OUT-11-03 |
| FR-11-08 | Recruiters and HR execs in the owning pod see submission progress ("X of Y submitted") and submitted scorecards, and cannot submit or alter scorecards themselves. | OUT-11-03 |
| FR-11-09 | Through the existing Row 09 guest review link (`/guest/items/{ref}`), a guest reviewer views offered/scheduled/past slots in their chosen timezone, picks an offered slot, requests a reschedule, and submits structured client feedback (same rubric + optional `comment` ≤ 500 chars). Zero raw candidate PII is exposed; `pragmati_guest` never has `SELECT` on `comment`. | OUT-11-04 |
| FR-11-10 | Client interview feedback is pod-private (tenant + pod RLS): visible to the owning pod only, invisible to other pods and non-owning tenants; pod-less personas (Delivery lead) get `403` on every interview write route. | OUT-11-04 |
| FR-11-11 | Candidate erasure (`app/core/erasure.py`, `pragmati_eraser`) removes all interview rows, slots, panelist bookings, scorecards and client feedback for an erased candidate; `tests/pii_scan.py` scans `interview_scorecards.comment` and `interview_client_feedback.comment`; every new event is allowlisted and PII-free. | OUT-11-05 |
| FR-11-12 | Zero client names or system names in `app/core/`; tenant differences live in `app/config/tenants.py` (`interview_ui`). Migration `024_interviews.sql` adds the schema; `README.md` includes the vendored htmx-4.0.2 SHA-256 checksum so `test_foundation_web.py` passes on this branch. | OUT-11-05 |

## Data

### Extension and DB roles (`app/db/migrate.py`, `app/settings.py`)
- **`prepare_schema(conn)`** (runs as superuser before `apply_migrations`): `create extension if not exists btree_gist schema public;` (creates operator classes/functions only, no tables/views; safe for `--reset` and `MIGRATIONS_MAX`).
- **`ensure_roles(conn)`** adds three roles (`NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE INHERIT`):
  - `pragmati_panelist` (`NOLOGIN` group role; granted `USAGE` on schema `public`)
  - `pragmati_panelist_1` (`LOGIN`, `PANELIST_1_DB_PASSWORD`, member of `pragmati_panelist`)
  - `pragmati_panelist_2` (`LOGIN`, `PANELIST_2_DB_PASSWORD`, member of `pragmati_panelist`)
- Defaults added to `.env.example`, `docker-compose.yml` (`panelist_1_dev_only`, `panelist_2_dev_only`), and required vars added to `.env.prod.example` and `docker-compose.prod.yml`.

### Migration `db/migrations/024_interviews.sql`
First adds `alter table shortlist_items add constraint shortlist_items_id_tenant_pod unique (id, tenant_id, pod_id);` so `interviews` can hold a composite FK to `shortlist_items`.

1. **`panelists`** (reference table, no tenant PII, no RLS — mirrors `approval_steps`):
   - `tenant_id text not null references tenants (id)`
   - `panelist_key text not null check (panelist_key ~ '^[a-z0-9_]{1,32}$')`
   - `db_role text not null unique`
   - `display_label text not null check (char_length(display_label) between 1 and 60)`
   - `primary key (tenant_id, panelist_key)`
   - Seeded rows: `('carbon_bank', 'panelist_1', 'pragmati_panelist_1', 'Branch interviewer')`, `('carbon_bank', 'panelist_2', 'pragmati_panelist_2', 'Technical interviewer')`.

2. **`interviews`** (pod-private, `ENABLE` + `FORCE ROW LEVEL SECURITY`):
   - `id uuid primary key default gen_random_uuid()`
   - `tenant_id text not null references tenants (id)`
   - `pod_id text not null` — composite FK `(tenant_id, pod_id) references pods (tenant_id, pod_id)`
   - `candidate_id uuid not null references candidates (id)`
   - `shortlist_item_id uuid` — composite FK `(shortlist_item_id, tenant_id, pod_id) references shortlist_items (id, tenant_id, pod_id)`
   - `requisition_id uuid` — composite FK `(requisition_id, tenant_id, pod_id) references requisitions (id, tenant_id, pod_id)`
   - `title text not null check (char_length(title) between 1 and 120)`
   - `status text not null default 'offered' check (status in ('offered', 'scheduled', 'reschedule_requested', 'completed', 'no_show', 'cancelled'))`
   - `scheduled_slot_id uuid` (FK to `interview_slots (id, interview_id)` added after `interview_slots`; `check ((status = 'scheduled') = (scheduled_slot_id is not null))`)
   - `default_timezone text not null default 'Asia/Ho_Chi_Minh' check (char_length(default_timezone) between 1 and 64)`
   - `created_at timestamptz not null default now()`, `updated_at timestamptz not null default now()`
   - `unique (id, tenant_id, pod_id)`

3. **`interview_panelists`** (pod-private, `FORCE RLS`):
   - `id uuid primary key default gen_random_uuid()`, `tenant_id`, `pod_id`, `interview_id uuid not null`, `panelist_key text not null`, `assigned_at timestamptz not null default now()`
   - FKs to `pods`, `interviews (id, tenant_id, pod_id)`, `panelists (tenant_id, panelist_key)`
   - `unique (interview_id, panelist_key)`

4. **`interview_slots`** (pod-private, `FORCE RLS`):
   - `id uuid primary key default gen_random_uuid()`, `tenant_id`, `pod_id`, `interview_id uuid not null`
   - `starts_at timestamptz not null`, `ends_at timestamptz not null` (`check (ends_at > starts_at and ends_at - starts_at <= interval '8 hours')`)
   - `status text not null default 'offered' check (status in ('offered', 'scheduled', 'superseded', 'rescheduled', 'no_show', 'cancelled', 'completed'))`
   - `reason_code text check (reason_code is null or reason_code in ('candidate_no_show', 'panelist_no_show', 'panelist_cancelled', 'client_rescheduled', 'candidate_rescheduled', 'recruiter_rescheduled', 'other'))`
   - `offered_by_role text not null default ''`, `decided_by_role text`, `decided_at timestamptz`, `created_at timestamptz not null default now()`
   - `unique (id, interview_id)`
   - Partial unique index `interview_slots_one_scheduled on interview_slots (interview_id) where status = 'scheduled'`
   - `BEFORE UPDATE` trigger `interview_slots_protect_history`: refuses modifying `starts_at` or `ends_at`, and refuses changing a slot whose `old.status` is already terminal (`superseded`, `rescheduled`, `no_show`, `cancelled`, `completed`).

5. **`panelist_bookings`** (pod-private, `FORCE RLS`):
   - `id uuid primary key default gen_random_uuid()`, `tenant_id`, `pod_id`, `interview_id uuid not null`, `slot_id uuid not null`, `panelist_key text not null`
   - `during tstzrange not null`, `active boolean not null default true`, `created_at timestamptz not null default now()`, `released_at timestamptz`
   - `constraint panelist_bookings_no_overlap exclude using gist (tenant_id with =, panelist_key with =, during with &&) where (active)`
   - Maintained by `AFTER INSERT OR UPDATE OF status ON interview_slots` trigger `sync_panelist_bookings` (`SECURITY DEFINER`, `set search_path = public, pg_temp`):
     - When `new.status = 'scheduled'`: inserts one `active = true` row into `panelist_bookings` per row in `interview_panelists` for `new.interview_id` with `during = tstzrange(new.starts_at, new.ends_at, '[)')`. Any overlap raises SQLSTATE `23P01` (`ExclusionViolation`).
     - When `old.status = 'scheduled'` and `new.status <> 'scheduled'`: updates `panelist_bookings` for `slot_id = new.id` setting `active = false, released_at = now()`.

6. **`interview_scorecards`** (pod-private, `FORCE RLS`):
   - `id uuid primary key default gen_random_uuid()`, `tenant_id`, `pod_id`, `interview_id uuid not null`, `panelist_key text not null`
   - `role_fit smallint not null check (role_fit between 1 and 5)`
   - `problem_solving smallint not null check (problem_solving between 1 and 5)`
   - `communication smallint not null check (communication between 1 and 5)`
   - `recommendation text not null check (recommendation in ('strong_yes', 'yes', 'no', 'strong_no'))`
   - `comment text check (char_length(comment) <= 500)`
   - `submitted_by text not null default ''`, `submitted_at timestamptz not null default clock_timestamp()`
   - FKs to `pods`, `interviews (id, tenant_id, pod_id)`, `interview_panelists (interview_id, panelist_key)`
   - `unique (interview_id, panelist_key)`
   - `BEFORE INSERT` trigger stamps `new.submitted_by := current_user; new.submitted_at := clock_timestamp();`.

7. **`interview_client_feedback`** (pod-private, `FORCE RLS`):
   - `id uuid primary key default gen_random_uuid()`, `tenant_id`, `pod_id`, `interview_id uuid not null`, `link_id uuid not null references guest_links (id)`
   - `role_fit`, `problem_solving`, `communication` (`smallint not null check (... between 1 and 5)`)
   - `recommendation text not null check (recommendation in ('strong_yes', 'yes', 'no', 'strong_no'))`
   - `comment text check (char_length(comment) <= 500)`
   - `submitted_at timestamptz not null default clock_timestamp()`
   - Index `interview_client_feedback_latest on interview_client_feedback (interview_id, link_id, submitted_at)`.

### RLS policies & helper functions (all include `tenant_id = nullif(current_setting('app.tenant_id', true), '')`)
- **Permissive `tenant_and_pod`** on all 6 tenant tables (`interviews`, `interview_panelists`, `interview_slots`, `panelist_bookings`, `interview_scorecards`, `interview_client_feedback`).
- **SECURITY DEFINER helpers** (owned by `pragmati_owner`, `set search_path = public, pg_temp`; `FORCE RLS` still filters by `tenant_and_pod`):
  - `panelist_assigned_interviews(p_tenant_id text, p_db_role text) returns setof uuid` — returns `ip.interview_id` where `panelists.db_role = p_db_role` and `ip.tenant_id = p_tenant_id`. Prevents recursion on `interview_panelists` and scopes `pragmati_panelist` reads.
  - `panelist_has_submitted(p_interview_id uuid, p_tenant_id text, p_db_role text) returns boolean` — returns true iff `p_db_role` has a row in `interview_scorecards` for `p_interview_id` in `p_tenant_id`. Prevents recursion on `interview_scorecards`!
- **`pragmati_panelist` restrictive policies:**
  - `interviews`, `interview_panelists`, `interview_slots`: `for all to pragmati_panelist`: `tenant_id` matches `panelists` for `current_user` AND `interview_id` (or `id`) `in (select panelist_assigned_interviews(tenant_id, current_user))`.
  - `interview_scorecards` (`FOR SELECT TO pragmati_panelist`): own tenant + assigned interview AND (`own panelist_key via panelists.db_role = current_user` OR `panelist_has_submitted(interview_id, tenant_id, current_user)`).
  - `interview_scorecards` (`FOR INSERT TO pragmati_panelist`): own tenant + `panelist_key` matches `panelists.db_role = current_user` + assigned interview.
  - `candidates` (`FOR SELECT TO pragmati_panelist`): `id in (select i.candidate_id from interviews i)` (which already enforces `panelist_assigned_interviews` and `tenant_and_tier` still hides `exec_band_L9`).
  - `events` (`FOR ALL TO pragmati_panelist`): own tenant via `panelists` on `current_user` AND `event_name like 'interview\_%'`.
- **`pragmati_guest` restrictive policies:**
  - `interviews`: `shortlist_item_id is not null and shortlist_item_id in (select si.id from shortlist_items si)` (which already enforces active items of `app.guest_link_id`).
  - `interview_slots`: `interview_id in (select i.id from interviews i)`.
  - `interview_client_feedback`: `link_id = nullif(current_setting('app.guest_link_id', true), '')::uuid and interview_id in (select i.id from interviews i)`.
- **`pragmati_eraser` permissive `eraser_tenant` policies & grants:**
  - `eraser_tenant` on all 6 new tables; `SELECT, DELETE` on `interview_client_feedback`, `interview_scorecards`, `panelist_bookings`, `interview_slots`, `interview_panelists`, `interviews`; `UPDATE (updated_at)` on `interviews` (for `FOR UPDATE` locking at rank 12).
- **Grants summary:**
  - `pragmati_app`: `SELECT` on `panelists`, `panelist_bookings`, `interview_scorecards`, `interview_client_feedback`; `SELECT, INSERT` on `interview_panelists`; `SELECT, INSERT, UPDATE (status, scheduled_slot_id, updated_at)` on `interviews`; `SELECT, INSERT, UPDATE (status, reason_code, decided_by_role, decided_at)` on `interview_slots`. Zero `DELETE` grants.
  - `pragmati_panelist`: `SELECT` on `panelists`, `interviews`, `interview_panelists`, `interview_slots`, `interview_scorecards`; `SELECT (id, seniority, skills)` on `candidates` (zero raw PII columns); `INSERT` on `interview_scorecards`; `SELECT, INSERT` on `events`. Zero `UPDATE`/`DELETE` grants.
  - `pragmati_guest`: `SELECT` + `UPDATE (status, scheduled_slot_id, updated_at)` on `interviews`; `SELECT` + `UPDATE (status, reason_code, decided_by_role, decided_at)` on `interview_slots`; `INSERT` + `SELECT (id, tenant_id, pod_id, interview_id, link_id, role_fit, problem_solving, communication, recommendation, submitted_at)` on `interview_client_feedback` (**no `SELECT` on `comment`**).

### Lock order (`app/core/locks.py`)
Add `"interview": 12` to `RANKS` (after `"screening run": 11`) and `interview_id: str | None = None` to `lock_for_update` (and add `interviews` to `LOCKED_TABLES` in `tests/test_lock_order.py`).
- Recruiter create interview: `shortlist` (1) → `candidate` (5) → insert `interviews`.
- Recruiter slot pick/reschedule/status: `interview` (12).
- Guest pick/reschedule/feedback: `guest link` (2) → `interview` (12).
- Panelist submit scorecard: `interview` (12).
- Erasure: `shortlist` (1) → `guest link` (2) → `import row` (4) → `candidate` (5) → `hire` (6) → `screening result` (8) → `interview` (12).

## Flows

### Flow 1: Carbon Bank panel scheduling + double-booking guard
1. Recruiter (`cb_recruiter`) opens `/interviews` (or candidate page) and submits `POST /interviews` with candidate, title, and panelists (`panelist_1`, `panelist_2`).
2. Recruiter offers 2+ slots via `POST /interviews/{id}/slots` (entered in ICT, stored in UTC `timestamptz`). No panelist is booked yet (`status = 'offered'`).
3. Recruiter picks Slot 1 (`POST /interviews/{id}/slots/{slot_id}/pick`) once candidate confirms: locks `interview` (12), marks Slot 1 `scheduled`, marks remaining `offered` slots `superseded`, sets `interviews.status = 'scheduled', scheduled_slot_id = slot_id`. Trigger inserts active `panelist_bookings` for `panelist_1` and `panelist_2`. Emits `interview_slot_picked`.
4. **Failure path (overlap / race):** Another interview assigning `panelist_1` tries to pick an overlapping UTC slot (sequentially or concurrently). `panelist_bookings_no_overlap` raises `ExclusionViolation` (`23P01`); the transaction rolls back cleanly, `interview_slot_conflict` is emitted in a clean write, and HTTP answers `409` with `"Panelist already booked during that time."`.

### Flow 2: Reschedule & no-show history
1. On a `scheduled` interview, recruiter submits `POST /interviews/{id}/reschedule` (with `reason_code`, e.g. `panelist_cancelled`) or `POST /interviews/{id}/status` (`status = 'no_show'`, `reason_code = 'candidate_no_show'`).
2. Locks `interview` (12); transitions active slot to `rescheduled` or `no_show` with `reason_code` and `decided_at`; trigger sets `panelist_bookings.active = false, released_at = now()`; updates `interviews.status` (`offered` if another offered slot exists, else `reschedule_requested` for reschedule; or `no_show` / `cancelled` / `completed`) and sets `scheduled_slot_id = null`.
3. Recruiter offers a new slot and picks it: prior slot rows stay visible in the History list; the previously occupied panelist window is now bookable again.

### Flow 3: Blind scorecards (DB-enforced)
1. `cb_panelist_1` signs in → redirected/navigated to `/interviews` (other internal routes → `403`).
2. Opens `/interviews/{id}` before submitting: sees interview title, non-PII candidate skills/seniority, slot schedule, scorecard form, and `"Submit your scorecard to view the rest of the panel."` Even if `cb_panelist_2` already submitted, `SELECT * FROM interview_scorecards` as `pragmati_panelist_1` returns 0 rows.
3. `cb_panelist_1` submits `POST /interviews/{id}/scorecards` (`role_fit`, `problem_solving`, `communication`, `recommendation`, optional `comment`). Insert succeeds; page reloads (`303`) and now displays both Panelist 1's and Panelist 2's scorecards.
4. **Failure path:** duplicate submission → `409` (`"You already submitted a scorecard for this interview."`); unassigned panelist → `404`; recruiter trying to POST scorecard → `403`; invalid score/recommendation or comment > 500 chars → `422`.

### Flow 4: Silico guest-link 3-party timezone scheduling & pod-private feedback
1. Silico Pod A creates a shortlist, adds candidate, creates a guest link, and creates an interview linked to that `shortlist_item_id`, offering slots in ICT (`Asia/Ho_Chi_Minh`).
2. Client opens `/g/{token}` → `/guest` → `/guest/items/{ref}?tz=America/New_York`. Offered slots display in `America/New_York` (e.g. `EST`/`EDT`).
3. Client clicks "Pick this slot" (`POST /guest/items/{ref}/slots/{slot_id}/pick`): `_as_guest` verifies token/link (locks `guest link` rank 2) → locks `interview` (rank 12) → transitions slot to `scheduled`, emits `interview_slot_picked` (`actor = 'guest'`), returns `303 → /guest/items/{ref}?tz=America/New_York`.
4. Client can click "Request reschedule" (`POST /guest/items/{ref}/reschedule`, `reason_code = 'client_rescheduled'`) to free the slot and notify Pod A (`reschedule_requested`).
5. Client submits structured feedback (`POST /guest/items/{ref}/feedback`). `pragmati_guest` inserts into `interview_client_feedback` and emits `interview_client_feedback_submitted`. Client sees confirmation (ratings + recommendation + timestamp, never `comment` read back). Pod A reads full feedback (including `comment`) on `/interviews/{id}`; Pod B gets `404` / 0 rows.

## API contract

### Internal routes (persona cookie; Delivery lead gets `403` on all `POST`s via `needs_pod`)
| Method & Path | Who | Request | Responses |
| --- | --- | --- | --- |
| `GET /interviews` | recruiter, hr_exec, panelist | Query `?status=`, `?tz=` | `200` HTML list (`data-testid="interviews-list"`). Approver → `403`. |
| `POST /interviews` | recruiter, hr_exec | Form: `candidate_id`, `title`, `shortlist_item_id?`, `requisition_id?`, `panelist_keys[]?`, `default_timezone?` | `303 → /interviews/{id}`; `403` (panelist/delivery lead); `404` (hidden candidate/item); `422` (bad input). |
| `GET /interviews/{interview_id}` | recruiter, hr_exec, assigned panelist | Query `?tz=` | `200` HTML detail (`data-testid="interview-detail"`). Unassigned panelist / other pod → `404`. |
| `POST /interviews/{interview_id}/slots` | recruiter, hr_exec | Form: `starts_at`, `ends_at`, `timezone` (default `Asia/Ho_Chi_Minh`) | `303 → /interviews/{id}`; `403`; `404`; `422` (bad range/zone, > 8h, or interview closed). |
| `POST /interviews/{interview_id}/slots/{slot_id}/pick` | recruiter, hr_exec | Form: none | `303 → /interviews/{id}`; `409` (overlap / slot not offered); `403`; `404`. |
| `POST /interviews/{interview_id}/reschedule` | recruiter, hr_exec | Form: `reason_code` | `303 → /interviews/{id}`; `409` (not scheduled); `422` (bad reason); `403`; `404`. |
| `POST /interviews/{interview_id}/status` | recruiter, hr_exec | Form: `status` (`completed`\|`no_show`\|`cancelled`), `reason_code?` (required for `no_show`/`cancelled`) | `303 → /interviews/{id}`; `409` (invalid transition); `422`; `403`; `404`. |
| `POST /interviews/{interview_id}/scorecards` | assigned panelist only | Form: `role_fit`, `problem_solving`, `communication`, `recommendation`, `comment?` | `303 → /interviews/{id}`; `403` (non-panelist); `404` (unassigned); `409` (already submitted); `422` (bad rubric / >500 chars). |

### Guest routes (guest cookie only; `GUEST_HEADERS`; listed in `POD_FREE_WRITES` / `NOT_POD_ACTIONS`; no htmx)
| Method & Path | Request | Responses |
| --- | --- | --- |
| `GET /guest/items/{item_id}` (extended) | Query `?tz=` | `200` HTML masked CV + shortlist decision + interview slots (in `tz`) + client feedback form; `401`/`404`/`410`/`429`. |
| `POST /guest/items/{item_id}/slots/{slot_id}/pick` | Form: `tz?` | `303 → /guest/items/{item_id}?tz=...`; `409` (conflict/not offered); `401`/`404`/`410`/`429`. |
| `POST /guest/items/{item_id}/reschedule` | Form: `tz?` | `303 → /guest/items/{item_id}?tz=...`; `409` (not scheduled); `401`/`404`/`410`/`429`. |
| `POST /guest/items/{item_id}/feedback` | Form: `role_fit`, `problem_solving`, `communication`, `recommendation`, `comment?`, `tz?` | `303 → /guest/items/{item_id}?tz=...`; `422` (fixed guest error); `401`/`404`/`410`/`429`. |

### Events allowlist (`app/core/events.py`, all `interview_%`)
- `interview_created`: `interview_id` (uuid), `candidate_id` (uuid), `panelist_count` (`0..10`), `has_shortlist_item` (bool)
- `interview_slot_offered`: `interview_id` (uuid), `slot_id` (uuid), `duration_minutes` (`1..480`)
- `interview_slot_picked`: `interview_id` (uuid), `slot_id` (uuid), `actor` (`"recruiter" | "guest"`)
- `interview_slot_conflict`: `interview_id` (uuid), `slot_id` (uuid), `reason_code` (`"panelist_double_booked"`)
- `interview_rescheduled`: `interview_id` (uuid), `slot_id` (uuid), `reason_code` (slot reason), `actor` (`"recruiter" | "guest"`)
- `interview_status_changed`: `interview_id` (uuid), `slot_id` (uuid or omitted), `status` (`"completed" | "no_show" | "cancelled"`), `reason_code` (slot reason or omitted)
- `interview_scorecard_submitted`: `interview_id` (uuid), `scorecard_id` (uuid), `recommendation` (rubric code), `has_comment` (bool)
- `interview_client_feedback_submitted`: `interview_id` (uuid), `feedback_id` (uuid), `recommendation` (rubric code), `has_comment` (bool)

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input | now | Invalid IANA timezone, `ends_at <= starts_at`, duration > 8h, score outside `1..5`, unknown recommendation/reason code, or comment > 500 chars → `422` (fixed guest error page on guest routes; plain inline message internally); nothing written. |
| Duplicates | now | Submitting a second scorecard by the same panelist → `409` (`unique (interview_id, panelist_key)`). Picking an already-picked or superseded slot → `409`. Offering an identical duplicate slot is allowed only if distinct or ignored; picking one supersedes the remaining offered slots on that interview. |
| Two people at once | now | Two concurrent picks for the same panelist on overlapping UTC intervals → one commits, the other hits `panelist_bookings_no_overlap` (`23P01`) and returns `409`. Two concurrent picks on the same interview serialize on `lock_for_update(..., interview_id=...)` (rank 12): first wins, second sees slot is `superseded`/`scheduled` → `409`. Guest pick vs erasure serializes on `guest link` (rank 2) → `interview` (rank 12). |
| Failure and retry | now | All DB writes are atomic per request; `ExclusionViolation` rolls back the slot/interview changes and emits `interview_slot_conflict` in a separate clean write before returning `409`. No external network calls exist in Row 11. |
| Permissions | now | Approvers → `403` on `/interviews*`. Panelists → `403` on all non-`/interviews*` routes, `403` on scheduling writes, `404` on unassigned interviews, 0 peer scorecards in SQL before submitting own. Delivery lead → `403` on all interview `POST`s (`needs_pod`) and 0 rows in pod tables. Other pod → `404` / 0 rows. Revoked/expired guest link → `410` on all guest interview routes. |
| Money / time | now | All timestamps stored in UTC `timestamptz`; DST transitions (e.g. `America/New_York` EST/EDT, `Europe/Berlin` CET/CEST) handled accurately by `zoneinfo.ZoneInfo`; DB clock (`clock_timestamp()` / `now()`) stamps submission and decision times. Zero AI/paid calls. |

## Security
- **Tenant & pod isolation:** Every new tenant table has `tenant_id` FK to `tenants`, composite `(tenant_id, pod_id)` FK to `pods`, `ENABLE` + `FORCE ROW LEVEL SECURITY`, and `nullif(current_setting('app.tenant_id', true), '')` + `app.pod_id` policies. Registered in `test_tenant_guard.py`, `test_pod_guard.py`, `test_delivery_lead.py`.
- **Panelist least privilege:** `pragmati_panelist` login roles are tenant-bound by `panelists` on `current_user` (switching `app.tenant_id` returns 0 rows), cannot read any raw PII column (`full_name`, `email`, `phone`, `cv_text`, `national_id`), cannot see `exec_band_L9` candidates, and cannot read peer scorecards before submitting their own — verified directly in SQL (`test_panelist_role.py`).
- **Guest least privilege:** `pragmati_guest` gets zero new candidate columns and zero `SELECT` on `interview_client_feedback.comment`; all guest interview routes stay in `test_guest_role.py` and `test_cv_text_paths.py` (`NONE`, except `/guest/items/{item_id}` which stays `MASKED`).
- **PII & erasure:** Free-text `comment` columns exist only on `interview_scorecards` and `interview_client_feedback`, never in `events` or logs. `app/core/erasure.py` locks `interviews` (rank 12) and deletes all 6 interview tables' rows for erased candidates; `tests/pii_scan.py` scans both `comment` columns and all new `events`.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-11-01 | `cb_recruiter` creates an interview with `panelist_1` and `panelist_2` and offers 2 slots; interview status is `offered` and 0 rows exist in `panelist_bookings` until a slot is picked. | FR-11-01, FR-11-02 |
| AC-11-02 | Picking an offered slot schedules the interview, supersedes the other offered slot, and inserts active `panelist_bookings`; a second overlapping booking for `panelist_1` (both sequential and under 2-thread concurrency) returns `409`, leaves 0 overlapping active bookings in Postgres, and emits `interview_slot_conflict`. | FR-11-03 |
| AC-11-03 | Rescheduling a scheduled slot and marking a later slot `no_show` each record `reason_code`, release `panelist_bookings`, allow re-booking the freed window, and preserve all prior slot rows in history; `UPDATE` of `starts_at`/`ends_at` or terminal slot status is refused by DB trigger. | FR-11-04 |
| AC-11-04 | Slots offered in `Asia/Ho_Chi_Minh` are stored as exact UTC `timestamptz` in Postgres and render accurately in `America/New_York` and `Europe/Berlin` (including DST dates) on both internal and guest views. | FR-11-05 |
| AC-11-05 | `pragmati_panelist_1` and `pragmati_panelist_2` exist, inherit `pragmati_panelist`, have exact catalog grants with 0 `RAW_NAME` columns, return 0 rows if `app.tenant_id` is switched to `silico`, and get `403` on non-`/interviews*` HTTP routes. | FR-11-06 |
| AC-11-06 | With `cb_panelist_2` already submitted, direct SQL as `pragmati_panelist_1` AND `GET /interviews/{id}` return 0 peer scorecards; after `cb_panelist_1` submits `POST /interviews/{id}/scorecards`, both direct SQL and HTTP return both scorecards; duplicate submit returns `409`; `cb_recruiter` sees both submitted scorecards and gets `403` on `POST .../scorecards`. | FR-11-07, FR-11-08 |
| AC-11-07 | Silico guest opens `/guest/items/{ref}?tz=America/New_York`, picks an offered slot, requests a reschedule, and submits structured client feedback; `pragmati_guest` catalog scan shows 0 `RAW_NAME` columns (including `comment`) and guest crawl shows 0 raw candidate PII. | FR-11-09 |
| AC-11-08 | Silico Pod A reads the client feedback (including comment) on `/interviews/{id}`; Silico Pod B gets `404` and 0 SQL rows; `silico_delivery_lead` gets `403` on every interview `POST` route and 0 rows in all 6 interview tables. | FR-11-10 |
| AC-11-09 | Erasing an unhired candidate removes all rows for that candidate from all 6 interview tables (leaving 0 leftover comment text in `pii_scan.py`) while keeping `interview_%` events intact; `test_zz_no_pii_in_events.py`, `test_lock_order.py`, `test_no_core_branching.py`, `test_cv_text_paths.py`, `test_tenant_guard.py`, `test_pod_guard.py`, `test_guest_role.py`, `test_approver_role.py`, `test_eraser_role.py`, and `test_foundation_web.py` all pass. | FR-11-11, FR-11-12 |
| AC-11-10 | `scripts/proof_11.sh` proves AC-11-01..AC-11-09 against the live stack with 0 FAIL, all existing `proof_00`..`proof_16` remain 0 FAIL, and `docs/guide/HOW-TO.md` documents Row 11's flows. | FR-11-11, FR-11-12 |
