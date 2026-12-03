# PLAN-00: Foundation (stack, tenancy, RLS, ports, seed)

**Status:** Proof — next: clean start, smoke, pytest, curl + break-it, fill PROOF log
**Spec:** SPEC-00 · **Branch:** feat/00-foundation

## Context
Row 00 of ROADMAP-01. INTENT-00 and SPEC-00 are Approved (commit `31db919`, branch `feat/00-foundation`). The repo has
only docs, so there's no existing code to reuse. This plan builds the base every later row stands on: Compose, a
schema with forced RLS under a non-owner role, the `sim_role` boundary, the dev-JWT picker, ports and config, the
emit helper, fixtures and the seed. On approval it is written to `docs/plan/PLAN-00.md` plus `docs/plan/cards/C-00-00N.md`
(from the templates) and committed before any product code.

## Files that change
- `requirements.txt`: exact pins (fastapi 0.165.1, uvicorn 0.55.0, httpx 0.29.0, PyJWT 2.15.1, Jinja2 3.1.6,
  pytest 9.2.0, psycopg[binary] 3.3.9). Every one has a py3-none or cp315 aarch64 wheel (checked on PyPI).
- `Dockerfile` (`python:3.15.2-slim`, `pip install --only-binary=:all:` so a source build fails loudly) and
  `docker-compose.yml` (`db`, `init`, `app`, `worker`; volume at `/var/lib/postgresql`; `.:/code` bind mount).
- `db/migrations/001_foundation.sql` (tables), `002_rls_and_grants.sql` (policies, FORCE, grants).
- `app/settings.py` (env → DSNs for `postgres`, `pragmati_app`, `sim_role`; `DB_NAME` overridable for tests).
- `app/db/migrate.py` (create roles if missing; apply pending files under `SET ROLE pragmati_owner`; `schema_migrations`).
- `app/db/session.py` (`tenant_tx` FastAPI dependency: verify → connect as app → transaction → `set_config` ×3).
- `app/core/identity.py`, `app/core/events.py` (client-neutral).
- `app/ports/__init__.py`, `hcm_directory.py`, `hiring_events.py`, `approval.py` (Protocols only).
- `app/config/tenants.py` (tenants, pods, personas, adapter names as strings).
- `app/web/auth.py` (issue / verify JWT with PyJWT, `algorithms=["HS256"]`, `exp` required, claims checked against `tenants.py`).
- `app/main.py` + `app/web/routes.py`; `app/web/templates/{base,login,home}.html`; `app/web/static/htmx-4.0.2.min.js`.
- `app/worker.py` (heartbeat, SIGTERM → exit 0).
- `scripts/make_fixtures.py` → `fixtures/itviec_export.json`, `topdev_export.csv`, `linkedin_export.csv`.
- `app/seed.py` (`python -m app.seed` = migrate + seed if empty; `--reset` = drop schema, migrate, seed).
- `tests/conftest.py`, `tests/test_foundation_*.py`, `tests/test_no_core_branching.py`, `scripts/smoke_00.sh`.
- `README.md` (run, reset, personas, fixture field shapes, htmx SHA-256, DB roles).

## Order and risks
1. Harness and tests first, so they can fail for the right reason. Risk: the `python:3.15.2-slim` image isn't pulled
   yet. A pip source build means stop and tell Hoang (CLAUDE.md).
2. Contract stubs, then the DB (roles, schema, RLS) before any handler. Risk: an owner or superuser silently bypassing
   RLS. Mitigation: AC-00-03 asserts it, and migrations run under `SET ROLE pragmati_owner` with
   `CREATE SCHEMA public AUTHORIZATION pragmati_owner` on reset (PG 15+ revoked CREATE on `public` from PUBLIC).
3. GUCs: `current_setting('app.x', true)` is NULL in a fresh session and `''` after a transaction-local set ends.
   Both match no tenant, which fails closed. Covered by AC-00-04.
4. **Form parsing without python-multipart:** `POST /login` reads `await request.body()` with `urllib.parse.parse_qs`
   (3 lines) instead of FastAPI `Form`, which would need an unapproved dependency. Row 01's file upload will need
   python-multipart, so I'll ask at SPEC-01.
5. Fixtures: `cv_text` must contain no email or phone, or AC-00-13's "no `@` / `+84` in `candidates`" breaks.
   The generator writes contact details only in contact fields.
6. Tests use DB `pragmati_test` (created by conftest via the admin DSN; roles are cluster-wide), so pytest never
   touches the demo data.
7. Time: the block is Thu 21:30–00:30 for 10 cards. If C-00-007 starts after 23:30, I'll say so and cut fixture
   richness (fewer CV pages), not the RLS cards.

## Cards
| Card | Job | ACs | Done-check | Status |
| --- | --- | --- | --- | --- |
| C-00-001 | **Acceptance tests** for AC-00-02…17 in pytest, plus `scripts/smoke_00.sh` for AC-00-01. Minimal harness to run them: `requirements.txt`, `Dockerfile`, Compose with `db` + `app` (app runs `sleep infinity`), `conftest.py` (test DB, persona login helper, role connections) | all | `docker compose exec app pytest` runs, and every test fails on a missing module, route, role or table, never on a syntax or harness error | done |
| C-00-002 | **API contract:** `app/main.py` with the 6 SPEC routes as `501` stubs, so `/openapi.json` matches the SPEC's API table | 08, 09 (shape) | `curl :8000/openapi.json` lists `/healthz`, `/login` (GET, POST), `/logout`, `/`; the tests now fail with 501 instead of 404 | done |
| C-00-003 | **Roles, migrations, schema, RLS, grants:** `migrate.py`, `001`, `002`; roles `pragmati_owner`, `pragmati_app`, `sim_role`; ENABLE + FORCE on tenant tables; `pod_notes` by pod; `candidates` tier rule; no app grants on `sim_*` and no sim grants on ATS tables | 03, 04, 17 | `pytest -k "roles or fail_closed or sim_boundary"` passes | done |
| C-00-004 | **Core helpers:** `identity.py` (normalize email, VN phone → E.164, SHA-256) and `events.py` `emit()` with the PII guard | 12, 13 (functions) | `pytest -k "identity or emit"` passes | done |
| C-00-005 | **Config and ports:** `tenants.py` (2 tenants, 4 pods, 5 personas, adapter names), 3 Protocol ports + `__init__` doc for Scoring/Storage, `test_no_core_branching.py` (including the planted-file check) | 11, 16 | `pytest -k "core_branching or ports"` passes | done |
| C-00-006 | **Auth and tenant transaction:** `auth.py` (issue / verify), `POST /login`, `POST /logout`, `GET /login`, `tenant_tx` dependency, a `401` handler that renders the picker | 08, 09, 10 | `pytest -k "login or jwt or parallel"` passes | done |
| C-00-007 | **Fixtures:** `scripts/make_fixtures.py` (fixed random seed) writes the 3 board files: ~62 rows, ~10 cross-board people with case and phone-format variants, 2 rows with no name or contact, bilingual 4–9-page CVs, all `@example.vn`, CCCD prefix `999` | 14 (fixtures) | `pytest -k fixtures` passes; I show one row from each file | done |
| C-00-008 | **Seed:** `app/seed.py` (default: migrate + seed if empty; `--reset`), with the Carbon Bank data (42 branches, 15 existing candidates of whom 5 overlap the fixtures, L9, 3 hires, 30 PeopleCore workers) and Silico data (40 engineers + ERP mirror, 5 roll-offs incl. 1 Senior Go, collision submittals), 1 note per pod | 02, 13 (contacts stored raw + normalized), 14, 18 | `pytest -k "seed"` passes; `python -m app.seed` on a seeded DB changes no counts | done |
| C-00-009 | **Pages:** `base.html` (header picker on every page, loads `/static/htmx-4.0.2.min.js`), `login.html`, `home.html` (persona, visible notes, visible candidates + L9 row); vendor htmx from the pinned URL and record its SHA-256 | 05, 06, 07, 15 | `pytest -k "notes or exec_band or tenant_isolation or htmx"` passes | done |
| C-00-010 | **Full Compose and worker:** `init` one-shot (`python -m app.seed`), `app` (uvicorn), `worker` (`python -m app.worker` heartbeat), healthchecks, `depends_on` conditions; README | 01 | `docker compose down -v && docker compose up --build -d` then `scripts/smoke_00.sh` passes; `docker compose restart` keeps the counts | done |
| C-00-011 | **Event allowlist + real-value PII scan** (SPEC change during PROOF): `emit()` allowlist per event (UUID ids, bounded counts, latency/duration, fixed codes); AC-00-18 searches events and stored payloads for every seeded name, email, phone (3 forms) and national ID | 12, 18 | `pytest -k "emit or no_pii"` passes; the full suite passes | done |

## Trace check
- [x] Every AC has at least one card. 01→010 · 02→008 · 03, 04, 17→003 · 05, 06, 07, 15→009 · 08, 09, 10→006 · 11, 16→005 · 12→004 · 13→004, 008 · 14→007, 008 · 18→004, 008, 011 · 12→004, 011 (C-00-011 added with the Dec 3 allowlist change).
- [x] Every card names its ACs.
- [x] C-00-001 is the acceptance tests; C-00-002 sets the API contract before any handler.
- [x] Follows the Stack, Architecture and Rules in CLAUDE.md: no client names in `app/core/`, no ORM, no unapproved
  dependency (python-multipart avoided), Postgres 18 volume path, `sim_role` boundary.
- [x] No tenant names in `app/core/` (enforced by C-00-005's test from then on).

## Verification plan (PROOF)
- `docker compose down -v && docker compose up --build -d`, then `scripts/smoke_00.sh` (healthz, worker heartbeat in
  logs, seed counts).
- `docker compose exec app pytest -v`, with the real output pasted into the PROOF log.
- curl: log in as Pod A → `GET /` shows Pod A's note; Pod B → Pod B's note; no cookie → 401; tampered cookie → 401.
- Break-it attempts, logged: `alg: none` token; a validly signed token with `tenant_id=silico, pod_id=cb-ta`; `psql`
  as `pragmati_app` selecting `sim_peoplecore_workers` and `pod_notes` with no settings.
- `docker compose restart` → counts unchanged; `python -m app.seed --reset` → same counts as a fresh start.
- Human checklist (no browser tool assumed): switch Pod A → Pod B → CB recruiter → CB HR exec in the header and
  confirm the notes and the L9 candidate appear and disappear.
- PROOF log lists AC-00-01…17 with pass / fail and evidence.

## PROOF log
| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-00-01 | pass | `scripts/smoke_00.sh` after `docker compose down -v && up --build -d`: PASS (healthz, init exited 0, app + worker running, heartbeat, 56 candidates) |
| AC-00-02 | pass | `test_seed_plain_run_keeps_data`, `test_seed_reset_is_repeatable`; live: fresh=56/3/4/6, after `docker compose restart`=56/3/4/6 (probe row kept), after `--reset`=56/3/4/6 |
| AC-00-03 | pass | `test_roles_*` (12 tests): both roles not super, no BYPASSRLS, own 0 tables; 7 tenant tables RLS enabled+forced |
| AC-00-04 | pass | `test_fail_closed_*`; live psql as pragmati_app with no settings: pod_notes 0, candidates 0 |
| AC-00-05 | pass | `test_notes_only_own_pod` ×4, `test_notes_switch_pod_a_to_pod_b`; curl: Pod A → only "CONFIDENTIAL Pod A", Pod B → only "CONFIDENTIAL Pod B" |
| AC-00-06 | pass | `test_exec_band_*` (page + DB); curl: CB recruiter 15 visible, L9 name 0 times; CB HR exec 16 visible, L9 name shown |
| AC-00-07 | pass | `test_tenant_isolation_db` ×2 (6 tables each), `test_tenant_isolation_page_counts` (15 / 16 / 40) |
| AC-00-08 | pass | `test_jwt_*` (6); curl: no cookie 401, tampered 401, alg none 401, expired 401, validly signed silico+cb-ta 401 |
| AC-00-09 | pass | `test_login_*` (8): 5 personas → 303 + HttpOnly SameSite=Lax cookie, 8 h exp; unknown → 400; curl persona injection `silico_pod_a' or '1'='1` → 400 |
| AC-00-10 | pass | `test_parallel_requests_do_not_bleed`: 50 alternating Pod A/B requests over 10 threads, 0 leaks |
| AC-00-11 | pass | `test_core_branching_none_in_app_core`, `test_core_branching_check_catches_a_planted_name` |
| AC-00-12 | pass | `test_emit_writes_tenant_context_from_session`, `test_emit_rejects_anything_not_allowlisted` ×11, `test_emit_accepts_every_allowlisted_shape` |
| AC-00-13 | pass | `test_identity_*` (4), `test_seed_contacts_readable_and_normalized` (raw + norm, E.164, unique indexes, no hash columns) |
| AC-00-14 | pass | `test_fixtures_*` (5): 62 rows, 10 cross-board people, 2 malformed, 4–9 bilingual pages; `test_seed_carbon_bank`, `_overlaps_fixtures` (5), `test_seed_silico`, `test_seed_one_confidential_note_per_pod` |
| AC-00-15 | pass | `test_htmx_*` (2): SHA-256 `fd25ba3f…aabd` in README, served at /static, loaded by base template; file contains "4.0.2" |
| AC-00-16 | pass | `test_ports_are_protocols`, `test_ports_tenants_name_an_adapter_per_built_port` |
| AC-00-17 | pass | `test_sim_boundary_*` (8); live psql: pragmati_app → "permission denied for table sim_peoplecore_workers"; sim_role → "permission denied for table candidates" |
| AC-00-18 | pass | `test_zz_no_pii_*` (10): 0 seeded names/emails/phones (6 forms)/national IDs in events; 8 planted forms each caught. Only `events` exists to scan in row 00; outbox / hand-off / webhook payloads are scanned once rows 01–03 create them |

**Full suite (clean volume):** `docker compose exec app pytest` → `96 passed, 1 warning in 0.81s`. The warning is Starlette's
`StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead`.

**Break-it notes.** Refused, as they should be: every forged or broken token, persona injection, app role reading `sim_*` or
`ALTER TABLE pod_notes DISABLE ROW LEVEL SECURITY` ("must be owner"), sim role reading ATS tables. Known limit, by design:
anyone holding the `pragmati_app` DB password can `SET app.tenant_id` in psql and read that tenant. RLS guards against app bugs;
the access boundary is JWT → app. Real auth is out of scope.

**Human checklist (no browser tool was used):**
1. `docker compose up --build`, open http://localhost:8000: you get the picker and a 401 page, with no data.
2. Pick *Silico · Pod A*: you see only "CONFIDENTIAL Pod A: client budget 9k/mo" and "Candidates visible: 40".
3. Switch to *Pod B* in the header: Pod A's note is gone and Pod B's appears.
4. Switch to *Carbon Bank · Recruiter*: 15 candidates, no "Restricted" section, no Vũ Minh Khải.
5. Switch to *Carbon Bank · HR exec*: 16 candidates and a "Restricted" table with Vũ Minh Khải (exec_band_L9).
6. Sign out, then reload /: 401 and the picker.
7. `docker compose restart`, reload: still logged in, same data.
