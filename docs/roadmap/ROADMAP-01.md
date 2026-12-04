# ROADMAP-01: Clinic-ready prototype (three flows + event console)

**Status:** Active  <!-- Draft → Active → Done -->
**Window:** Thu Dec 3, 21:30 → Fri Dec 4, 23:00 ICT (clinic Sat Dec 5; final code Sun Dec 6, 23:59 ICT) ·
**Sources:** `CLAUDE.md` (rows table, Architecture, Rules win), `docs/build-plan.md` (schedule, "Done when"), `docs/handout.html` (flow ids)
**Mode:** fast lane is on (INTENT + SPEC in one STOP; PLAN and PROOF keep their own).

Row IDs 01–03 match build-plan flows #1–#3. The feature number = the row ID (`INTENT-01` is the shared pool).

## Rows, in build order
| Order | Row | What | Size | Serves | Needs | Done when | Slot | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 00 | **Foundation**: Compose (app, worker, db) on the pinned stack; schema; non-owner app role + `FORCE ROW LEVEL SECURITY`; dev-JWT picker (CB recruiter / Pod A / B / C) + `SET LOCAL` middleware, fail closed (`401`, zero rows); `events` table + emit helper; the five ports (interfaces only; adapters are built in the row that first uses them), `app/config/tenants.py`, `test_no_core_branching.py`; seed + board fixtures | feature (access + data model) | all rows; pod-note privacy | nothing | `docker compose up` loads the seed; switching Pod A → Pod B hides Pod A's confidential note; no tenant context → `401` | Thu 21:30–00:30 | done |
| 2 | 04 | **Event console + README**: side panel on every page, htmx polls `GET /events/recent` every 2 s and shows the JSON; README with how to run it | small feature (one card, `C-04-001`) | Artifact 12 | 00 (`events` table + emit helper) | An emitted event shows in the panel within 2 s on every page; `properties` holds IDs and counts only; a stranger can start the app from the README | right after 00 | done |
| 3 | 01 | **Shared pool**: `POST /v1/candidates/import` (`Idempotency-Key`) → 202 + `job_id`; outbox + worker loop (`FOR UPDATE SKIP LOCKED`, built here and reused by 02 and 03); unified import adapter with ITviec / TopDev / LinkedIn parsers; dedupe on normalized email or phone (`email_norm` / `phone_norm`); raw rows kept in `import_rows` for review; bad rows → `needs_review`; cross-pod search; profile; pod-private notes; `exec_band_L9` hidden from non-`hr_exec`; "contacted this week" flag | feature | CB-F3, SI-F3 · Flow #1 · clinic tasks 1 and 3 (search) | 00; 04 to see its events | All three exports import; duplicates merge; the 2 malformed rows wait in review; a 60-row file imports without error; a repeat key returns the same `job_id`; one search returns candidates from every pod; notes stay private | Fri 08:00–13:00 | done (PROOF approved Dec 4; 17 browser checks open, see PLAN-01) |
| 4 | 02 | **Payroll-safe hand-off**: accept offer → `AutoApprove` stub → `PeopleCoreDirectory` validates straight away, even during the lock (CCCD 12 digits, not in PeopleCore, not in our own `pending`/`held` outbox; branch code) → outbox → `PeopleCoreHandoff` → PeopleCore/VN-PaySync simulator; lock window (23rd, 48 h) + override toggle → `423` on writes → `held` → re-validate, then send when the lock lifts | feature | CB-F9 · Flow #2 · clinic task 2 | 00, 01 (worker loop) | A valid hire syncs; with the lock on it waits as `held`, then is released; the bad ID never leaves the ATS; a second hire with a held hire's ID is rejected | Fri 14:00–16:30 | done (PROOF approved Dec 4; 4 browser checks open, H-02-008-2 to 008-5, see PLAN-02) |
| 5 | 03 | **Bench ERP both ways**: roll-off in (signed `engineer.rolled_off` → `POST /v1/erp/events` → `202` in < 500 ms, then `available` + release date in the background); placement confirm → withdraw other pods' submittals in the same transaction → `BenchErpEvents` signed webhook out (timestamp, HMAC, idempotency key); retries 1/2/4 s → `dead` + `webhook_alert`; "fail next 3 calls" toggle | feature | SI-F2, SI-F9, SI-F6 · Flow #3 · clinic task 3 (the answer) | 00, 01 (worker loop, search) | The rolled-off Senior Go engineer shows "available" in search straight away; the webhook arrives with a valid signature and logged `latency_ms` under 500; three failures retry, then alert; the collision engineer is withdrawn from the other pod and a re-submit is blocked | Fri 16:30–19:00 | done (PROOF approved Dec 4; no browser checks open; AC-03-17 cold run from a fresh clone by Hoang pending before Sun Dec 6 23:59, OPEN-03-1 in PLAN-03) |

<!-- Row status: todo → building → done (done = its PROOF approved) -->

## Notes
- 00 is the hard gate. 01 must come before 02 and 03 because it builds the worker loop they reuse.
- 04 is built second, not in build-plan's Fri 20:00 slot, so every later row shows its events while it's built. Each
  feature row wires its own events and adds its mocks to `README.md`. Fri 20:00–22:00 becomes slack: catching up, a
  README pass, and checking that every event in CLAUDE.md fires.
- **For SPEC-02 (decided Dec 3):** outbox stores only `hire_id`; the adapter reads `hires` at send time. The PeopleCore
  request may carry name + national ID and is excluded from the PII scan; a test proves those values appear only in that
  request (never in events, logs or the outbox). The Bench ERP webhook (row 03) stays in the scan, IDs only.
- **Cuttable cards:** the cards for cut list items 2 and 3 sit in `PLAN-01` and `PLAN-03`. "Roll-off in" came off the cut
  list on Dec 4 (SPEC-03): clinic task 3 depends on it.
- Milestones, not rows: Fri 22:00–23:00 dry run of the three clinic tasks from a clean start · Sat clinic + change log ·
  Sat–Sun clinic fixes (each arrives as a small change, a bug, or a new row).

## Cut list (if behind, in order)
1. Hosting (parked).
2. "Contacted this week" flag (row 01).
3. Webhook failure toggle (row 03); keep the payroll-lock failure path in row 02.
4. Styling: plain tables are fine.

("Roll-off in" was item 4 until Dec 4; taken off at SPEC-03 because clinic task 3 depends on it. `docs/build-plan.md`
still lists it: this roadmap owns the cut list from here.)

**Never cut:** each flow end to end through the backend, one failure path per flow, the seed data, the event console,
row 03's roll-off in (clinic task 3).

## Parked
- **Edit and import a needs-review row inline** (likely clinic ask; decided Dec 3). Row 01 shows needs-review rows
  with their raw fields and reason, plus a Discard button. Fixing a row means correcting the file and re-importing.
- **`--reset-hires` for Silico** (decided Dec 4, SPEC-03): clearing Silico placements, restoring seeded submittals, roll-offs
  and the Bench ERP simulator's log. Until then a full `--reset` restores Silico's demo state (it also wipes task 1's imports).
Out of scope per CLAUDE.md; say so on Saturday:
- AI scoring and citations (CB-F4, SI-F4; `ScoringPort` not built): builds on the shared pool, so it's in the
  week-one foundation, not this prototype.
- CV anonymization (SI-F5).
- Guest review links and portal (SI-F7).
- Approval workflows (CB-F1, CB-F8): `ApprovalPort` is an `AutoApprove` stub only.
- `POST /v1/shortlists/{id}/approve`, `POST /v1/applications`, `DELETE /v1/candidates/{id}`.
- Real PDF parsing, real auth, pgvector.
- Hosting (Render / Railway): only if the clinic needs recruiters to click it themselves.
