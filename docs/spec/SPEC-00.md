# SPEC-00: Foundation (stack, tenancy, RLS, ports, seed)

**Status:** Proof  <!-- Draft → Approved → Building (C-00-00X) → Proof → Done -->
**Intent:** INTENT-00 · **Mode:** fast lane (INTENT + SPEC in one STOP)

**Change (Dec 3, Hoang, during C-00-008):** contacts are stored readable, not hashed. `candidates` keeps the
email and phone as entered plus `email_norm` / `phone_norm` (unique per tenant), under tenant RLS. PII never leaves
the DB (events, logs, payloads, errors). Affects FR-00-12, *Data*, *Security*, AC-00-13; adds AC-00-18.

**Change (Dec 3, Hoang, during PROOF):** `emit()` is an allowlist per event (keys and types), not a PII-key
blocklist, and AC-00-18 searches for the real seeded values instead of `@` / `+84`. Affects FR-00-11, AC-00-12,
AC-00-18. Built as card C-00-011.

Versions checked on 2026-12-03 (see *Research*). Rules in CLAUDE.md win over anything here.

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-00-01 | `docker compose up --build` starts `db`, a one-shot `init`, `app` (:8000) and `worker`. `init` runs `python -m app.seed`, which applies pending migrations idempotently and seeds only if the DB is empty, so a restart never wipes data. `app` and `worker` start only after `init` succeeds. | OUT-00-01 |
| FR-00-02 | `python -m app.seed` applies pending migrations and seeds only if the DB is empty. Resetting is deliberate: `python -m app.seed --reset` drops and recreates the schema, applies every migration and loads the same seed every time. | OUT-00-01 |
| FR-00-03 | Four DB roles: `postgres` (superuser; used only by migrate and seed), `pragmati_owner` (NOLOGIN; owns every table), `pragmati_app` (LOGIN, NOSUPERUSER, NOBYPASSRLS, owns nothing; used by app, worker and tests; **no grants on `sim_*`**), `sim_role` (LOGIN, NOSUPERUSER, NOBYPASSRLS, owns nothing; grants on `sim_*` only; used by the simulator routers). Adapters reach the simulators over HTTP (httpx), never through the database. | OUT-00-02 |
| FR-00-04 | Every tenant table has `tenant_id`, `ENABLE` + `FORCE ROW LEVEL SECURITY`, and a policy reading `current_setting('app.tenant_id', true)`. `pod_notes` also matches `app.pod_id`. `candidates` hides `confidentiality_tier = 'exec_band_L9'` unless `app.role = 'hr_exec'`. | OUT-00-02 |
| FR-00-05 | The picker offers 5 personas and issues a dev JWT (HS256, PyJWT, claims `tenant_id`, `pod_id`, `role`, `persona`, `iat`, `exp` = 8 h) in an HttpOnly cookie. | OUT-00-02 |
| FR-00-06 | Every protected request verifies the JWT, opens one connection as `pragmati_app`, starts a transaction and sets `app.tenant_id`, `app.pod_id`, `app.role` with `set_config(name, value, true)` (the parameterised form of `SET LOCAL`). A missing, invalid or expired token gets `401` and no query runs. | OUT-00-02 |
| FR-00-07 | `GET /` shows who you are, the pod notes RLS returns, and the candidates RLS returns (count, plus the `exec_band_L9` row when visible). The persona picker is in the header of every page. | OUT-00-02 |
| FR-00-08 | Ports as interfaces (`typing.Protocol`) in `app/ports/`: `HcmDirectoryPort`, `HiringEventsPort`, `ApprovalPort`. `ScoringPort` and `StoragePort` are documented in `app/ports/__init__.py` as "not built here" (no code differs per client). | OUT-00-03 |
| FR-00-09 | `app/config/tenants.py` maps each tenant to its pods, its personas and the adapter *names* per port (as strings; adapters arrive in rows 01–03). | OUT-00-03 |
| FR-00-10 | `tests/test_no_core_branching.py` fails if any tenant id, tenant display name, or `carbon` / `silico` appears in `app/core/` (case-insensitive). | OUT-00-03 |
| FR-00-11 | `app/core/events.py` `emit(conn, event_name, ui_trigger, properties)` writes one `events` row with `tenant_context` taken from the session settings. **Allowlist, not blocklist:** each `event_name` has a fixed set of allowed keys, each with a type: `id` (a UUID string), `count` (int 0–1,000,000), `latency_ms` (0–3,600,000), `duration_sec` (0–86,400), or `code` (a string from a fixed list: reason codes, board names, pod ids). An unknown event, an unknown key, a wrong type, an out-of-range number or a free-text value raises `ValueError`. `ui_trigger` must be a lower-case snake_case identifier. Rows 01–03 extend the allowlist in `events.py` deliberately, in their own SPEC. | OUT-00-01 |
| FR-00-12 | `app/core/identity.py`: `normalize_email` (trim, lower-case) and `normalize_phone_vn` (to E.164 `+84…`). The seed stores each contact as entered plus its normalized copy. Row 01 reuses these for dedupe. | OUT-00-01 |
| FR-00-13 | `app/worker.py` runs as its own service: it logs a heartbeat every 5 s and exits 0 on SIGTERM. Row 01 adds the outbox loop. | OUT-00-01 |
| FR-00-14 | htmx 4.0.2 is vendored at `app/web/static/htmx-4.0.2.min.js` and loaded by the base template. Its SHA-256 is recorded in the README. Nothing in 00 uses `hx-*` yet. | OUT-00-01 |
| FR-00-15 | Board fixtures in `fixtures/` and the DB seed match CLAUDE.md *Seed data*, plus the decisions under *Data → Seed*. | OUT-00-01 |

## Data
Migrations are plain SQL in `db/migrations/NNN_name.sql`, applied in order by `app/db/migrate.py` and recorded in
`schema_migrations`. They run as `postgres` under `SET ROLE pragmati_owner`, so the owner role owns the objects. Grants
to `pragmati_app`: SELECT, INSERT, UPDATE and DELETE on the ATS tables, plus USAGE on their sequences; nothing on `sim_*`. Grants to `sim_role`: the same on `sim_*` only. This row creates only the tables
it seeds. `import_jobs`, `import_rows` and `outbox` arrive in row 01's migration, and `sim_webhook_log` in row 03's.

| Table | Key columns (00) | RLS |
| --- | --- | --- |
| `branches` | `tenant_id`, `code` (PK together), `name` | tenant |
| `candidates` | `id` uuid, `tenant_id`, `full_name`, `email`, `phone` (as entered), `email_norm`, `phone_norm` (normalized), `skills` text[], `seniority`, `cv_text`, `availability` (`assigned` / `available` / null for Carbon Bank), `available_from` date, `confidentiality_tier` (`standard` / `exec_band_L9`, default `standard`), `consent_at`, `created_at`, `updated_at`; unique (`tenant_id`, `email_norm`) and (`tenant_id`, `phone_norm`) where not null (the dedupe keys) | tenant AND (tier = `standard` OR role = `hr_exec`) |
| `candidate_sources` | `id`, `tenant_id`, `candidate_id`, `board` (`itviec` / `topdev` / `linkedin` / `seed` / `bench_erp`), `external_ref`, `seen_at` | tenant |
| `pod_notes` | `id`, `tenant_id`, `pod_id`, `candidate_id` (nullable), `body`, `created_at` | tenant AND pod |
| `submittals` | `id`, `tenant_id`, `candidate_id`, `pod_id`, `status` (`active` / `withdrawn` / `placed`), `contacted_at`, `created_at`; unique (`candidate_id`, `pod_id`) where `status = 'active'` | tenant |
| `hires` | `id`, `tenant_id`, `candidate_id`, `national_id`, `branch_code`, `start_date`, `status` (text, default `accepted`; row 02 adds its states), `created_at` | tenant |
| `events` | `id` bigserial, `tenant_id`, `event_name`, `ui_trigger`, `tenant_context` jsonb, `properties` jsonb, `ts` | tenant |
| `sim_peoplecore_workers` | `national_id` PK, `full_name`, `branch_code` | no RLS; `sim_role` only (`pragmati_app` has no grants): the PeopleCore simulator's own table |
| `sim_bench_engineers` | `erp_id` PK, `full_name`, `skills`, `seniority`, `current_client`, `rolloff_date`, `rolled_off` bool | no RLS; `sim_role` only: the Bench ERP simulator's own table |
| `sim_settings` | `key` PK, `value` jsonb (`payroll_lock_override` = `auto`) | no RLS; `sim_role` only |

**Tenants, pods, personas** (in `app/config/tenants.py`):
| Persona | `tenant_id` | `pod_id` | `role` |
| --- | --- | --- | --- |
| CB recruiter | `carbon_bank` | `cb-ta` | `recruiter` |
| CB HR exec | `carbon_bank` | `cb-ta` | `hr_exec` |
| Silico Pod A / B / C | `silico` | `pod-a` / `pod-b` / `pod-c` | `recruiter` |

**Seed** (deterministic, fixed random seed; every value obviously fake):
- Fixtures, written once by `scripts/make_fixtures.py` and committed:
  - `fixtures/itviec_export.json` (~22 rows; Vietnamese field names `ho_ten`, `email`, `so_dien_thoai`, `ky_nang`, `cv_text`).
  - `fixtures/topdev_export.csv` (~20 rows).
  - `fixtures/linkedin_export.csv` (~20 rows; `First Name` / `Last Name` style headers).
  - About 10 people appear on 2–3 boards, with the email in different case or the phone in a different format
    (`09…`, `+84 9…`, `84-9…`). 2 rows have no name and no email or phone.
  - Every row has a bilingual VN/EN `cv_text` of 4–9 "pages" separated by `--- Trang N / Page N ---`.
  - Field shapes are documented in the README. Zipping the ITviec export is row 01's job.
- DB, Carbon Bank:
  - 42 branches (`CB-HN-01` …).
  - **15 candidates already in the pool, 5 of whom also appear in the fixtures**, so clinic task 1 can answer
    "how many are new" (a decision, see the STOP).
  - 1 `exec_band_L9` candidate.
  - 3 hires with status `accepted`: valid; an 11-digit CCCD; and a valid one kept for the lock demo.
  - 30 `sim_peoplecore_workers`.
  - CCCDs start with `999`, names follow a "Test" pattern, emails are `…@example.vn` and phones come from the
    `+84 900 000 …` range.
- DB, Silico:
  - 40 engineers (source `bench_erp`) and the same 40 in `sim_bench_engineers`.
  - 5 have a `rolloff_date` but are still `assigned` in the ATS. One is the **Senior Go engineer**, and no other
    Senior Go engineer is `available`, so clinic task 3 has exactly one answer after the roll-off.
  - Some active submittals, including 1 engineer active in both `pod-a` and `pod-b`.
- Both: one note per pod (`cb-ta`, `pod-a`, `pod-b`, `pod-c`), e.g. "CONFIDENTIAL Pod A: client budget 9k/mo".

## Flows
1. **Start:** `db` becomes healthy (`pg_isready`). `init` runs `python -m app.seed`, which creates the roles if missing,
   applies pending migrations and seeds only if `candidates` is empty. Then `app` and `worker` start. A restart keeps
   all data; only `python -m app.seed --reset` wipes it.
2. **Pick a persona:** `GET /login` shows the picker. `POST /login` with `persona=silico_pod_a` sets the cookie and
   returns `303 → /`.
3. **Protected page:** the token is verified, then connect as `pragmati_app` → `BEGIN` → `set_config` ×3 → queries
   (RLS filters them) → `COMMIT` → close.
4. **Switch persona:** the header picker posts to `/login` again, the cookie is replaced, and the same `GET /` now
   returns the other pod's note.
5. **Failure:** no cookie, a bad signature, `alg: none` or an expired token → `401`, and the body is the picker page.
   No DB connection is opened.

## API contract
| Method + path | Auth | Request | Responses |
| --- | --- | --- | --- |
| `GET /healthz` | none | – | `200 {"ok": true}` |
| `GET /login` | none | – | `200` picker HTML |
| `POST /login` | none | form `persona` (one of the 5 keys) | `303 Location: /` + `Set-Cookie: pragmati_session=…; HttpOnly; SameSite=Lax; Path=/`; unknown persona → `400` |
| `POST /logout` | none | – | `303 Location: /login`; cookie cleared |
| `GET /` | JWT cookie | – | `200` HTML (persona, visible notes, visible candidates); `401` picker HTML when there is no valid token |
| `GET /static/…` | none | – | vendored htmx |

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Unknown persona key | now | `400`, no cookie set |
| Tampered, `alg: none`, expired or wrong-secret JWT | now | `401`; PyJWT decodes with `algorithms=["HS256"]` and requires `exp` |
| JWT with valid signature but unknown tenant / pod / role combo | now | `401` (checked against `tenants.py`) |
| No `app.tenant_id` set (e.g. a bug skips the dependency) | now | RLS returns zero rows (fail closed) |
| Two personas at once (two browsers, concurrent requests) | now | Settings are transaction-local on a per-request connection, so nothing bleeds; tested by alternating requests |
| App connects as owner or superuser by mistake | now | Test asserts `pragmati_app` is not super, has no BYPASSRLS, owns no table, and every tenant table has `relforcerowsecurity` |
| Seed run twice / container restart | now | `app.seed` on a seeded DB changes nothing; `--reset` twice gives the same end state |
| App code reads a simulator table directly | now | `permission denied` for `pragmati_app`; adapters must call the simulator over HTTP |
| Running pytest during the clinic | now | Tests use a separate database `pragmati_test` on the same server, so demo data isn't wiped |
| DB not ready when the app starts | now | Compose healthcheck + `depends_on` conditions |
| PII in event properties | now | `emit` raises |
| Dedupe and import duplicates | later (01) | – |
| Payroll lock and other time rules | n/a (02) | – |

## Security
- The picker is a dev stub: anyone can choose any persona. That is deliberate and documented. RLS, not the UI, is
  what is being proven.
- `DEV_JWT_SECRET`, `POSTGRES_PASSWORD` and `APP_DB_PASSWORD` come from the environment. Compose has obvious dev
  defaults, and `.env` is git-ignored.
- SQL is always parameterised. GUCs are set with `set_config(%s, %s, true)`, never with string-built `SET LOCAL`.
- The seed and migrations are the only code that connects as `postgres`. Nothing that serves a request does.
- Simulator boundary: the simulator routers connect as `sim_role`, and the ATS connects as `pragmati_app`. Neither can
  read the other's tables, so the only way across is HTTP, the same as with the real PeopleCore and Bench ERP.
- **PII never leaves the database:** no email, phone, name, national ID or CV text in `events.properties`, logs,
  webhook payloads or error messages; use `candidate_id`. Contacts are readable inside the DB only to the tenant that
  owns the row (RLS). The National ID lives only in `hires` and the PeopleCore simulator.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-00-01 | From a clean checkout, `docker compose up --build`: `GET /healthz` → 200; `worker` is running and logging heartbeats; seed counts are present | FR-00-01, FR-00-13 |
| AC-00-02 | `python -m app.seed` on a seeded DB → no row counts change (a restart keeps data); `python -m app.seed --reset` twice → identical row counts per table | FR-00-01, FR-00-02 |
| AC-00-03 | `pragmati_app` and `sim_role`: `rolsuper = false`, `rolbypassrls = false`, own zero tables; every tenant table has RLS enabled **and** forced | FR-00-03, FR-00-04 |
| AC-00-04 | As `pragmati_app` with no settings: `candidates`, `pod_notes`, `hires`, `events` return 0 rows | FR-00-04 |
| AC-00-05 | Pod A persona, `GET /` → Pod A's note only. Switch to Pod B → Pod B's note only. Neither shows `cb-ta`'s note | FR-00-04, FR-00-06, FR-00-07 |
| AC-00-06 | CB recruiter does not see the `exec_band_L9` candidate; CB HR exec does | FR-00-04, FR-00-07 |
| AC-00-07 | Carbon Bank personas see no Silico candidates, and Silico personas see no Carbon Bank candidates | FR-00-04 |
| AC-00-08 | `GET /` with no cookie, a tampered token, an `alg: none` token or an expired token → 401 each | FR-00-05, FR-00-06 |
| AC-00-09 | `POST /login` with each of the 5 personas → 303 + HttpOnly cookie; an unknown persona → 400 | FR-00-05 |
| AC-00-10 | 50 alternating Pod A / Pod B requests in parallel: every response shows only its own pod's note | FR-00-06 |
| AC-00-11 | `test_no_core_branching` passes, and fails when a file containing `silico` is planted in `app/core/` | FR-00-09, FR-00-10 |
| AC-00-12 | `emit("pool_search", …, {latency_ms, pods_covered, results})` writes a row whose `tenant_context` matches the persona. It raises on: an unknown event; an unknown key (`phone`, `x`); a non-UUID id (`"0900000104"`); a count holding a phone number (`900000104`); a reason not in the code list; a nested object; a ui_trigger that isn't snake_case | FR-00-11 |
| AC-00-13 | `normalize_phone_vn("0901 234 567") == normalize_phone_vn("+84901234567") == "+84901234567"`; emails are trimmed and lower-cased; every seeded candidate has `email_norm = normalize_email(email)` and `phone_norm` in E.164; unique indexes on (`tenant_id`, `email_norm`) and (`tenant_id`, `phone_norm`) exist; no hash columns | FR-00-12 |
| AC-00-14 | Seed matches the brief: 3 fixture files with ~60 rows, ~10 cross-board people, 2 rows with no name or contact; 40 Silico engineers, 5 roll-off-able including exactly one Senior Go; 1 engineer active in two pods; 3 accepted hires (one with an 11-digit CCCD); one note per pod; all emails `@example.vn` | FR-00-15 |
| AC-00-15 | The htmx file's SHA-256 equals the README value, and the base template references the versioned path | FR-00-14 |
| AC-00-16 | `ports` imports cleanly and `tenants.py` names an adapter for every built port of each tenant | FR-00-08, FR-00-09 |
| AC-00-17 | As `pragmati_app`, `SELECT` from `sim_peoplecore_workers` (and every other `sim_*` table) fails with permission denied. As `sim_role`, `SELECT` from `candidates` also fails | FR-00-03 |
| AC-00-18 | Run last in the suite, after the demo-flow tests: collect every seeded name, email, phone (as entered, `phone_norm` and digits only) and national ID. Search the text of `events` (all columns) and of every stored outbound payload that exists (`outbox.payload` from row 01, `sim_webhook_log.payload` from row 03; the PeopleCore hand-off request is excluded, see SPEC-02) for each value. Fail on any match; the scanner catches a planted ITviec-format phone. No digit-run regex (timestamps and IDs would trip it) | FR-00-11 |

## Research (2026-12-03)
- **Python 3.15.2:** released, and the `python:3.15.2-slim` tag is listed on Docker Hub. cp315 Linux aarch64 wheels
  exist for `psycopg-binary` 3.3.9 and `pydantic-core` 2.50.5. FastAPI, uvicorn, httpx, PyJWT, Jinja2 and pytest are
  pure Python. So no source builds are expected (CLAUDE.md: stop and tell Hoang if one happens).
- **htmx 4.0.2:** on npm under the `next` tag (`latest` is still 2.0.11), and the jsDelivr URL in CLAUDE.md returns 200.
- **Postgres 18 image:** `PGDATA` is `/var/lib/postgresql/18/docker`, so the volume mounts at `/var/lib/postgresql`
  (matches CLAUDE.md).
- Sources: [python.org 3.15.2](https://www.python.org/downloads/release/python-3152/) ·
  [Docker Hub python](https://hub.docker.com/_/python) · [PyPI psycopg-binary](https://pypi.org/project/psycopg-binary) ·
  [htmx 4.0.0 release](https://four.htmx.org/announcements/2026-08-28-htmx-4.0.0-is-released) ·
  [htmx 4 breaking changes](https://four.htmx.org/docs/whats-new-in-htmx-4) ·
  [Docker Postgres guide](https://docs.docker.com/guides/postgresql/) ·
  [docker-library/postgres PR #1259](https://github.com/docker-library/postgres/pull/1259)
