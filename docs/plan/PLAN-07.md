# PLAN-07: Impact panel (`/impact`), figures read from stored events

**Status:** Building (C-07-005) — next: demo_activity.sh with reserved subjects (Hoang's fix), README, proof_07 showcase-intact section  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->

**Spec:** SPEC-07 (Approved `ffee410`; Step 0 below written into it with this PLAN) · **Branch:** `feat/07-impact-panel` · **Cut:** 12:00 ICT Dec 6, through PROOF and merged.
**Estimate:** about 3 h (C-001 30 m, C-002 30 m, C-003 25 m, C-004 30 m, C-005 25 m, PROOF and proof reruns 40 m), so done by about 10:15.

## Context
Artifact 12's Impact Statement figures only exist in proof logs and terminal output. Row 07 adds one read-only page that
computes them for the viewer's tenant from `events` (plus one static figure labelled with its proof script). It has no
migration, no new event and no write route. On your OK (fast lane), this plan becomes `docs/plan/PLAN-07.md` plus five cards, and Step 0 goes into SPEC-07. All are committed together before any code.

## Step 0: SPEC-07 change for the hand-in state (Hoang, Dec 6; written into SPEC-07, FR-07-09 folded into FR-07-03)
- **FR-07-08** A header on the page, always shown: "Figures from this database's events since <oldest event time>,
  <N> events. On the demo database these come from scripted or demo activity, not real usage." The tiles keep their labels.
- **FR-07-09 (replaces SPEC-07 FR-07-03's timing):** the hand-off tile shows no held → sent time. It shows held, released, still held now, duplicate sends (must be 0) and tries used by held hires (expect 1 each), plus the static line "After the lock lifts, sent within 5 s — measured in proof_02 (AC-02-21)." AC-07-04 becomes: these figures equal direct SQL after a held hire is released; duplicate sends = 0; tries = 1.
- **FR-07-10** `scripts/demo_activity.sh` uses real routes only:
  - the three board imports (ITviec JSON, TopDev CSV, LinkedIn CSV);
  - the seeded `payroll_lock_demo` hire confirmed with the PeopleCore lock on, then the lock off after about 5 s and back to `auto`;
  - one Silico roll-off from the ERP simulator (not ERP-ENG-111, so clinic task 3's "before" search still works);
  - Pod A records one placement.
  It never resets, plants or inserts. It waits for the worker to finish and then prints what `/impact` should show.
  If any step's precondition doesn't hold (for example the hire is already sent), it stops and says: "Already run on this database: reset with `python -m app.seed --reset`, then run this again (from the host: `docker compose exec app python -m app.seed --reset`)."
- **FR-07-11** README "Impact panel" section: `docker compose up --build -d`, then `scripts/demo_activity.sh`, then open
  `/impact`. The proof scripts reset the DB, so run `demo_activity.sh` last.
- **AC-07-13** The header shows the oldest event time and N, both equal to SQL. **AC-07-14** `proof_07.sh` checks both
  states: after a fresh reset (Carbon Bank: every tile "no events yet", header N = 0) and after activity (filled).
  **AC-07-15** After `demo_activity.sh` on a fresh reset, every configured tile for both tenants has a figure, and the
  script holds no SQL write (grep: no `insert`, `update`, `delete` in it).

## Files that change
- `app/config/tenants.py`:
  - `impact_tiles` per tenant: Carbon Bank `["import", "handoff", "pii"]`, Silico `["import", "rolloff", "pii"]`.
  - `impact_static`: fixed lines per tile, each with its source.
    - Carbon Bank `handoff`: "After the lock lifts, sent within 5 s — measured in proof_02 (AC-02-21)."
    - Silico `rolloff`: "ATS reply to the ERP (the 202): p95 19 ms, n = 23 — measured in proof_03."
  - `impact_labels` (Silico `rolloff`): the live figure's exact label (Q-07-01, decided): "roll-off received → worker makes the engineer searchable (the commit adds a few ms)".
  - Helpers `impact_tiles(tenant_id)` and `impact_static(tenant_id)`, following the existing `withdrawn_banner_days` pattern.
- `app/core/impact.py` (new, client-neutral). Event names come in as arguments; every query runs in the caller's RLS transaction:
  - `import_figures(conn)`: n jobs, sum rows, sum merged, sum needs_review, merge %, or `None` if there are no `import_completed` events.
  - `handoff_figures(conn, sent_event)`, **with no time figure** (Hoang, Dec 6):
    - held = distinct hire_ids with `handoff_held`.
    - released = distinct hire_ids with `handoff_released`.
    - still held now = hires whose `hires.status = 'held'` (RLS: tenant + pod, so it is the viewer's own pod; labelled "in your pod").
    - duplicate sends = hire_ids with more than one `sent_event` (must be 0).
    - tries used by held hires = `attempts` on the `sent_event` of each hire that had a `handoff_held`. Shown as the list
      of distinct values with counts, e.g. "1 try × 3 hires"; expect 1 each.
    - `None` if there are no `handoff_held` events.
    - Static line from config: "After the lock lifts, sent within 5 s — measured in proof_02 (AC-02-21)."
  - `latency_p95(conn, event_name)`: `percentile_disc(0.95)` (the same nearest rank as `proof_03.sh:264`) and n over
    `properties->>'latency_ms'`, or `None` if there are none. Used for `bench_rolloff_received` (the Q-07-01 label) and
    the tenant's sent event (`webhook_delivered`).
  - `pii_in_events(conn)`: the materialized query measured in SPEC-07 (about 70 ms at 20k events). Returns `(scanned, found)`
    only, never the values. `None` if the tenant has no events.
  - `oldest_event(conn)`: the oldest `ts` counted.
- `app/web/impact.py` (new): `GET /impact`. It uses `current_persona` and `tenant_tx` like `app/web/pool.py:withdrawn_page`,
  takes no query parameters, and passes `handoff_events(tenant)["sent"]` and `system_name(tenant)` from config.
- `app/main.py`: `include_router(impact.router)`.
- `app/web/templates/impact.html` (new). Also carries the FR-07-08 header (`data-impact-header`, `data-value="events_n"`, `data-value="oldest"`) and the FR-07-09 hand-off note:
  - One `<section data-tile="…">` per configured tile.
  - Values in `<span data-value="merge_pct">…`, and so on.
  - `data-empty` plus "no events yet" when a figure is `None`.
  - The labels: "measured from events" on live figures, and the static lines with their proof script (proof_02, proof_03).
    Also the "values you can read" line, and "logs and the outbox are scanned by the proof scripts".
- `app/web/templates/base.html`: one nav link, `<a href="/impact" data-nav="impact">Impact</a>`. This is the only change, and it
  triggers all the proof reruns.
- `tests/test_impact_panel.py` (new). `scripts/proof_07.sh` (new). `docs/plan/PLAN-07.md` and `docs/plan/cards/C-07-00{1..5}.md`, `scripts/demo_activity.sh` (new), `README.md` (one section).
- Reused, not changed: `tests/conftest.py` helpers (`login`, `fresh_db`, `import_fixtures`, `set_lock`, `unlocked`,
  `seeded_hire_id`, `confirm`, `bench`, `roll_off`, `place`, `run_worker`, `make_due`), `tests/scan_logs.py`, and the
  `app/web/access_log.py` middleware.

## Order and risks
1. **C-07-001 tests fail first.** Risk: the PII mutation test plants an `events` row with a seeded email, and `fresh_db`'s
   closing scan would then fail. The test deletes its planted row in a `finally` (test DB only, as admin) before the scan.
2. **C-07-002 config and core queries.** Risks:
   - `tests/test_no_core_branching.py` forbids client words in `app/core/`, so event names and labels come from config.
   - The PII scan runs under the viewer's RLS, so a recruiter's scope excludes exec_band_L9. This is intended (SPEC edge case).
3. **C-07-003 route, template and nav link.** Risk: the base.html link changes every page's HTML. Proof scripts find
   elements by `data-*` markers, so they should hold, but all five are rerun at PROOF anyway.
4. **C-07-004 `proof_07.sh`.** Risk: releasing a held hire needs the lock toggle and waits up to `HELD_RETRY_SECONDS`
   plus 5 s. It reuses proof_02's `set_lock` pattern.
5. **PROOF:**
   - Full suite (`N failed, M passed`).
   - `proof_07`, then `proof_01`, `02`, `03`, `05`, `06`, each with its PASS/FAIL totals.
   - `docker compose logs` piped through `tests/scan_logs.py`.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-07-001 | Acceptance tests from SPEC-07 (as changed by Step 0) in `tests/test_impact_panel.py`: 401 with no JWT; header N and oldest = SQL; tiles per tenant by `data-tile`; each tile's `data-value` equals direct SQL after real flows (an import, a held-then-released hire via `set_lock`, a roll-off and a placement via `bench`); "no events yet" on a fresh DB for Carbon Bank; PII = 0, a planted email makes it 1 and appears nowhere in the HTML, the `app.access` log (also with `?x=<email>`) or any error; isolation between tenants and no pod id, pod name or UUID in `<main>`; read-only row counts | AC-07-01…09, 12, 13 | `pytest tests/test_impact_panel.py` runs and every test fails for the right reason (404 on `/impact`, or an import error for `app.core.impact`) | done | sonnet |
| C-07-002 | `tenants.py` `impact_tiles` / `impact_static` + helpers; `app/core/impact.py` queries | AC-07-02…07, 12 | core-level tests in the file pass; `test_no_core_branching.py` passes; `EXPLAIN (ANALYZE)` of the PII query on the loaded fixture (demo DB, 3 personas; test DB, 20k events), with times recorded in the card and the PROOF log | done | opus |
| C-07-003 | `app/web/impact.py`, `impact.html`, `main.py` router, `base.html` nav link | AC-07-01, 02, 07, 08, 09, 11, 12 | the whole `test_impact_panel.py` passes; full suite reported as `N failed, M passed` | done | sonnet |
| C-07-004 | `scripts/proof_07.sh`: reset → fresh-state checks (header N = 0, Carbon Bank tiles "no events yet", AC-07-14) → sign in all 5 personas → Carbon Bank TopDev import via `POST /v1/candidates/import` → lock on, confirm `payroll_lock_demo`, lock off, wait for sent → Silico roll-off (ERP sim button) and Pod A placement → each tile's `data-value` vs direct SQL; PII tile 0; `/impact?x=<email>` access log shows the template only; read-only counts; no new migration file (`git diff --stat main -- db/migrations` empty); log and page scans → reset | AC-07-03…06, 08, 09, 10, 12 | `scripts/proof_07.sh` prints `ALL PASS` with totals | done | sonnet |
| C-07-005 | `scripts/demo_activity.sh` (FR-07-10) + README "Impact panel" section (FR-07-11) | AC-07-15 | on a fresh reset, `demo_activity.sh` exits 0 and every configured tile for both tenants shows a figure; run again, it stops with the reset message ("reset with `python -m app.seed --reset`, then run this again") and changes nothing | todo | sonnet |

## Trace check
- [x] Every AC has at least one card. AC-07-10 is checked at PROOF (proof reruns), AC-07-11 in Human checks.
- [x] Every card names its ACs.
- [x] C-07-001 is the acceptance tests.
- [x] Follows CLAUDE.md:
  - no migration, no new event, no write route, no new dependency;
  - htmx is not needed (static page);
  - logs show the route template only;
  - PII returns a count only;
  - the tile list comes from config, so nothing branches on the tenant.
- [x] No tenant names in `app/core/`. Event names and labels come in from `tenants.py`, and `test_no_core_branching.py` is in C-002's done-check.

## Human checks
### C-07-003 Impact page (steps: `docs/plan/cards/C-07-003.md`)
- **H-07-003-1** The **Impact** link shows in the nav for all 5 personas. ACs: AC-07-11.
  Result:
- **H-07-003-2** Signed in as the Carbon Bank recruiter, the HR exec and Pod B, the tiles read sensibly:
  - each figure is labelled "measured from events" or with its proof script (proof_02 on Carbon Bank, proof_03 on Silico);
  - the hand-off tile shows no held → sent time;
  - an empty tile says "no events yet";
  - the PII tile says 0 and how many values it scanned;
  - no pod name appears.
  ACs: AC-07-11.
  Result:

## Decided (Hoang, Dec 6)
- **Q-07-01:** compute it live with the exact label above. The fixed slot shows the ATS reply time (p95 19 ms, n = 23, proof_03).
- **Hold time:** no held → sent time anywhere on the page (FR-07-09). SPEC-07's FR-07-03, AC-07-04 and the "Failure and
  retry" edge case are updated to match.

## Verification (PROOF)
- `docker compose exec app pytest -rN --no-header -p no:randomly -o addopts=""`, quoting the `N failed, M passed` line.
- `scripts/proof_07.sh`, then `proof_01.sh`, `proof_02.sh`, `proof_03.sh`, `proof_05.sh`, `proof_06.sh`, each with its PASS/FAIL totals.
- Access and PII checks in the PROOF log:
  - no cookie → 401;
  - a bad JWT → 401;
  - `?pod=pod-a`, `?tenant=silico` → ignored (same figures);
  - planted email → count only;
  - `docker compose logs` through `scan_logs.py` is clean.
- **Last step, so the hand-in DB has figures:** after every proof script, `scripts/demo_activity.sh` (no reset after it). Report what `/impact` shows for each persona.
- Human checks H-07-003-1 and 2 reported by Hoang, then merge to main after the PROOF OK.

## PROOF log
(Results of the Human checks are copied in here with their dates.)

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-07-01 | | |
| AC-07-02 | | |
| AC-07-03 | | |
| AC-07-04 | | |
| AC-07-05 | | |
| AC-07-06 | | |
| AC-07-07 | | |
| AC-07-08 | | |
| AC-07-09 | | |
| AC-07-10 | | |
| AC-07-11 | | |
| AC-07-12 | | |
| AC-07-13 | | |
| AC-07-14 | | |
| AC-07-15 | | |
