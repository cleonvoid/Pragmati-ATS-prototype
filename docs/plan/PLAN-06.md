# PLAN-06: Show a pod its withdrawn submittals

**Status:** Building (C-06-004 done) — next: C-06-005 (after the console check, below)  <!-- Draft → Approved → Building (C-06-00X) — next: <one line> → Proof → Done -->
**Spec:** SPEC-06 (approved Dec 6, `d58cb34`, 15 ACs incl. 05b/05c/06b) · **Branch:** `feat/06-withdrawn-submittals`
**Roadmap row:** 06 (ROADMAP-02) · fast lane (PLAN and PROOF keep their STOPs)

## Context
PLAN approved Dec 6 by Hoang (plan mode).

CL-15 / SI-F6: when Pod A places an engineer, row 03 withdraws Pod B's submittal, but Pod B only learns it by opening
the profile. Row 06 puts a server-rendered banner on `/pool` ("N of your pod's submittals were withdrawn in the last
D days → view") and a list page `/pool/withdrawn`. Read-only: no migration, no event, no write route, no htmx.

## Decided while planning (small, no SPEC change)
- **Time formatting in SQL**, as `pool.get_profile` already does: the core returns
  `to_char(w.ts at time zone 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD HH24:MI')` as a **display column only**; the 14-day window
  and the `order by` use the raw `timestamptz` (Hoang, Dec 6, SPEC-06 AC-06-12). Rows are
  `WithdrawnRow(candidate_id, full_name, withdrawn_at)` (a small dataclass in `placements.py`).
- **Cap (Hoang, Dec 6, SPEC-06 AC-06-11):** `WITHDRAWN_LIST_LIMIT = 200` in `placements.py`, like `pool.SEARCH_LIMIT`.
  One statement: `count(*) filter (…) over ()` and `count(*) over ()` run before `limit`, so the banner count stays exact
  and `capped` is `total > limit`. The function returns `(recent_count, rows, capped)`.
- **No `MIGRATIONS_MAX` work:** no migration in this row, and `docker-compose.yml` has no ceiling today.
- **AC-06-05b setup uses real paths where they exist:** Pod A places → `run_worker()` (hire `sent`) → `roll_off("ERP-ENG-136")`
  (Pod A's submittal `ended`, candidate `available`) → only Pod B's submittal is set back to `active` as admin (the
  planted restore). Then Pod A places again. Planting only the submittal avoids the `submittals_one_placed_per_candidate`
  and one-in-progress-hire indexes that a pure admin plant would trip.
- **AC-06-05 setup** copies `test_cancel_of_a_failed_placement_…`: `set_fail_next("on")`, Pod A places ERP-ENG-136,
  worker → `failed`, Cancel. Pod A count 0; Pod B count 1 (KL-06-04 pinned in the same test).
- Planted events (AC-06-04, 05c, 06) are inserted as admin with a full `tenant_context` and `tenant_id = 'silico'`.

## Files that change
- `app/config/tenants.py`: `withdrawn_banner_days: 14`, `withdrawn_row_text: "Withdrawn when another pod placed this
  candidate"` on both tenants; helpers `withdrawn_banner_days(tenant_id)`, `withdrawn_row_text(tenant_id)`.
- `app/core/placements.py`: `WITHDRAWN_LIST_LIMIT = 200`; `withdrawn_for_my_pod(conn, since_days) -> (int, list[WithdrawnRow], bool)`, pod from `MY_POD`.
- `app/web/pool.py`: `/pool` opens `tenant_tx`, calls the core with the config days, passes count/days to the template;
  new `GET /pool/withdrawn` (summary + 401 in OpenAPI).
- Templates: `pool.html` gains the banner above the form (`data-withdrawn-banner`, `data-count`, plain `<a href>`, no
  `hx-*`); new `pool_withdrawn.html` (`data-withdrawn-list`, one `data-withdrawn-row` per row, Why from context,
  "No withdrawn submittals.", and "Showing latest 200" in `data-withdrawn-capped` when capped).
- Tests: new `tests/test_withdrawn_banner.py` (`test_withdrawn_*`). No other test file changes.
- `scripts/proof_06.sh` (new), `README.md` (one paragraph).

## Order and risks
1. **C-06-001 tests first.** Risk: a test passes before the code exists (vacuous "no banner"). Guard: each negative test
   also asserts the positive case for another persona in the same test, and the core tests import the function inside
   the test so collection works and they fail with `ImportError`/`AttributeError`.
2. **C-06-002 config + route stub (OpenAPI before handler).** Risk: none beyond the `/pool` route order; there is no
   `/pool/{x}` route, so `/pool/withdrawn` can't be shadowed.
3. **C-06-003 core query.** Risk: scoping on the event instead of the submittal → AC-06-05c, with a mutation check.
   Risk: sorting or windowing on the display string → AC-06-12, with a mutation check (order by the string → (b) fails).
   Risk: the cap cutting the banner count → AC-06-11 (201 planted: count 201, 200 rows).
   Risk: `properties->>'submittal_id'` scan cost: `events` is small in the demo; one lateral per withdrawn submittal.
4. **C-06-004 web + templates.** Risk: a template change can break proof scripts (Dec 5 rule) → all five reruns at PROOF.
   Risk: "14" hard-coded → AC-06-04 monkeypatches the config and greps the template/core source.
5. **C-06-005 PROOF.** Risk: proof scripts share the demo DB → each runs between `--reset`s (memory: no hand-deleting).
- **Time:** 5 cards, about 3 h. Final code is due Sun Dec 6 23:59. If a card runs over 1 h, I say so at its STOP; the
  cut would be `proof_06.sh` beyond AC-06-01/03/08 (the pytest ACs still cover the rest).

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-06-001 | Acceptance tests from SPEC-06, failing first: `tests/test_withdrawn_banner.py`, one or more `test_withdrawn_*` per AC 01–08, 11, 12 (web via `client`, core via `app_conn` + `set_persona`, `bench` fixture, helpers from `conftest`: `place`, `run_worker`, `roll_off`, `set_fail_next`, `login`, `events_named`, `main_of`) | 01–08 (incl. 05b, 05c, 06b), 11, 12 | collected; fail for the right reason (no banner / `404` on `/pool/withdrawn` / no `withdrawn_for_my_pod`); every old test still passes (`N failed, M passed` quoted) | done | opus |
| C-06-002 | Config keys + helpers in `tenants.py`; `GET /pool/withdrawn` stub → `501` with its OpenAPI summary and `401` | 04 (config), 08 (config text) | `/openapi.json` lists `/pool/withdrawn`; `test_no_core_branching` green; full suite (old green) | done | sonnet |
| C-06-003 | Core `placements.withdrawn_for_my_pod` (the SPEC query: window and order on the raw `timestamptz`, the Vietnam-time string for display only, `WITHDRAWN_LIST_LIMIT = 200` with an exact count and `capped`). **Mutations:** scope on `e.properties->>'pod_id'` → AC-06-05c fails; order by the display string → AC-06-12(b) fails; restore each from a saved copy | 03 (core), 04, 05, 05b, 05c, 06, 07, 11 (core), 12, 13 | core tests in `test_withdrawn_banner.py` green; both mutations fail then restore green; `test_no_core_branching`; full suite | done | opus |
| C-06-004 | Web: `/pool` banner (count, days from config, link), `/pool/withdrawn` page (rows, Why from config, empty text, "Showing latest 200" when capped); `pool.html`, new `pool_withdrawn.html` | 01, 02, 03, 06b, 08, 11 (page) | all of `test_withdrawn_banner.py` green; `test_access_log`, `test_zz_no_pii_in_events`, `test_shared_pool_web` green; full suite | done | sonnet |
| C-06-005 | `scripts/proof_06.sh` (AC-06-01, 02, 03, 06b, 08 live, between two `--reset`s; prints counts/codes only); README paragraph; PROOF run: full suite, `proof_01/02/03/05/06.sh` totals, `docker compose logs … \| tests/scan_logs.py` = 0, break-it (no cookie, `?pod_id=`, `X-Pod-Id`, another tenant); Human check H-06-005-1 | 08 (logs), 09, 10 | every script PASS with totals; scan 0; PROOF log filled; H-06-005-1 result recorded from Hoang | todo | sonnet |

## Trace check
- [x] Every AC has a card: 01 → 001/004; 02 → 001/004; 03 → 001/003/004; 04 → 001/002/003; 05, 05b, 05c, 06, 07 →
  001/003; 06b → 001/004; 08 → 001/002/004/005; 09, 10 → 005; 11 → 001/003/004; 12 → 001/003 (11 and 12 added Dec 6 by
  Hoang at the start of C-06-001); 13 → 003 (added Dec 6 with the one-pass rewrite, tests in `test_withdrawn_banner.py`).
- [x] Every card names its ACs.
- [x] C-06-001 is the acceptance tests; C-06-002 updates the OpenAPI (stub) before any handler.
- [x] Follows CLAUDE.md: no dependency, no migration, no write; pod scope from `app.pod_id` only; no pod name shown;
  page views emit nothing; template change → every proof script rerun; markers are `data-*`.
- [x] No tenant names in `app/core/` (config read in the web layer; `test_no_core_branching` runs every card).

## Human checks
### C-06-005 Clinic view in the browser (steps: `docs/plan/cards/C-06-005.md`)
- **H-06-005-1** After `--reset`: as Pod A, record a placement of the collision engineer (ERP-ENG-136). Switch to Pod B,
  open Pool: the banner reads "1 of your pod's submittals were withdrawn in the last 14 days → view"; "view" lists the
  engineer with a Vietnam time and "Withdrawn when another pod placed this candidate", no pod named. Pod C's Pool: no
  banner. ACs: AC-06-10.
  Result:

## Verification (end to end)
- Every card: `docker compose exec app pytest` (full suite, quoting `N failed, M passed`).
- C-06-003: the mutation check from a saved copy (never `git checkout` over work).
- PROOF: `docker compose up --build -d`; `proof_01.sh`, `proof_02.sh`, `proof_03.sh`, `proof_05.sh`, `proof_06.sh`
  (each after `--reset`) with totals; `docker compose logs app worker sims | python tests/scan_logs.py` → 0; curl
  break-it; then the PROOF log with every AC.

## PROOF notes
- **EXPLAIN ANALYZE of `withdrawn_for_my_pod` (asked Dec 6, at C-06-004; query rewritten Dec 6, approved by Hoang):**
  - **Demo DB** (`pragmati`, app role, Pod B, before the rewrite): 0 events and 0 withdrawn submittals, so the plan is
    empty (`Execution Time: 0.083 ms`, the `events` branch "never executed"). It says nothing about load.
  - **Loaded** (`pragmati_test`, rolled-back transaction, app role under RLS, 201 withdrawn submittals for Pod B,
    50,205 events in the tenant):
    - the first query (a `lateral` subquery per submittal) took **285 ms**: a sequential scan of `events` once per
      withdrawn submittal (203 loops × about 1.4 ms);
    - the rewrite (one pass: a CTE with `distinct on`, joined to `submittals`) took **1.65 ms** with identical rows;
    - the shipped constant `WITHDRAWN_SQL`, rerun like for like (201 withdrawn, 50,201 events): **2.56 ms**, `events`
      read once (`loops=1`, one seq scan, 1.3 to 2.2 ms). Timings are single runs and vary by a millisecond or two.
  - **Result: 285 ms → 1.65 ms** (2.56 ms on the shipped statement). No migration, no index.
  - AC-06-13 (`test_withdrawn_plan_events_is_not_scanned_once_per_submittal`) asserts the plan's shape on a loaded
    fixture (every `events` node `Actual Loops` = 1), not its speed. Mutation: the old lateral query fails it
    (`Seq Scan`, 60 loops); mutations 1 and 2 (scope on the event's `pod_id`; order by the display string) fail
    AC-06-05c and AC-06-12(b) on the new query. Each restored from a saved copy and checked identical.

## PROOF log
(Results of the Human checks are copied in here with their dates.)

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-06-01 | | |
| AC-06-02 | | |
| AC-06-03 | | |
| AC-06-04 | | |
| AC-06-05 | | |
| AC-06-05b | | |
| AC-06-05c | | |
| AC-06-06 | | |
| AC-06-06b | | |
| AC-06-07 | | |
| AC-06-08 | | |
| AC-06-09 | | |
| AC-06-11 | | |
| AC-06-12 | | |
| AC-06-13 | | |
| AC-06-10 | | |
