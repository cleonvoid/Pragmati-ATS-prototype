# Pragmati ATS prototype (Artifact 10)

Three recruiting flows for two fictional clients, **Carbon Bank** (a bank) and **Silico** (an offshore
engineering firm), on a real backend: Postgres row-level security, Postgres as the queue, and signed webhooks.
Every outside system is a mock, and everything in the data is fake. Build order: `docs/roadmap/ROADMAP-01.md`.
Rules: `CLAUDE.md`. How we work: `docs/WORKFLOW.md`.

> Status: rows 00 (foundation), 04 (event console), 01 (shared pool: import, search, profile, notes) and 02 (payroll-safe
> hand-off) are built. Row 03 adds the Bench ERP flows. This README grows with each row.

## Run it

```bash
docker compose up --build          # db → init (migrate + seed if empty) → app on :8000, sims on :8001, worker
```

Open http://localhost:8000 and pick a persona in the header.

| Command | What it does |
| --- | --- |
| `docker compose up --build` | Starts everything. `init` applies migrations and seeds **only an empty DB**, so a restart never wipes data. |
| `docker compose exec app python -m app.seed --reset` | Wipes the schema and reloads the seed. Deliberate only. |
| `docker compose exec app python -m app.seed --reset-hires` | Clears only Carbon Bank's hand-off data (see "Hand-off", below); never Silico's placements. Safe between clinic participants: imports survive. |
| `docker compose exec app pytest` | Runs the tests against a separate database, `pragmati_test`, so the demo data is untouched. |
| `scripts/smoke_00.sh` | From the host, after `up`: checks health, the services, the worker heartbeat and the seed. |
| `scripts/proof_02.sh` | Live checks of row 02 against the running stack (runs `--reset-hires` before and after; prints counts and codes only). |
| `docker compose logs --no-color app sims worker \| docker compose exec -T app python tests/scan_logs.py` | Checks the container logs for any name, email, phone or national ID in the demo DB (counts only; exit 0 = clean). |
| `docker compose exec app python scripts/make_fixtures.py` | Regenerates every fixture (deterministic; the output is committed). |

Services: `db` (Postgres 18.6), `init` (one-shot), `app` (FastAPI + uvicorn, :8000), `sims` (the outside systems' simulators, :8001),
`worker` (the outbox loop; it logs a heartbeat every 5 s).

## Stack won't start

`app`, `sims` and `worker` wait for `init`. If `init` fails, nothing else starts. See why with `docker compose logs init`.

**`MigrationChanged: migration … was changed after it was applied (checksum mismatch)`** (or `… was applied but its file is
gone`). When the runner applies a migration it stores the file's SHA-256 in `schema_migrations.checksum`. Before it applies
anything, it checks that every applied file still matches. A mismatch means a file in `db/migrations/` was edited (or
deleted) after it ran on this database, so the database no longer matches its own history. To fix it:

1. See which file changed: `git status db/migrations/`, then `git diff db/migrations/` for the exact edit.
2. If you meant the edit as a schema change, copy it into a **new** migration (the next number, e.g. `009_….sql`) first.
3. Put the edited file back: `git restore db/migrations/<file>`. (If `git diff` shows nothing, the edit was already committed:
   `git log -p -- db/migrations/<file>` finds the commit; take the file back from before it with
   `git show <commit>^:db/migrations/<file> > db/migrations/<file>`.)
4. `docker compose up -d` again.

**Never update the stored checksum to match the edited file.** The check exists to stop exactly that: an applied migration
must stay as it ran, and changes go in a new one (CLAUDE.md Rules). Migration files keep LF line endings (`.gitattributes`),
so a checkout on Windows can't change their bytes and trip the check.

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
Once `--reset-hires` has written a `demo_reset` event, the panel starts at the latest one and offers a "show all" checkbox (nothing is
ever deleted). Row 01 emits `import_started`, `import_completed`, `import_failed`, `import_row_discarded`, `pool_search`, `pod_note_added` and
`contact_logged`. The console redacts at read time and never changes what is stored: another pod's id shows as `another-pod`, and a
candidate id you can't read (the `exec_band_L9` one, or an unknown id) shows as `hidden`.

## Database roles and RLS

| Role | Used by | Can do |
| --- | --- | --- |
| `postgres` | migrations and the seed only | everything (superuser) |
| `pragmati_owner` | nobody (NOLOGIN) | owns every table |
| `pragmati_app` | the web app, tests | ATS tables only, always under RLS (not superuser, no BYPASSRLS, owns nothing) |
| `pragmati_worker` | the worker only | the same tables, and the only role RLS honours `app.role = 'system'` for (see "The worker" below) |
| `pragmati_integration` | `POST /v1/erp/events` only | `outbox` (read, insert, and update the columns a Resend resets) and inserting `events`; nothing else, under RLS (migration 009). In the outbox it sees only roll-off rows (`availability.released`; a restrictive policy for this role, migration 010) |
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

## Hand-off to PeopleCore (row 02, Carbon Bank)

A recruiter records an accepted offer (**Record accepted offer** on a candidate's page, or **Confirm** on a seeded one on `/hires`).
The core asks `HcmDirectoryPort` (Carbon Bank: `PeopleCoreDirectory`) at once: the national ID must be exactly 12 digits, not already a
PeopleCore worker, not already on a queued or held hire; the branch code must be in the 42-branch list. A rejected hire goes back to
the recruiter with a reason and **never reaches the outbox**. A valid one is queued, the worker sends it through `HiringEventsPort`
(`PeopleCoreHandoff`), and the Hires page polls it until it is `sent`. The ID is only ever sent in a POST body, shown masked
(`•••••••••123`), and errors name the problem without echoing the value. Silico has no hand-off yet (`/hires` answers 404 for it).

| Hire status | Meaning |
| --- | --- |
| `accepted` | Offer recorded, waiting for Confirm. |
| `rejected` | The directory refused it; the reason is shown. Fix the fields and Confirm again. |
| `queued` | Validated and in the outbox. The worker sends it. |
| `held` | PeopleCore answered `423 Locked`: the payroll lock is on. It stays in the outbox, no try is counted, and it is rechecked every `HELD_RETRY_SECONDS` (default 2). Within 5 s of the lock lifting it is sent. |
| `sent` | PeopleCore has it. |
| `failed` | Three tries failed (a timeout, an unreachable host, a `5xx` or a `429`), or PeopleCore refused it for good (any other `4xx`: one try). **Retry** puts it back in the queue; **Cancel** closes it. |
| `cancelled` | Closed. A new offer for the candidate creates a new hire. |

One in-progress hire per candidate (`accepted`, `rejected`, `queued`, `held`, `failed`); a corrected offer updates it. Events, in
order, for one hire (all carry its `hire_id`): `hire_rejected` or `hire_validated`, then `handoff_held` (once per hold),
`handoff_released`, `handoff_sent` or `handoff_failed`; `hire_retried` and `hire_cancelled` for the buttons.
`GET /v1/hires/{id}` gives `hire_id`, `status`, `reason`, `outbox_status` and `attempts`, with no name or ID.

**The simulator** (`sims`, http://localhost:8001/sim/peoplecore, any persona cookie): the payroll lock window (the 23rd 00:00 to the 25th
00:00 ICT, 48 h, from the handout) and its state now, a toggle **auto / on / off** that overrides the calendar for the demo, and the hires
it has received (IDs masked, no names). While locked it answers `423` to hand-off writes; directory reads still work. The API the adapters
call needs `Authorization: Bearer $PEOPLECORE_API_KEY` (`401` without it): `GET /api/lock`, `POST /api/directory/check`,
`POST /api/hires` (idempotent on `hire_ref`: the same hire again returns the original, different details `409`). It connects to Postgres
as its own role, `sim_role`, which touches only `sim_*` tables; the app reaches it over HTTP.

**Clinic task 2** (`fixtures/clinic_task2_ids.md`): five rows, each a candidate from the three board exports with a valid fake ID and the
same ID with a digit dropped. Typo → rejected; lock **on**; fixed ID → held; lock **off** → sent.
`python -m app.seed --reset-hires` between participants deletes every hire and its outbox rows and the simulator's received hires, sets
the lock to `auto`, restores the three seeded hires, writes a `demo_reset` event, and prints counts only. Candidates, imports, notes
and events stay.

**Settings** (`.env.example`, dummy values; the real `.env` stays out of git): `PEOPLECORE_API_KEY`, `HELD_RETRY_SECONDS`, and the
existing passwords and `DEV_JWT_SECRET`. Each tenant's words for its messages (`handoff_system_name`, `held_message`) are in
`app/config/tenants.py`; the core names no client's system.

## Mock services

The PeopleCore/VN-PaySync simulator is built (row 02, above). The Bench ERP simulator arrives in row 03; its table
(`sim_bench_engineers`) is already seeded.

## Vendored front-end

| File | Source | SHA-256 |
| --- | --- | --- |
| `app/web/static/htmx-4.0.2.min.js` | https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/htmx.min.js | `fd25ba3fe5e44768756f23862a6daa4f928192199a121e825e882e719bc8aabd` |
