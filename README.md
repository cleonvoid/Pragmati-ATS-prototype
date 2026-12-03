# Pragmati ATS prototype (Artifact 10)

Three recruiting flows for two fictional clients, **Carbon Bank** (a bank) and **Silico** (an offshore
engineering firm), on a real backend: Postgres row-level security, Postgres as the queue, and signed webhooks.
Every outside system is a mock, and everything in the data is fake. Build order: `docs/roadmap/ROADMAP-01.md`.
Rules: `CLAUDE.md`. How we work: `docs/WORKFLOW.md`.

> Status: row 00 (foundation) is built. Rows 04, 01, 02 and 03 add the event console, the shared pool,
> the payroll-safe hand-off and the Bench ERP flows. This README grows with each row.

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
| `docker compose exec app python scripts/make_fixtures.py` | Regenerates every fixture (deterministic; the output is committed). |

Services: `db` (Postgres 18.6), `init` (one-shot), `app` (FastAPI + uvicorn, :8000), `worker` (row 00: heartbeat only).

## Personas (dev JWT stub, not real auth)

The header picker issues an HS256 JWT in an HttpOnly cookie (`pragmati_session`, 8 h). Anyone may pick anyone;
what is being proven is that **the database**, not the page, decides what each persona sees.

| Persona | tenant | pod | role | Sees |
| --- | --- | --- | --- | --- |
| Carbon Bank · Recruiter | `carbon_bank` | `cb-ta` | `recruiter` | 15 candidates, the CB Talent note |
| Carbon Bank · HR exec | `carbon_bank` | `cb-ta` | `hr_exec` | 16 (adds the `exec_band_L9` candidate) |
| Silico · Pod A / B / C | `silico` | `pod-a` / `pod-b` / `pod-c` | `recruiter` | 40 engineers, **only their own pod's** note |

No cookie, a tampered one, an expired one or an `alg: none` one → `401` and the picker. There is never a default tenant.

## Event console (Artifact 12)

Every signed-in page has a right-hand panel that polls `GET /events/recent` every 2 s (htmx 4:
`hx-trigger="load, every 2s"`) and shows the newest 20 events for **your tenant** as JSON: `event_name`, `ui_trigger`,
`tenant_context` and `properties`, with times in ICT. Events are tenant-scoped by RLS, not pod-scoped: they hold no PII,
only IDs and counts. `emit()` (`app/core/events.py`) accepts only allowlisted keys per event, and a test searches
events for every seeded name, email, phone and national ID. Signed out, the endpoint returns a one-line `401` fragment.
Until row 01, no flow emits events, so the panel says "No events yet".

## Database roles and RLS

| Role | Used by | Can do |
| --- | --- | --- |
| `postgres` | migrations and the seed only | everything (superuser) |
| `pragmati_owner` | nobody (NOLOGIN) | owns every table |
| `pragmati_app` | app, worker, tests | ATS tables only, always under RLS (not superuser, no BYPASSRLS, owns nothing) |
| `sim_role` | the simulators (rows 02–03) | `sim_*` tables only |

Each request opens a transaction as `pragmati_app` and sets `app.tenant_id`, `app.pod_id` and `app.role` with
`set_config(..., true)` (= `SET LOCAL`). Policies (`db/migrations/002_rls_and_grants.sql`): every ATS table is filtered by
tenant, `pod_notes` also by pod, and `candidates` hides `exec_band_L9` unless the role is `hr_exec`. RLS is **forced**, and
with no settings the app sees zero rows. The app role has no grants on `sim_*`, so adapters must reach the simulators over HTTP.

## Fixtures (mock shapes, our own)

Written by `scripts/make_fixtures.py`. 62 rows: 10 people appear on 2–3 boards, and 2 rows have no name or contact.
Every CV is a bilingual VN/EN text of 4–9 "pages" (`--- Trang N / Page N ---`). Emails are `@example.vn`, phones come from
`+84 900 000 xxx`, and national IDs start with `999`.

| File | Shape |
| --- | --- |
| `fixtures/itviec_export.json` | `{export_id, generated_at, candidates: [{itviec_id, ho_ten, email, so_dien_thoai, ky_nang[], kinh_nghiem_nam, cv_text}]}`; phones as `0900 000 123` |
| `fixtures/topdev_export.csv` | `topdev_id, full_name, email, phone, skills (;-separated), years_experience, cv_text`; phones as `+84900000123` |
| `fixtures/linkedin_export.csv` | `Profile URL, First Name, Last Name, Email Address, Phone Number, Headline, Skills, Summary`; phones as `84-900-000-123` |
| `fixtures/seed/carbon_bank.json` | 42 branches, 15 pooled candidates (5 also in the exports), the `exec_band_L9` candidate, 3 accepted hires (valid / 11-digit CCCD / payroll-lock demo), 30 PeopleCore workers |
| `fixtures/seed/silico.json` | 40 engineers (ATS + Bench ERP mirror): 8 available, 5 rolling off (one **Senior Go**, the clinic task 3 answer), 1 engineer active in Pod A and Pod B |

## Mock services

None have endpoints yet. Row 00 only seeds their tables (`sim_peoplecore_workers`, `sim_bench_engineers`, `sim_settings`).
The PeopleCore/VN-PaySync simulator arrives in row 02, and the Bench ERP simulator in row 03.

## Vendored front-end

| File | Source | SHA-256 |
| --- | --- | --- |
| `app/web/static/htmx-4.0.2.min.js` | https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/htmx.min.js | `fd25ba3fe5e44768756f23862a6daa4f928192199a121e825e882e719bc8aabd` |
