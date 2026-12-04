# Pragmati ATS prototype (Artifact 10)

Three recruiting flows for two fictional clients, **Carbon Bank** (a bank) and **Silico** (an offshore
engineering firm), on a real backend: Postgres row-level security, Postgres as the queue, and signed webhooks.
Every outside system is a mock, and everything in the data is fake. Build order: `docs/roadmap/ROADMAP-01.md`.
Rules: `CLAUDE.md`. How we work: `docs/WORKFLOW.md`.

> Status: rows 00 (foundation), 04 (event console) and 01 (shared pool: import, search, profile, notes) are built.
> Rows 02 and 03 add the payroll-safe hand-off and the Bench ERP flows. This README grows with each row.

## Run it

```bash
docker compose up --build          # db → init (migrate + seed if empty) → app on http://localhost:8000 + worker
```

Open http://localhost:8000 and pick a persona in the header.

| Command | What it does |
| --- | --- |
| `docker compose up --build` | Starts everything. `init` applies migrations and seeds **only an empty DB**, so a restart never wipes data. |
| `docker compose exec app python -m app.seed --reset` | Wipes the schema and reloads the seed. Deliberate only. |
| `docker compose exec app pytest` | Runs the tests against a separate database, `pragmati_test`, so the demo data is untouched. |
| `scripts/smoke_00.sh` | From the host, after `up`: checks health, the services, the worker heartbeat and the seed. |
| `docker compose logs --no-color app worker \| docker compose exec -T app python tests/scan_logs.py` | Checks the container logs for any name, email, phone or national ID in the demo DB (counts only; exit 0 = clean). |
| `docker compose exec app python scripts/make_fixtures.py` | Regenerates every fixture (deterministic; the output is committed). |

Services: `db` (Postgres 18.6), `init` (one-shot), `app` (FastAPI + uvicorn, :8000), `worker` (the outbox loop; it logs a heartbeat every 5 s).

## Personas (dev JWT stub, not real auth)

The header picker issues an HS256 JWT in an HttpOnly cookie (`pragmati_session`, 8 h). Anyone may pick anyone;
what is being proven is that **the database**, not the page, decides what each persona sees.

| Persona | tenant | pod | role | Sees |
| --- | --- | --- | --- | --- |
| Carbon Bank · Recruiter | `carbon_bank` | `cb-ta` | `recruiter` | 15 candidates after the seed, the CB Talent note |
| Carbon Bank · HR exec | `carbon_bank` | `cb-ta` | `hr_exec` | 16 after the seed (adds the `exec_band_L9` candidate) |
| Silico · Pod A / B / C | `silico` | `pod-a` / `pod-b` / `pod-c` | `recruiter` | 40 engineers, **only their own pod's** note |

No cookie, a tampered one, an expired one or an `alg: none` one → `401` and the picker. There is never a default tenant.

## Event console (Artifact 12)

Every signed-in page has a right-hand panel that polls `GET /events/recent` every 2 s (htmx 4:
`hx-trigger="load, every 2s"`) and shows the newest 20 events for **your tenant** as JSON: `event_name`, `ui_trigger`,
`tenant_context` and `properties`, with times in ICT. Events are tenant-scoped by RLS, not pod-scoped: they hold no PII,
only IDs and counts. `emit()` (`app/core/events.py`) accepts only allowlisted keys per event, and a test searches
events for every seeded name, email, phone and national ID. Signed out, the endpoint returns a one-line `401` fragment.
Row 01 emits `import_started`, `import_completed`, `import_failed`, `import_row_discarded`, `pool_search`, `pod_note_added` and
`contact_logged`. The console redacts at read time and never changes what is stored: another pod's id shows as `another-pod`, and a
candidate id you can't read (the `exec_band_L9` one, or an unknown id) shows as `hidden`.

## Database roles and RLS

| Role | Used by | Can do |
| --- | --- | --- |
| `postgres` | migrations and the seed only | everything (superuser) |
| `pragmati_owner` | nobody (NOLOGIN) | owns every table |
| `pragmati_app` | the web app, tests | ATS tables only, always under RLS (not superuser, no BYPASSRLS, owns nothing) |
| `pragmati_worker` | the worker only | the same tables, and the only role RLS honours `app.role = 'system'` for (see "The worker" below) |
| `sim_role` | the simulators (rows 02–03) | `sim_*` tables only |

Each request opens a transaction as `pragmati_app` and sets `app.tenant_id`, `app.pod_id` and `app.role` with
`set_config(..., true)` (= `SET LOCAL`). Policies (`db/migrations/002_rls_and_grants.sql`): every ATS table is filtered by
tenant, `pod_notes` also by pod, and `candidates` hides `exec_band_L9` unless the role is `hr_exec`. RLS is **forced**, and
with no settings the app sees zero rows. The app role has no grants on `sim_*`, so adapters must reach the simulators over HTTP.

## Fixtures (mock shapes, our own)

Written by `scripts/make_fixtures.py`. 65 rows (ITviec 23, TopDev 21, LinkedIn 21): 11 people appear on 2–3 boards (one of them changes email between exports), and 2 rows have no name or contact.
Every CV is a bilingual VN/EN text of 4–9 "pages" (`--- Trang N / Page N ---`). Emails are `@example.vn`, phones come from
`+84 900 000 xxx`, and national IDs start with `999`.

| File | Shape |
| --- | --- |
| `fixtures/itviec_export.zip` | The ITviec export as it comes: a ZIP holding `itviec_export.json` (built with a fixed timestamp, so the bytes are the same every run) |
| `fixtures/itviec_export.json` | `{export_id, generated_at, candidates: [{itviec_id, ho_ten, email, so_dien_thoai, ky_nang[], kinh_nghiem_nam, cv_text}]}`; phones as `0900 000 123` |
| `fixtures/topdev_export.csv` | `topdev_id, full_name, email, phone, skills (;-separated), years_experience, cv_text`; phones as `+84900000123` |
| `fixtures/linkedin_export.csv` | `Profile URL, First Name, Last Name, Email Address, Phone Number, Headline, Skills, Summary`; phones as `84-900-000-123` |
| `fixtures/seed/carbon_bank.json` | 42 branches, 15 pooled candidates (5 also in the exports), the `exec_band_L9` candidate, 3 accepted hires (valid / 11-digit CCCD / payroll-lock demo), 30 PeopleCore workers |
| `fixtures/seed/silico.json` | 40 engineers (ATS + Bench ERP mirror): 8 available, 5 rolling off (one **Senior Go**, the clinic task 3 answer), 1 engineer active in Pod A and Pod B |

## The shared pool (row 01)

**Import** (`/imports`, or `POST /v1/candidates/import`): pick the board and its export (ITviec: the ZIP as it comes, or the JSON) and
upload. The reply is `202` with a `job_id` at once; the file is **never parsed in the request**, so a 150-row file answers in
milliseconds (the case's "more than 25 CVs gives 504" problem). A worker reads it. The API needs an `Idempotency-Key` header: the same key
with the same file returns the same job, with a different file `409`. The page polls the job row every 1 s until it is `done`.
Uploading the three fixtures to Carbon Bank gives **20 new / 3 merged / 0 to review** (ITviec), **12 / 8 / 1** (TopDev) and
**10 / 10 / 1** (LinkedIn): 42 new, 21 merged, 2 to review, and a recruiter then sees 57 candidates (the HR exec 58).

- **Dedupe:** two rows are the same person if the normalized email **or** phone matches any email or phone ever seen for them (kept per
  board row in `candidate_sources`). Never the name. A row matching two people goes to review (`matches_two_candidates`).
- **Review:** a row with no name and no contact, or an ambiguous match, is kept with its raw fields on the job page. It can be
  **Discard**ed. The batch continues.
- **Held for HR:** a row that matches the `exec_band_L9` candidate (on a current or an old contact) is never merged. The recruiter
  sees only "N rows held for HR review"; the HR exec sees the rows.
- **Consent is never invented:** imported candidates show "Consent not verified".
- **Job status:** `queued` → `running` → `done` or `failed`. `running` is committed on its own just before the import starts, so it
  stays if a worker dies and the retry finishes the job. The import itself is all-or-nothing: its rows, counts and events commit together.
  A 150-row job takes well under a second, so on a fast run the page may show `running` only briefly.

**Search** (`/pool`): skill (a whole skill, any case, so "Go" does not find "Django"), seniority, availability, name contains. It runs
across **every pod** of your organisation; row-level security only hides what you may not read. Each result shows skills, seniority,
availability (with the date it starts), "active in your pod" / "active in N other pods" and "contacted this week by your pod" /
"by another pod". **The UI never shows another pod's name** (a pod is a client account): only "your pod", "another pod" or a count.
A search emits `pool_search` with `latency_ms`, `pods_covered` and `results`.

**Profile** (`/candidates/{id}`): the contacts, skills, consent, every board the person came from (with the contacts as that board gave
them), and **your pod's notes only**. Add a note, or press **Log contact** (sets `contacted_at` on your pod's active submittal, creating it
if there isn't one). A candidate you can't see (another tenant's, `exec_band_L9` for a recruiter, an unknown or malformed id) is the same
404 page.

### The worker and the outbox

`worker` is a separate process in the same image (`python -m app.worker`). It connects as its own DB role **`pragmati_worker`** and sets
`app.role = 'system'`, which RLS honours **only for that DB role** (a web request that sets it gains nothing) and always within one tenant.
Import jobs go through **Postgres as the queue**: the `outbox` table, claimed with `SELECT … FOR UPDATE SKIP LOCKED`, so running two workers is safe.

- **Retries:** 3 attempts in total. Fail → wait 1 s → fail → wait 2 s → fail → the row is `dead` and the job is `failed`. An attempt counts
  only when the handler actually runs: a lock miss leaves the row `pending` with `attempts` unchanged.
- **No personal data in what it stores or prints:** outbox payloads hold only the `job_id`; `last_error` holds an exception class name.
- The password for `pragmati_worker` (`WORKER_DB_PASSWORD`) sits in the shared Compose env because the `app` container also runs pytest and
  `seed --reset`; the real gate is the policy check on `current_user`, which a test proves.

### Logs

uvicorn's own access log is off (`--no-access-log`): it prints the full URL, and "name contains" is a GET, so a name would land in
`docker compose logs`. `app/web/access_log.py` writes one line per request instead, `method=GET route=/pool/results status=200
latency_ms=7`: the route **template**, never the query string or the raw path. A request no route matched shows `route=unmatched`.

### Known limits

- **Import order isn't data age.** The exports carry no last-updated date, so an older profile imported later can overwrite name, skills or CV text.
- Seniority is not derived for imports (the case gives no years-to-level mapping); `years` stays in the raw row on the review page.

## Mock services

None have endpoints yet. Row 00 only seeds their tables (`sim_peoplecore_workers`, `sim_bench_engineers`, `sim_settings`).
The PeopleCore/VN-PaySync simulator arrives in row 02, and the Bench ERP simulator in row 03.

## Vendored front-end

| File | Source | SHA-256 |
| --- | --- | --- |
| `app/web/static/htmx-4.0.2.min.js` | https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/htmx.min.js | `fd25ba3fe5e44768756f23862a6daa4f928192199a121e825e882e719bc8aabd` |
