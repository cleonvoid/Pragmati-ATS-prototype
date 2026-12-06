# PLAN-07: Impact panel (`/impact`), figures read from stored events

**Status:** Done  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->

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
| C-07-005 | `scripts/demo_activity.sh` (FR-07-10) + README "Impact panel" section (FR-07-11) | AC-07-15 | on a fresh reset, `demo_activity.sh` exits 0 and every configured tile for both tenants shows a figure; run again, it stops with the reset message ("reset with `python -m app.seed --reset`, then run this again") and changes nothing | done | sonnet |
| C-07-006 | Latency figures by n (p95 only from n = 20; else the value, or median and max), "N rows need review" (Hoang, Dec 6, after the first PROOF) | AC-07-03, 05 | `test_impact_panel.py` passes; full suite and every proof script pass | done | sonnet |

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
  Result: pass: the Impact link shows in the nav for all 5 personas (Hoang, 2026-12-06)
- **H-07-003-2** Signed in as the Carbon Bank recruiter, the HR exec and Pod B, the tiles read sensibly:
  - each figure is labelled "measured from events" or with its proof script (proof_02 on Carbon Bank, proof_03 on Silico);
  - the hand-off tile shows no held → sent time;
  - an empty tile says "no events yet";
  - the PII tile says 0 and how many values it scanned;
  - no pod name appears.
  ACs: AC-07-11.
  Result: pass: the tiles read as listed for the Carbon Bank recruiter, the HR exec and Pod B; no pod name (Hoang, 2026-12-06)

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
### Rerun after C-07-006 (Dec 6, `b770d24`): the record of this PROOF
| Check | Raw final line | Counted lines |
| --- | --- | --- |
| Full suite | `768 passed, 1 warning in 113.35s (0:01:53)` (0 failed; the warning is FastAPI's, backlog B-13) | |
| `scripts/proof_07.sh` | `PROOF-07: 78 PASS / 0 FAIL` · `PROOF-07 live checks: ALL PASS` | 78 PASS, 0 FAIL |
| `scripts/proof_01.sh` | `PROOF-01 live checks: ALL PASS` | 61 PASS, 0 FAIL |
| `scripts/proof_02.sh` | `PROOF-02 live checks: ALL PASS` | 63 PASS, 0 FAIL |
| `scripts/proof_03.sh` | `PROOF-03 live checks: ALL PASS` | 129 PASS, 0 FAIL |
| `scripts/proof_05.sh` | `PROOF-05 live checks: ALL PASS` | 27 PASS, 0 FAIL |
| `scripts/proof_06.sh` | `PROOF-06: 34 PASS / 0 FAIL` · `PROOF-06 live checks: ALL PASS` | 37 PASS lines, 0 FAIL |
| `scripts/demo_activity.sh` (last) | `demo_activity: done. Open http://localhost:8000/impact. The README's Try-it cases are untouched.` (exit 0) | |

AC-07-05 now also: `test_impact_rolloff_tile_n1_shows_the_value_not_a_p95`, `..._n5_shows_median_and_max`,
`..._n20_and_more_shows_a_p95`; proof_07 §4 (`lat_sql` = `lat_page`, "too few for a p95" twice, no p95 figure).
AC-07-03 also: "N rows need review", no "held" in the imports tile (test and proof_07 §4).

### First run (before C-07-006)
Run Dec 6, ICT, on `feat/07-impact-panel` at `4ae7f73` (plus this log). Raw final lines; PASS/FAIL line counts from each script's output.

| Check | Raw final line | Counted lines |
| --- | --- | --- |
| Full suite (`pytest -rN --no-header -p no:randomly -o addopts=""`) | `766 passed, 1 warning in 113.82s (0:01:53)` (0 failed) | |
| `scripts/proof_07.sh` | `PROOF-07: 75 PASS / 0 FAIL` · `PROOF-07 live checks: ALL PASS` | 75 PASS, 0 FAIL |
| `scripts/proof_01.sh` | `PROOF-01 live checks: ALL PASS` | 61 PASS, 0 FAIL |
| `scripts/proof_02.sh` | `PROOF-02 live checks: ALL PASS` | 63 PASS, 0 FAIL |
| `scripts/proof_03.sh` (runs proof_02 inside) | `PROOF-03 live checks: ALL PASS` | 129 PASS, 0 FAIL |
| `scripts/proof_05.sh` | `PROOF-05 live checks: ALL PASS` | 27 PASS, 0 FAIL |
| `scripts/proof_06.sh` | `PROOF-06: 34 PASS / 0 FAIL` · `PROOF-06 live checks: ALL PASS` | 37 PASS lines (its counter skips 3 log-scan lines), 0 FAIL |
| `scripts/demo_activity.sh` (last; no reset after) | `demo_activity: done. Open http://localhost:8000/impact. The README's Try-it cases are untouched.` (exit 0) | |

proof_03 today: ATS reply to a roll-off n=23 p95 20 ms, max 20; webhook p95 16 ms; roll-off to searchable p95 327 ms.
The page's fixed line keeps PLAN-03's recorded run (p95 19 ms), as SPEC-07 FR-07-04 says.

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-07-01 | pass | `test_impact_auth_no_cookie_or_bad_jwt_gets_401`; proof_07 §1 (no cookie 401, bad JWT 401, POST 405) |
| AC-07-02 | pass | `test_impact_tiles_per_tenant_come_from_config`, `test_no_core_branching.py`; proof_07 §2 |
| AC-07-03 | pass | `test_impact_import_tile_equals_sql`; proof_07 §4 (3 65 21 2 32.3 = SQL) |
| AC-07-04 | pass | `test_impact_handoff_tile_after_a_held_hire_is_released`, `..._while_still_held`; proof_07 §3–4 (while held 1 0 1 empty; after 1 1 0 0, tries 1x1; 5 figures, no time) |
| AC-07-05 | pass | `test_impact_rolloff_tile_equals_sql` (Pod A and Pod B); proof_07 §4 (p95 and n = SQL for pa and pb; label and proof_03 line) |
| AC-07-06 | pass | `test_impact_pii_zero_then_a_planted_email_counts_one_and_shows_nowhere` (test DB: 0, then 1 with a planted email); proof_07 §4 (found 0 for cb, hr, pa) |
| AC-07-07 | pass | `test_impact_empty_fresh_carbon_bank_says_no_events_yet`; proof_07 §2 (all CB tiles empty, no figure shows 0) |
| AC-07-08 | pass | `test_impact_isolation_and_no_ids_or_pod_names`; proof_07 §5 (5 personas: 0 UUIDs, 0 pod ids, 0 pod names; query string ignored) |
| AC-07-09 | pass | `test_impact_readonly_get_changes_no_rows`; proof_07 §6 (counts unchanged; no migration on the branch) |
| AC-07-10 | pass | the table above: proof_07, 01, 02, 03, 05, 06 all pass |
| AC-07-11 | pass | human checked: H-07-003-1, 2026-12-06: the Impact link shows for all 5 personas; H-07-003-2, 2026-12-06: the tiles read as listed for the Carbon Bank recruiter, the HR exec and Pod B, with no pod name (Hoang) |
| AC-07-12 | pass | planted-email test (not in HTML, logs, `?x=` access line); proof_07 §7 (access line `route=/impact` only, no `?`, no email; container logs: 0 found; each persona's page: 0 found) |
| AC-07-13 | pass | `test_impact_header_matches_sql_and_says_where_figures_come_from`; proof_07 §2 and §4 (N and oldest = SQL) |
| AC-07-14 | pass | proof_07 §2 (fresh: empty, N = 0) and §3–4 (filled) |
| AC-07-15 | pass | proof_07 §8: first run exit 0; CB tiles all filled; Silico import tile empty with its note (AC changed Dec 6); showcase intact (seeded hires accepted, ERP-ENG-136 active in Pod A and B and assigned, ERP-ENG-111 assigned, ERP-ENG-137 not rolled off, Pod B no withdrawn, lock auto); second run exit 1 with the reset message, counts unchanged; no SQL write in the script |

Break-it (access and personal data): no cookie and a bad JWT get 401; `?tenant=carbon_bank&pod=pod-a` as Pod B changes no figure;
a planted email in an event is counted (1) but appears in no page, log line or response; the page shows no UUID, pod id or pod name
for any persona; the HR exec's scan covers 3 more values than the recruiter's (exec_band_L9, under RLS).
