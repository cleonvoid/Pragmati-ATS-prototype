# PLAN-14: Live dashboards, personal-data retention and erasure (Decree 13)

**Status:** Done (PROOF approved Dec 10, Hoang; dashboards cut to B-43)  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-14](../spec/SPEC-14.md) (approved Dec 9) · **Branch:** `feat/14-dashboards-retention` (off `full-app`) · **Mode:** full workflow, Opus
**Estimate:** about 13 h (C-001 90 m, C-002 30 m, C-003 90 m, C-004 120 m, C-005 75 m, C-006 75 m, C-007 75 m, C-008 90 m,
C-009 45 m, C-010 45 m). Cut: Dec 14 EOD (ICT). If late, C-14-008 (dashboards) is cut first (INTENT "Out", D12). **Cut Dec 9 (Hoang): C-14-008 → row 14b, [B-43](../backlog/B-43.md); `test_dashboards.py` skipped ("Row 14b, backlog B-43").**
**Migrations:** `017_events_append_only.sql` (B-11), `018_erasure.sql`, `019_eraser_locks.sql` (C-14-004), `020_dashboards_and_activity.sql`.
`docker-compose.yml` set `MIGRATIONS_MAX: "016"` from C-14-002 until PROOF-14 deleted the line (Dec 9). The test DB had all.

## Context
Unhired candidates' personal data is kept forever, nobody can honour a Decree 13 erasure, the audit trail can be edited by
the app and worker roles, and pipeline figures are rolled up by hand (PRB-14-01..04). SPEC-14 fixes what erasure removes,
who may do it, the retention rule and the dashboards. This plan builds it in ten cards.

## Files that change
- `db/migrations/017_events_append_only.sql` (new): revoke `update, delete` on `events` from app and worker.
- `db/migrations/018_erasure.sql` (new): `candidates.erased_at`; restrictive `candidates_not_erased` (every role but the
  eraser); `scoring_cache.candidate_id` (delete rows, add `not null`, index); role grants for `pragmati_eraser` (the SPEC
  list, **plus** `update (updated_at)` on `shortlists`, which `FOR UPDATE` needs, as 012 already does for the app); tenant
  RLS policies for the eraser on every table it touches.
- `db/migrations/019_eraser_locks.sql` (new, C-14-004): the eraser locks guest links (`update (last_used_at)`), reads
  `import_jobs (id, board)`, sets `import_rows (status, discarded_at)`, deletes `import_row_status`; two `eraser_tenant` policies.
- `db/migrations/020_dashboards_and_activity.sql` (new): `candidates_last_activity()` for the sweep (FR-14-11; built at
  C-14-007). ~~`dashboard_counts()` (security definer, fixed `search_path`, `execute` to `pragmati_app` only)~~ cut: B-43.
- `app/db/migrate.py` `ensure_roles` (+ `pragmati_eraser`, NOSUPERUSER NOCREATEROLE NOBYPASSRLS, member of nothing) and
  `prepare_schema`; `app/settings.py` `eraser_dsn()`, `eraser_db_password()`; `app/db/session.py` `eraser_tx(tenant_id)`
  (same shape as `masker_tx`); `docker-compose.yml` (`MIGRATIONS_MAX: "016"` in the shared env; `ERASER_DB_PASSWORD`
  per service on `app`, `worker` and `init` only, never in the shared env); `.env.example`.
- `app/core/erasure.py` (new): `erase(candidate_id, *, trigger, actor, allowed)`, refusal codes, the import allowlist
  (FR-14-04), per-table row counts. Client-neutral: gets `allowed` from the web layer.
- `app/core/retention.py` (new) + `app/retention.py` (CLI `--now`, `--dry-run`): `sweep(now)`; the worker calls it at
  start and every 24 h.
- `app/core/screening.py`: write `scoring_cache.candidate_id`. `app/core/events.py`: `candidate_erased`,
  `candidate_erase_refused`, `retention_sweep` (+ code lists). `app/core/impact.py`: the pipeline figures.
- `app/config/tenants.py`: `erasure_roles` per tenant; persona `silico_delivery_lead` (`pod_id` "", role `delivery_lead`).
- `app/web/pool.py` (or a new `app/web/erasure.py`): `DELETE /v1/candidates/{id}`, `GET/POST /candidates/{id}/erase`;
  a `needs_pod` guard on every pod-action route (shortlists, hires, pool, imports, requisitions, screening, routes);
  `app/web/impact.py` + `impact.html` (new section, `hx-trigger="every 10s"`); `candidate.html` (erase button),
  new `erase_confirm.html`; pool "active in N pods" for a pod-less persona.
- `fixtures/silico_topdev_demo.csv` (new, 2 fake rows; not seeded).
- Tests (new): `test_events_append_only.py`, `test_eraser_role.py`, `test_erasure.py` (incl. races), `test_retention.py`,
  `test_dashboards.py`, `test_delivery_lead.py`. Changed: `pii_scan.py` (every text/jsonb column of every non-`sim_`
  table, T-1), `test_zz_no_pii_in_events.py` (every `ALLOWED` name produced or listed unreachable), `test_tenant_guard.py`,
  `test_lock_order.py`, `test_no_core_branching.py` (erasure/retention core), `test_pages_at_each_migration.py`.
- `scripts/proof_14.sh` (new), `scripts/run_proofs.sh` (+ 14). `docs/guide/HOW-TO.md` at PROOF.
- `.claude/rules/database.md` (eraser role line) and `core.md` (erasure lock path), shown at C-14-003 / C-14-004 STOPs.

## Order and risks
1. **C-14-001 tests fail first** — risk: failing on import instead of behaviour; each test imports inside the test and
   names the missing piece. The PII scan (T-1) must capture values before erasure and cover `shortlist_decisions.comment`.
2. **C-14-002 B-11** — risk: a test or script that deletes events as app/worker; the B-11 grep is rerun first.
3. **C-14-003 role + tombstone policy** — risks: the restrictive policy must not hide rows from the eraser's own
   `update`; FOR UPDATE needs an UPDATE grant (shortlists: added `update (updated_at)`; screening results: the eraser
   locks them through `delete` rights only, so the refusal check uses `select … for update` only if the grant test
   proves it works, else `for share` isn't enough and we grant `update (status)` — decided by the test, shown at STOP);
   `scoring_cache` rows deleted (cache only, costs 0 with the stand-in).
4. **C-14-004 core erase** — **lock order:** shortlists (1) → **guest links (2, migration 019)** → **import rows (4)** → candidate (5) → hires (6) →
   screening results (8, `note_locks`). The SPEC flow lists no import rows, but `import_rows` is updated, and the core
   rule says an update on it comes after `lock_for_update`; so the plan adds rank 4 and asks for the SPEC flow wording
   to be fixed at the C-14-004 STOP. Risks: contact matching of unlinked review rows must happen in SQL (never read into
   Python); one transaction, so a failure rolls all back.
5. **C-14-005 web** — risks: `403` vs `404` ordering (visible-but-not-allowed vs invisible); htmx 4 swaps 4xx by default,
   so the 409 fragment is returned deliberately; an `async def` route must not run the transaction.
6. **C-14-006 Delivery lead** — risk: a pod-action route missed by the guard; T-7 builds the list from the route table
   so a new one fails the test. Header picker, events (`pod_id` not emitted) and "active in N pods" wording.
7. **C-14-007 retention** — risks: `--now` must be refused in the worker loop; one erase failure must not stop the batch;
   last-activity covers all FR-14-11 columns (test backdates each one in turn).
8. ~~**C-14-008 dashboards**~~ (cut Dec 9 → [B-43](../backlog/B-43.md)) — risks: `dashboard_counts()` must check `app.role` against the tenant's erasure roles and
   never return per-pod rows; recruiter tiles must come from plain RLS queries; erased rows never counted.
9. **C-14-009 event coverage** — risk: some `ALLOWED` names may have no test path yet; each gets a path or a one-line
   unreachable reason (T-6), shown at STOP.
10. **C-14-010 proof script** — risk: the PII scan's before-values read after erasure (capture them first). (The tile half went with B-43.)

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-14-001 | Acceptance tests from SPEC-14 (fail first), PII scan widened (T-1), `silico_topdev_demo.csv` | all | the new tests run and fail for the right reason; existing suite still green | done | opus |
| C-14-002 | B-11: migration 017 revokes `update, delete` on `events`; grants test; `MIGRATIONS_MAX: "016"` | AC-14-01 | refusal tests pass (grants test at C-14-003); full suite + proofs pass | done | opus |
| C-14-003 | Migration 018 (erased_at, restrictive policy, eraser role + grants, scoring_cache.candidate_id); `ensure_roles`, `eraser_tx`, settings, compose, `.env.example` | AC-14-06, 12, 08 (policy) | `test_eraser_role.py` passes (grants exact, no `SET ROLE`, flags false, only `erasure.py` imports `eraser_tx`; a compose test fails if any service but `app`, `worker`, `init` has `ERASER_DB_PASSWORD`) | done | opus |
| C-14-004 | `app/core/erasure.py`: locks (incl. guest links), refusals, table-by-table erase, per-board import allowlist, fix_queued → discarded, `Busy`, events; `erasure_roles` in tenants; migration 019; `pool._merge` treats an erased candidate as gone | AC-14-02, 04, 07 | `test_erasure.py` core tests pass incl. both races with `pg_blocking_pids`; lock-order + no-core-branching pass | done | opus |
| C-14-005 | Web: `DELETE /v1/candidates/{id}`, confirm page + `POST /candidates/{id}/erase`, button; 401/403/404/409; OpenAPI | AC-14-03, 05, 14 | API and page tests pass; curl shows 200/403/404/409 bodies | done | opus |
| C-14-006 | "Silico · Delivery lead" persona (no pod); `needs_pod` guard on every pod action; pool wording | AC-14-13, 05 | `test_delivery_lead.py` passes (T-7 route list, 0 pod rows, 403 with nothing written) | done | opus |
| C-14-007 | Migration 020 part 1: last-activity function; `retention.sweep`, worker every 24 h, `python -m app.retention` | AC-14-08 | `test_retention.py` passes; `--dry-run` changes nothing | done | opus |
| C-14-008 | Migration 020 part 2: `dashboard_counts()`; `/impact` "Pipeline and pool" section, 10 s refresh | AC-14-09, 13 | `test_dashboards.py` passes; proof_07 unchanged | cut (B-43, Dec 9) | opus |
| C-14-009 | Every `ALLOWED` event produced or listed unreachable; 0 PII hits | AC-14-10 | `test_zz_no_pii_in_events.py` passes; unreachable list shown | done | sonnet |
| C-14-010 | `scripts/proof_14.sh` (erasure over HTTP, PII scan before/after; tiles cut: B-43) + `run_proofs.sh` | AC-14-11, 14 | `scripts/run_proofs.sh` all pass | done | sonnet |

## Trace check
- [x] Every AC has at least one card (AC-14-11 is PROOF itself, with C-14-010). AC-14-09 and AC-14-13's `dashboard_counts()`
      clause were cut on Dec 9 with C-14-008 (B-43).
- [x] Every card names its ACs.
- [x] C-14-001 is the acceptance tests.
- [x] Follows CLAUDE.md, rules and ADRs; one SPEC wording gap raised (import-row lock, rank 4) and grants added
      (`shortlists (updated_at)` at C-14-003, `tenants (id)` at C-14-007, for the eraser), each shown at its card's STOP.
- [x] No tenant names in `app/core/` (erasure roles come from `tenants.py` through the web layer).

## Human checks
### C-14-005 Erase from the candidate page (steps: `docs/plan/cards/C-14-005.md`)
- **H-14-005-1** As Carbon Bank HR exec, open an unhired imported candidate → Erase → confirm page lists what goes and
  stays → Erase → "Personal data erased." with an id; the candidate URL then shows not found. ACs: AC-14-03, 05.
  Result: PASS (Hoang, Dec 10: browser)
- **H-14-005-2** As Carbon Bank recruiter, the erase button is absent; as HR exec on a candidate with a hire, Erase
  shows the hire refusal in place. ACs: AC-14-04, 05.
  Result: PASS (Hoang, Dec 10: browser)
### C-14-006 Delivery lead (steps: `docs/plan/cards/C-14-006.md`)
- **H-14-006-1** Pick "Silico · Delivery lead": pool lists Silico; no pod actions shown; no pod name anywhere; after
  Pod A imports `silico_topdev_demo.csv`, the lead erases one row's candidate; a Bench ERP engineer shows the refusal.
  ACs: AC-14-13, 14.
  Result: PASS (Hoang, Dec 10: browser)
### C-14-008 Dashboards (steps: `docs/plan/cards/C-14-008.md`): cut Dec 9 → [B-43](../backlog/B-43.md); not run in row 14
- **H-14-008-1** `/impact` as HR exec, Delivery lead and Pod A: tiles show; they change within 10 s of an import or an
  erasure; Pod A sees only "your pod" figures. ACs: AC-14-09.
  Result: not run: dashboards cut (B-43)

## PROOF log
Run Dec 9 on the demo stack (`ats-fullapp`, migrations 017–020, no ceiling) and the test DB. Dashboards were cut (B-43): AC-14-09 and the
`dashboard_counts()` clause of AC-14-13 are not proven here.

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-14-01 | pass | `test_events_append_only.py` (2) in the full suite; proof_14 step 1 "the app role may not update or delete events" |
| AC-14-02 | pass | `test_erasure.py` (planted Carbon Bank and Silico candidates, every data path); proof_14 steps 1, 3, 5: values captured just before (identifiers never dropped; only CV/import lines shared with other candidates are, and each capture lists them), 0 hits in every table we own and 0 in the app, worker and sims logs, for the HR-exec, Delivery-lead and two retention erasures; events written before are unchanged (hash). Step 3b: two candidates with the same name: the name is still scanned for, only the other twin's rows are skipped (by candidate id); a note left on the erased twin (a skipped table) is found, and 0 after a real erasure |
| AC-14-03 | pass | `test_erasure.py` (unknown everywhere); proof_14 step 1: second DELETE → 404, candidate page → 404; walked over HTTP for the page and the pool (Dec 9) |
| AC-14-04 | pass | `test_erasure.py` (refusals change nothing); proof_14 steps 2 and 4: hire → 409 `hire_exists`, Bench ERP → 409 `bench_managed`, nothing changed, `candidate_erase_refused` written. `screening_in_progress` by test only |
| AC-14-05 | pass | `test_erasure.py` (who may erase); proof_14: recruiter 403, Silico Pod B 403, signed out 401, Carbon Bank HR on a Silico id 404, Delivery lead 200 |
| AC-14-06 | pass | `test_eraser_role.py` (exact grants, incl. 020's `select (id)` on `tenants`) |
| AC-14-07 | pass | `test_erasure.py` (erase vs import merge, erase vs guest decision; waits shown with `pg_blocking_pids`) |
| AC-14-08 | pass | `test_retention.py` (8); proof_14 step 5: dry run changes nothing, `--now` dry run, worker refuses `--now` (exit 2), real run erased 2 / skipped hire 1, one `retention_sweep` per tenant, 2nd run erases nothing |
| AC-14-09 | cut | B-43 (Dec 9, Hoang) |
| AC-14-10 | pass | `test_zz_no_pii_in_events.py`: every `ALLOWED` name produced, `UNREACHABLE` empty (C-14-009 added the dead-seat test); proof_14 step 6 |
| AC-14-11 | pass | Full suite `1653 passed, 12 skipped` (0 failed); `run_proofs.sh`: 01 61, 02 63, 03 129, 05 27, 06 37, 07 78, 08 78, 09 141, 10 113, **14 62**, 15 90, each 0 FAIL; `MIGRATIONS_MAX` line and the `CEILING-SHORTCUT-14` fallback deleted, `test_ceiling_shortcuts.py` passes |
| AC-14-12 | pass | `test_eraser_role.py` (no `set role`, no membership, role flags, only `erasure.py` imports `eraser_tx`, compose env) |
| AC-14-13 | pass (part) | `test_delivery_lead.py` (6); proof_14 step 3; human checked: H-14-006-1 PASS (Dec 10). The `dashboard_counts()` clause is cut (B-43) |
| AC-14-14 | pass | proof_14 steps 3 and 4: Delivery lead erases a `silico_topdev_demo.csv` candidate → 200, a Bench ERP engineer → 409 `bench_managed`; `test_erasure.py` |

Human checks (browser), run by Hoang Dec 10: H-14-005-1 PASS (AC-14-03, 05), H-14-005-2 PASS (AC-14-04, 05), H-14-006-1 PASS (AC-14-13, 14); H-14-008-1 not run (cut, B-43).

## Done check
- [x] PROOF approved by the human (Dec 10).
- [x] `docs/guide/HOW-TO.md` updated for this row.

## Verification
Each card: its new test file, then the full suite (`docker compose -p ats-fullapp exec app pytest`, quoting
`N failed, M passed`) and, when templates change (C-005, 006, 008), `scripts/run_proofs.sh`. PROOF: delete
`MIGRATIONS_MAX` and every `CEILING-SHORTCUT-14` fallback (`app/core/screening.py`: the old `scoring_cache` insert,
C-14-003), then see `tests/test_ceiling_shortcuts.py` pass (it fails while a marker outlives the ceiling), run every check, curl the API as each persona, try to break access (signed out, other tenant, L9,
erased id), PII scan before/after, browser checks above, HOW-TO walk.
