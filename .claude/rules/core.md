---
paths:
  - "app/core/**"
  - "app/adapters/**"
  - "app/ports/**"
  - "app/config/**"
  - "app/sims/**"
  - "app/worker.py"
---

# Core, adapters, worker

## Lock order
- **One lock order for rows: requisition row → offer row → shortlist row → guest link row → outbox row → job posting row → import job row → import row → candidate row → hire row → submittals → screening result → scoring reservation → scoring ledger → screening run → interview row.** A transaction takes only the rows it needs, in that order, and never goes back to an earlier one. Concurrent slot picks additionally take per-panelist transaction advisory locks in sorted `panelist_key` order (`lock_interview_panelists`) after locking the interview row.
- Requisition, shortlist, guest link, import, candidate and hire rows are locked **only** through `app/core/locks.py` `lock_for_update`. The outbox row (rank 4), the import job row (6: `import.parse` and erasure, FIX-09), submittals (rank 10), the screening result (11, the worker's claim), scoring reservations (12), the scoring ledger row (13) and the screening run row (14, `finish_run_if_done`) report through `note_locks` right before the statement that locks them. The worker's screening path takes no import, candidate or hire lock; starting a run (`start_run`) and adding a note lock their candidates first (FIX-14: an erasure in flight commits before they write, and an erased one is left out). At runtime `LockOrderViolation` is raised before a backwards lock, unless that exact row is already held.
- `tests/test_lock_order.py` fails on any other row lock on `candidates`, `hires` or `import_rows`, on an outbox `FOR UPDATE` in a function that doesn't call `note_locks`, and on a link-then-shortlist path. A guest request locks only its own link row. Retry locks its outbox row whatever its status. Inserting an outbox row locks none. Paths and reasoning: the `locks.py` docstring.
- **Plain UPDATEs are not tracked** (KL-03-02): an UPDATE on `candidates`, `hires` or `import_rows` happens only after `lock_for_update` in the same transaction.
- Known limit KL-03-01: the worker holds the candidate and hire locks during the placement send (up to the 2 s timeout). Later: hold only the outbox row during HTTP. Same known limit KL-13-01 for `postings.run_publish` / `run_remove` (holds outbox + `job_postings` locks up to 3 s during board HTTP call).
- Erasure (`app/core/erasure.py`) locks offers (1) → shortlists (2) → their guest links (3) → import jobs `running` over 15 minutes (6, `note_locks`; FIX-09: cancelled if the erasure goes ahead) → import rows (7) → candidate (8) → hires (9) → screening results (11, `note_locks`) → screening runs that list the candidate (14, `note_locks`, FIX-09) → interviews (15); a guest decision and an erasure queue up on the link row. It finds its rows again under the candidate lock and reruns if they changed (3 tries, then `Busy` → `409 busy`, never 500). A path that waited on a candidate lock treats `None` as gone (erased) and never writes on it.
- A row inserted with a foreign key takes a key-share lock on the parent: count it in the order. A path that inserts a row pointing at a requisition locks the requisition first (`offers.create`, `interviews.create_interview`, `screening.start_run`; FIX-21).
- A new race test must show the wait (`pg_blocking_pids`), like `tests/test_placement_lock.py` `test_race_*`.
- Timestamps that order events under a row lock (`decided_at`, `revoked_at`) use `clock_timestamp()` after the lock, never `now()`.

## Outbox and worker
- Every outbox row has a unique idempotency key; the worker is safe to run twice.
- 3 attempts in total: fail → wait 1 s → fail → wait 2 s → fail → `dead` (`MAX_ATTEMPTS = 3`). The claim is a lease; the try is counted in its own committed statement just before the handler, so a lock miss or a lock wait over 2 s leaves the row `pending` with `attempts` unchanged.
- `Delivery.retryable` is set by the outbound adapter on every Delivery (no default; a test fails on a missing one). Timeout, unreachable, `5xx` and `429` are retryable; any other `4xx` is permanent: `dead` at once (hire `failed`; webhook raises `webhook_alert`). A `423` is a hold: the row parks as `held` with `next_try_at = now() + HELD_RETRY_SECONDS` (env, default 2 s), never counts a try, and is sent within 5 s after the lock lifts.
- The worker passes `outbox_id=` to a handler's `run_job` / `on_dead` only if the method has that parameter. A handler looks its row up by that id, never by its payload.
- The outbox stores only ids (`hire_id`); the core reads the hire fresh at send time and passes it to the adapter. Outbound adapters never receive a DB connection (`tests/test_adapters_no_db.py`).

## Hires and placements
- `hire_handoff` in `tenants.py` means "this tenant's hand-off adapters exist". Silico placements use the same hires core, outbox and `HiringEventsPort`; there is no separate placement path.
- Carbon Bank national ID (`PeopleCoreDirectory`): exactly 12 digits; reject malformed, a duplicate in the PeopleCore simulator, or a duplicate of a hire `pending` or `held` in our outbox; missing ID or branch → `national_id_missing` / `branch_code_missing`; the branch code must be in the seeded list. Validate at once, even during the payroll lock (reads still work), and re-validate just before sending. A rejected hire never reaches the outbox.
- Payroll lock: the 23rd of each month, 48 h from 00:00 ICT (ASSUMPTION), with a simulator toggle that overrides it. Locked → `423` to hand-off writes → hire `held`, not failed.
- The request to the PeopleCore simulator legitimately carries name and national ID; it is excluded from the PII scan, and a test checks those values appear only there.
- One in-progress hire per candidate (`HIRE_IN_PROGRESS`: `accepted`, `rejected`, `queued`, `held`, `failed`); `sent` and `cancelled` don't block. A corrected offer updates the existing hire through Confirm. Retry (`failed` → `queued`, attempts reset, `hire_retried`) and Cancel (from `accepted`, `rejected`, `failed`; `hire_cancelled`) are one conditional `update … where status = any(…)` each, `409` if the status moved. A `queued` or `held` hire says "Sent to {system}, contact HR to reverse".
- Hires are pod-private. Blocked by another pod's in-progress hire, a pod sees only "In progress in another pod".
- **Multi-pod lock:** confirming a placement withdraws the candidate's active submittals in every other pod in the same transaction (`submittal_withdrawn` each; `submittal_collision_blocked` on a later try) and sets `candidates.availability = 'placed'`. The block holds while `placed`; a verified roll-off (→ `available`) or a Cancel lifts it. Runs only when the tenant's `placement_locks_candidate` is `True` (passed in by the web layer).

## Bench ERP (signed events)
- Outbound headers: `X-Pragmati-Timestamp` (unix seconds); `X-Pragmati-Signature` = `sha256=` + hex(HMAC-SHA256(secret, f"{timestamp}.{idempotency_key}.{raw_body}")); `Idempotency-Key` = the outbox row's key (`handoff:<hire_id>:<round>`). The simulator answers a mismatch (including a changed key) with `401 bad_signature`, rejects over 300 s skew and ignores repeated keys. Log `latency_ms` per attempt; after the last failure `dead` + `webhook_alert`.
- Inbound roll-off `engineer.rolled_off` (same scheme; key = the ERP's event id) to `POST /v1/erp/events`: verify, reply `202` in under 500 ms, then in the background set `availability = 'available'` with a release date; the engineer shows in cross-pod search at once.
- A known event id: `202 duplicate` while its outbox row is pending, running or done; if `dead`, the same body resets that row (`outbox.reset`, `rolloff_requeued`, `202 requeued`); a different body is `409 event_mismatch`.

## Import and dedupe
- `POST /v1/candidates/import` returns `202` with `job_id` at once (repeat `Idempotency-Key` → same job) and never parses inline; the worker parses. A row missing a name and both email and phone goes to `needs_review`; the batch continues. A 60-row file imports without errors.
- **Dedupe:** same person if normalized email **or** normalized phone matches, within the tenant, against every email and phone ever seen for a candidate. Email: lower-case and trim; text not shaped like an email (`N/A`, `-`, `none`) is no email, never a match (FIX-17). VN phones to E.164 (`0xxxxxxxxx` → `+84xxxxxxxxx`; 11-digit landlines starting `02` → `+842…`); `+` with a country code (8–15 digits, not starting 0) as given. An unreadable phone is never guessed: the fix form refuses it ("Phone not recognised: check the number"); an import keeps it as given (B-07). Never match on names. Contacts pointing to two candidates → `matches_two_candidates`. A contact replaces the displayed one only if new to that candidate; name, skills and CV text overwrite whenever present. ASSUMPTION.
- Imported candidates get `consent_at` NULL and `consent_source = 'board_export_unverified'` ("Consent not verified"). `import_rows` keeps the raw row.
- A row matching a candidate the uploader can't see (e.g. `exec_band_L9`, current or old contact) is never merged: `needs_review` `restricted_match`, HR-only; the uploader sees only "N rows held for HR review". A row matching a restricted candidate and anyone else is `restricted_match` whoever uploads or fixes it (B-35). Who may see restricted candidates: `pool.sees_restricted`.
- Fixing a needs-review row runs in the worker: the request saves `import_rows.edited` (`raw` never changes), moves `needs_review` → `fix_queued` in one conditional update and enqueues `import.fix_row`; the worker runs `pool.import_row(fix_of=row_id)` as `system`. The poll reads only `import_row_status`. Only the uploading pod can change, fix or see a job's review rows.

## Scoring and spend
- Only `mask(purpose="model")` text goes into a scoring request; the band is computed in `app/core/screening.py`, never taken from the model.
- Every live call is preceded by `spend.reserve()` on the worst case of the exact bytes sent; no reservation, no call (`cap_reached`). The reservation is released in a `finally` unless it was settled; a billed answer is settled, even a malformed one.
- No transaction is open and no row lock is held during a model call: reserve and settle are separate short transactions.
- `spend` functions never commit and always close a reservation through a conditional update on its status. Within one transaction: the result row, then the reservation, then the ledger row (ranks 11–13). Money is `Decimal`/`numeric`, rounded up, never float (events carry USD as a number).

## Telemetry
- Every user action and worker step writes one `events` row (`event_name`, `ui_trigger`, `tenant_context`, `properties`, `ts`). `emit()` enforces an allowlist per event name in `app/core/events.py` (UUID ids, bounded counts, `latency_ms`, `duration_sec`, codes from fixed lists); a new event extends it there. A test searches events and stored payloads for every seeded name, email, phone (3 forms) and national ID.
- Messages in `app/core/` are templates with a `{system}` slot filled from `handoff_system_name` / `held_message` in `tenants.py`.

## Testing UI-only changes (CSS, templates, copy)
- While iterating: run only the tests for the templates and pages you touched, plus the one or two proofs that read those pages. No full suite, no full proofs.
- The full suite and all proofs run once, right before the merge. They also run whenever a change touches Python logic, migrations, RLS or grants, masking, erasure, locks or events.
- PROOF-08's timing check (p95 about 51 ms against 50, B-41) is a known flake: if it fails alone and passes on a rerun, note it and move on.
