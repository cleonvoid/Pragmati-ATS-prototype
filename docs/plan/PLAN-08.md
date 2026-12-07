# PLAN-08: Blind CV and Carbon Bank masking

**Status:** Building (C-08-006 done; proofs 01–08 and the suite pass) — next: H-08-005-1/2 browser checks, then the PROOF log  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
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
  Result:
- **H-08-005-2** As Pod A, upload the CSV from `docker compose -p ats-fullapp exec -T app python scripts/cv_pii_board.py --tenant silico > cv_pii.csv` on the Imports page, open CV-PII-16's blind CV: only "This CV couldn't be masked safely, so it isn't shown. Nothing was shared." ACs: AC-08-05.
  Result:

## PROOF log
| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-08-01 | | |
| AC-08-02 | | |
| AC-08-03 | | |
| AC-08-04 | | |
| AC-08-05 | | |
| AC-08-06 | | |
| AC-08-07 | | |
| AC-08-08 | | |
| AC-08-09 | | |
| AC-08-10 | | |
| AC-08-11 | | |
| AC-08-12 | | |
| AC-08-13 | | |
