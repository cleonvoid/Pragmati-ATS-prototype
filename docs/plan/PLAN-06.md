# PLAN-06: Show a pod its withdrawn submittals

**Status:** Done  <!-- Draft → Approved → Building (C-06-00X) — next: <one line> → Proof → Done -->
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
| C-06-005 | `scripts/proof_06.sh` (AC-06-01, 02, 03, 06b, 08 live, between two `--reset`s; prints counts/codes only); README paragraph; PROOF run: full suite, `proof_01/02/03/05/06.sh` totals, `docker compose logs … \| tests/scan_logs.py` = 0, break-it (no cookie, `?pod_id=`, `X-Pod-Id`, another tenant); Human check H-06-005-1 | 08 (logs), 09, 10 | every script PASS with totals; scan 0; PROOF log filled; H-06-005-1 result recorded from Hoang | done | sonnet |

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
- **H-06-005-1** The demo DB is freshly seeded. (1) Header picker "Silico · Pod A" → Go. (2) Pool: "Name contains"
  `Huỳnh Bảo An` → Search → click the name; on the profile type Start date `2027-01-04` → Record placement. (3) Header
  picker "Silico · Pod B" → Go → Pool: the banner reads "1 of your pod's submittals were withdrawn in the last 14 days →
  view"; click "view": one row with the engineer, a Vietnam time and "Withdrawn when another pod placed this candidate",
  and no pod named. (4) Picker "Silico · Pod C" → Go → Pool: no banner. ACs: AC-06-10.
  Result: **pass**, Sun Dec 6, 2026 (Hoang): steps 1–4 as written.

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

**Run Sun Dec 6, 2026; PLAN set to Done on Hoang's instruction after H-06-005-1 passed (Sun Dec 6, 2026).** On the stack from `docker compose up --build -d` (migrations: no new one in this row).
- Full suite (`docker compose exec app pytest`, after the last code change, `a3ca7fe`): **752 passed, 0 failed**.
  Docs and `scripts/proof_06.sh` changed after that; no code did.
- Proof scripts, each from a fresh `--reset`: `proof_06.sh` **34 PASS / 0 FAIL** (new), `proof_01.sh` 61 / 0, `proof_02.sh`
  63 / 0, `proof_03.sh` 129 / 0, `proof_05.sh` 27 / 0. The last four are the same totals as at row 05.
- `scan_logs` over `docker compose logs app sims worker` (inside `proof_06.sh`): 6,568 lines, 526 values, **0 found**. Pod B's
  `/pool` (the banner) 0; Pod C's `/pool/withdrawn` 0; Pod B's `/pool/withdrawn` finds the engineer's name (1): the control
  that proves the scan sees names.
- Break-it (in `proof_06.sh`, real calls): no cookie `401` on both pages; `?pod_id=pod-a&pod=pod-a` plus `X-Pod-Id: pod-a`
  as Pod B still gives Pod B's count 1 and row; Pod A with `?pod_id=pod-b` still gets nothing; `?days=1&since_days=1`
  doesn't change "14 days"; the whole HTML of both pages holds no submittal id, hire id, pod id or pod name.
- EXPLAIN ANALYZE and the 285 ms → 1.65 ms change: see "PROOF notes" above.

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-06-01 | pass | `test_withdrawn_banner_pod_b_sees_one_after_pod_a_places_the_collision_engineer`; live: `proof_06.sh` (Pod A places through the app; Pod B banner count 1, text, link, no `hx-*`) |
| AC-06-02 | pass | `test_withdrawn_list_pod_b_sees_the_engineer_with_the_event_time_and_no_pod`; live: one row, candidate link, the event's Vietnam time, the configured Why |
| AC-06-03 | pass | `test_withdrawn_scope_no_other_pod_or_tenant_sees_the_banner_or_rows` (Pod B's positive case in the same test); live: Pod A, Pod C, CB recruiter, CB HR exec: no banner, 0 rows |
| AC-06-04 | pass | `test_withdrawn_window_15_days_listed_not_counted_13_days_counted`, `test_withdrawn_window_changing_the_config_changes_the_count_and_the_text`, `test_withdrawn_window_no_14_hard_coded_in_the_templates_or_the_core`, `test_withdrawn_window_no_query_parameter_can_change_it` |
| AC-06-05 | pass | `test_withdrawn_cancel_pod_a_cancelling_its_own_placement_counts_nothing_for_pod_a` (also pins KL-06-04: Pod B still 1) |
| AC-06-05b | pass | `test_withdrawn_restore_drops_out_and_a_second_withdrawal_shows_once_at_its_own_time` (restore planted as admin: no app path restores, CL-10) |
| AC-06-05c | pass | `test_withdrawn_scope_comes_from_the_submittal_not_the_event`. **Mutation** (scope on the event's `pod_id`) fails it; restored from a copy, identical. Rerun on the one-pass query at C-06-003 |
| AC-06-06 | pass | `test_withdrawn_empty_tenant_or_pod_setting_returns_nothing` |
| AC-06-06b | pass | `test_withdrawn_scope_a_pod_in_the_query_or_a_header_is_ignored`; live: the `proof_06.sh` spoof checks |
| AC-06-07 | pass | `test_withdrawn_order_updated_at_is_not_the_withdrawal_time` |
| AC-06-08 | pass | `test_withdrawn_list_no_cookie_is_401_on_both_pages`, `test_withdrawn_list_pages_write_no_event_and_log_their_route_templates`, `test_withdrawn_list_why_is_the_tenant_config_text_and_pages_hold_no_ids`, `test_withdrawn_html_whole_document_holds_no_ids_in_attributes_or_urls` (+ its planted-violation test); `test_zz_no_pii_in_events` and `test_no_core_branching` in the 752; live: `proof_06.sh` (no id in the whole HTML, no event written by the pages, route templates in the log, `scan_logs` 0) |
| AC-06-09 | pass | 752 passed, 0 failed; `proof_01.sh` 61/0, `proof_02.sh` 63/0, `proof_03.sh` 129/0, `proof_05.sh` 27/0, `proof_06.sh` 34/0 |
| AC-06-10 | pass | human checked: H-06-005-1, Sun Dec 6, 2026 (Hoang): pass, steps 1–4 as written (Pod A places; Pod B's banner and list; Pod C no banner) |
| AC-06-11 | pass | `test_withdrawn_cap_200_rows_newest_first_with_an_exact_count` (200 not capped; 201: 200 rows, count 201, "Showing latest 200") |
| AC-06-12 | pass | `test_withdrawn_order_different_months_newest_first`, `test_withdrawn_order_same_minute_uses_the_timestamp_not_the_string`, `test_withdrawn_window_edge_one_minute_inside_counts_one_minute_outside_doesnt`. **Mutation** (order by the display string) fails the same-minute test; restored from a copy |
| AC-06-13 | pass | `test_withdrawn_plan_events_is_not_scanned_once_per_submittal`. **Mutation** (the old lateral query) fails it: `Seq Scan` on `events`, 60 loops; restored from a copy |
