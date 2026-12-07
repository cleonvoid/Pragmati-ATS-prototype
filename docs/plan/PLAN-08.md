# PLAN-08: Blind CV and Carbon Bank masking

**Status:** Done (PROOF approved Dec 7, Hoang; merged into `full-app` with --no-ff)  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-08](../spec/SPEC-08.md) · **Branch:** `feat/08-blind-cv` (off `full-app`) · **Mode:** full workflow, Opus
**Estimate:** about 7.5 h (Step 0 20 m, C-001 90 m, C-002 45 m, C-003 100 m, C-004 60 m, C-005 45 m, C-006 + reruns 75 m). Cut: Dec 14 EOD (ICT).

## Step 0 (before any Docker command on this branch): a separate Compose project for full-app
Done first, not before C-08-005 as asked, because C-08-001 already runs pytest in Docker. Two things in
`docker-compose.yml` are shared with `main` today: the default project name (the directory, so the same `pgdata`
volume, where both `pragmati` and `pragmati_test` live) and the fixed image tag `pragmati-ats:dev` (a `--build` here
would replace main's image). On `full-app` only:
- `docker-compose.yml`: top-level `name: ats-fullapp` and `image: pragmati-ats:fullapp`. Every `docker compose` command on
  this branch (`up`, `exec`, the proof scripts, `pytest`) then uses its own containers, network, volume and image.
  **Why not `.env`:** `.env` is untracked, so it stays in the folder when `main` is checked out for the Dec 17 recording
  and would point `main` at the full-app volume. The `name:` line exists only in `full-app`'s compose file.
- Both stacks use ports 8000, 8001 and 5432, so only one runs at a time: `docker compose down` (never `-v`) before switching.
- `CLAUDE.md` Rules: one line (shown at the C-08-001 STOP).

## Files that change
- `docker-compose.yml`, `CLAUDE.md`: Step 0.
- `fixtures/cv_pii/cases.json` (new): the 18 cases of SPEC-08 (all values obviously fake).
- `scripts/cv_pii_board.py` (new): `cases.json` → a TopDev CSV (per tenant), for tests, `proof_08.sh` and the browser checks.
- `tests/test_masking.py`, `tests/test_leftover_check.py`, `tests/test_cv_text_paths.py`, `tests/test_blind_cv_route.py` (new).
- `app/core/leftover_check.py` (new): the check. Standard library only.
- `app/core/masking.py` (new): `mask()`, `Masked`, `Withheld`, `CandidateNotVisible`, boilerplate stripping, private rules,
  `MASK_RULES_VERSION = "m1"`.
- `app/config/tenants.py`: `masking` profile per tenant (D1).
- `app/core/events.py`: `cv_masked`, `cv_mask_withheld`, `MASK_PURPOSES`, `MASK_RULES_VERSIONS`, `LEFTOVER_CODES`.
- `app/web/pool.py`: `GET /candidates/{candidate_id}/blind` (the CV tab's `get_profile` check, then `mask()`).
- `app/web/templates/blind_cv.html` (new), `app/web/templates/candidate.html` (one link on the CV tab).
- `scripts/proof_08.sh` (new). `CLAUDE.md` Telemetry list (C-08-004).
- Reused, not changed: `tests/conftest.py` (`client`, `login`, `fresh_db`, `import_fixtures`, `upload_ok`, `run_worker`,
  `l9_record`), `tests/pii_scan.py`, `tests/scan_logs.py`, `app/web/access_log.py`.

## Order and risks
0. **Step 0** — risk: someone runs `docker compose` on `main` while the full-app stack is up (ports clash). The CLAUDE.md
   line says to `down` first. Docker isn't running right now (OrbStack), so nothing has touched either project yet.
1. **C-08-001 tests fail first** — risks: the route crawl makes real POSTs (Confirm, the lock toggle, the simulators); it
   uses `fresh_db` per group. The expected route classes are checked against the running code here: any difference is a STOP.
2. **C-08-002 the check** — risk: shared rules creep in; the AST test forbids any import from `app`.
3. **C-08-003 the masker rules** — risks: Python `re` and Vietnamese (`\w` covers it; `đ` folded by hand); determinism (sorted
   rule sets, regexes compiled once); `test_no_core_branching.py` (labels are not tenant words; the profile comes from config).
4. **C-08-004 `mask()`** — risk: the PII scan in `fresh_db` (events must hold ids, counts and codes only).
5. **C-08-005 route, template, link** — risk: the template change; every proof 01–07 is rerun at C-08-006.
6. **C-08-006 `proof_08.sh`** — risk: latency on a cold process; 40 views and nearest-rank p95 from `events`.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-08-001 | Acceptance tests from SPEC-08, `cases.json`, `cv_pii_board.py`, pinned fixture hashes (fail first) | all | Tests run and fail for the right reason (module or route missing); `test_existing_fixtures_unchanged` passes; route classes match | done | opus |
| C-08-002 | `app/core/leftover_check.py` | 05, 06 | `tests/test_leftover_check.py` passes | done | opus |
| C-08-003 | Masker rules + tenant profile + boilerplate stripping | 02, 03, 04, 07 | Rule tests for CV-PII-01…18 pass; 121 fixtures: 0 withheld, over-masked ≤ 16 | done | opus |
| C-08-003b | Review fixes: accents, handles, phones (normalise), labels, dash, email local part, employer section, IPv4 and date ranges; per-kind over-mask counts | 02, 03, 05, 06 | Rule tests for CV-PII-01…26 and `test_fixture_rates` (per tenant and kind) pass | done | opus |
| C-08-004 | `mask()`: RLS read, known values, check, events, typed result; CLAUDE.md events | 01, 05, 09, 12 | `tests/test_masking.py` passes; PII scan passes | done | opus |
| C-08-005 | Blind route, `blind_cv.html`, CV-tab link; browser checks | 01, 08, 13 | `test_blind_cv_route.py` and `test_cv_text_paths.py` pass | done | opus |
| C-08-006 | `proof_08.sh`, latency, reruns of proofs 01–07 and the full suite | 10, 11 | `PROOF-08: N PASS / 0 FAIL`; p95 ≤ 50 ms; each `PROOF-0N: … / 0 FAIL`; pytest `0 failed, M passed` | done | opus |

## Trace check
- [x] Every AC has at least one card (AC-08-01…13).
- [x] Every card names its ACs.
- [x] C-08-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md: no new dependency, service or migration; one entry
      point; profile in `tenants.py`; outbound adapters untouched.
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py` passes).

## Human checks
### C-08-005 Blind route (steps: `docs/plan/cards/C-08-005.md`, "Human checks")
- **H-08-005-1** As the Carbon Bank recruiter, open a candidate's CV tab and click "Blind CV": placeholders, no name or contacts, no page markers. ACs: AC-08-01, AC-08-03.
  Result: PASS (Hoang, Dec 7)
- **H-08-005-2** As Pod A, upload the CSV from `docker compose -p ats-fullapp exec -T app python scripts/cv_pii_board.py --tenant silico > cv_pii.csv` on the Imports page, open CV-PII-16's blind CV: only "This CV couldn't be masked safely, so it isn't shown. Nothing was shared." ACs: AC-08-05.
  Result: PASS (Hoang, Dec 7)

## PROOF log
Run Dec 7 on `feat/08-blind-cv` after the latency change (words folded once per call, no cache; `test_nothing_outlives_mask`;
proof_08 step 6b). Proofs via `scripts/run_proofs.sh` (each resets the demo DB); suite as
`pytest -rN --no-header -p no:randomly -o addopts="" -q` in the app container. No migration in row 08
(`docker-compose.yml` has no `MIGRATIONS_MAX`).

| Check | Raw final line | Counted lines |
| --- | --- | --- |
| Full suite | `960 passed, 1 warning in 120.15s (0:02:00)` (0 failed; the warning is FastAPI's, backlog B-13) | |
| `scripts/proof_08.sh` | `PROOF-08: 78 PASS / 0 FAIL` · `PROOF-08 live checks: ALL PASS` | 78 PASS, 0 FAIL |
| `scripts/proof_01.sh` | `PROOF-01 live checks: ALL PASS` | 61 PASS, 0 FAIL |
| `scripts/proof_02.sh` | `PROOF-02 live checks: ALL PASS` | 63 PASS, 0 FAIL |
| `scripts/proof_03.sh` | `PROOF-03 live checks: ALL PASS` | 129 PASS, 0 FAIL |
| `scripts/proof_05.sh` | `PROOF-05 live checks: ALL PASS` | 27 PASS, 0 FAIL |
| `scripts/proof_06.sh` | `PROOF-06: 34 PASS / 0 FAIL` · `PROOF-06 live checks: ALL PASS` | 37 PASS lines (its counter skips 3 log-scan lines), 0 FAIL |
| `scripts/proof_07.sh` | `PROOF-07: 78 PASS / 0 FAIL` · `PROOF-07 live checks: ALL PASS` | 78 PASS, 0 FAIL |

Latency (proof_08, cv_masked.latency_ms from `events`):
- `latency: n=40 p95=4.19 ms (nearest rank; median 4.08, max 4.31) on the largest fixture CV (2666 characters)`
- `latency: n=40 p95=39.28 ms (nearest rank; median 38.21, max 40.23) on the long CV (28078 characters)`
- Before the change the long CV measured p95 72.97 ms in-process (n=40); the first proof_08 run after it gave 42.69 ms.

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-08-01 | pass | `test_cv_text_paths.py` (6 passed: every route classified, masked routes return `mask()`'s text, private rules only in masking.py); human checked: H-08-005-1 PASS (Hoang, Dec 7) |
| AC-08-02 | pass | `test_fixture_cvs_mask_clean`, `test_fixture_rates` (0 withheld, CB `[NAME]` 16), `test_existing_fixtures_unchanged`; proof_08 §5 (100 demo CVs masked, 0 withheld, 0 not-200), §8 (6/6 pins) |
| AC-08-03 | pass | `test_cv_pii_case`, `test_rules_on_case`; proof_08 §3 (every case: planted left 0, placeholders met); human checked: H-08-005-1 PASS (Hoang, Dec 7) |
| AC-08-04 | pass | `test_silico_keeps_salary_lines`, `test_carbon_bank_keeps_employer_names`, `test_tenant_profile_salary_and_employers`, `test_profile_comes_from_the_tenant_not_the_request`; proof_08 §3, §4 (profile asked in query, header and cookie: ignored) |
| AC-08-05 | pass | `test_cv_pii_masker_miss`, `test_withheld_page`; proof_08 §3 (withheld 16, 18, 30; reasons leftover_digits, leftover_money, leftover_name_part); human checked: H-08-005-2 PASS (Hoang, Dec 7) |
| AC-08-06 | pass | `test_leftover_check.py` (92 passed: `test_is_independent` AST, `test_catches_each_kind`, `test_check_alone_on_planted_items`) |
| AC-08-07 | pass | `test_mask_is_deterministic`, `test_rules_deterministic_across_processes`; proof_08 §5 (CV-PII-01 twice, same SHA-256); the latency change left 620 mask + check outputs byte-identical (one SHA-256 before and after) |
| AC-08-08 | pass | `test_blind_requires_a_session`, `test_other_tenant_gets_404`, `test_exec_band_l9`; proof_08 §1 (no cookie 401, bad JWT 401, other tenant 404, L9 as recruiter 404, as HR exec 200) |
| AC-08-09 | pass | `test_mask_events_are_counts_and_codes`, `test_blind_access_log_is_the_route_template`; proof_08 §7 (allowed keys only; planted values 0 in events, outbox, logs; scan_logs 0 found over 1140 personal values; access log template only, 0 raw blind paths) |
| AC-08-10 | pass | proof_08 §6 and §6b (both latency lines above, p95 ≤ 50 ms); `test_nothing_outlives_mask` (no cached function, no module-level string added by a `mask()` call; fails with an `lru_cache`, a module-level dict or a mutable default planted, Dec 7) |
| AC-08-11 | pass | proofs 01, 02, 03, 05, 06, 07 unchanged and passing (table above); full suite 0 failed; `test_no_core_branching.py` 6 passed |
| AC-08-12 | pass | `test_mask_returns_typed_result`, `test_mask_withholds_when_the_check_fails`, `test_mask_reads_through_the_callers_connection` |
| AC-08-13 | pass | `test_same_read_check_as_cv_tab`; proof_08 §1 (5 personas x 5 kinds, 25 pairs, 0 differ; another Silico pod 200 as on the CV tab) |

Break-it attempts (personal data and access): no cookie and a bad JWT (401); another tenant's id, an unknown id, `not-a-uuid`
and `exec_band_L9` as a recruiter (404, same as the CV tab); the masking profile asked for in query, headers and a cookie
(ignored); events, outbox and `docker compose logs` scanned for every planted and demo personal value (0).

Known limits (SPEC-08 "Known limits added at SPEC"): wrong-tone-mark misspellings and lone lowercase names are neither
masked nor flagged; lone name parts that are common words are over-masked (16 tokens in 8 of 121); salary with no cue word
relies on luck; a business amount phrased like pay can be held back; H-D6 (withheld ≤ 5%) stays projected; a plain-stored
name whose accented form never appears holds the CV back (CV-PII-30); a lone middle name stays visible; employers under an
unknown heading stay visible; the check can't see employers, referee lines or unlabelled addresses; the label detector
reads label lines only. Also: a CV longer than the 28,078-character long CV is unmeasured until a pilot.
