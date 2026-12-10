# Pragmati ATS prototype (Artifact 10)

Three recruiting flows for two fictional clients, **Carbon Bank** (a bank) and **Silico** (an offshore
engineering firm), on a real backend: Postgres row-level security, Postgres as the queue, and signed webhooks.
Every outside system is a mock, and everything in the data is fake. Build order: `docs/roadmap/ROADMAP-01.md`.
Rules: `CLAUDE.md`. How we work: `docs/WORKFLOW.md`.

> Status: all seven rows are built and proven (00 foundation, 04 event console, 01 shared pool, 02 payroll-safe hand-off,
> 03 Bench ERP both ways, 05 fixing a review row, 06 withdrawn submittals, 07 impact panel). Every proof script below passes.

## Prerequisites

- **Docker with Compose v2** (`docker compose`, not `docker-compose`), and the Docker daemon running.
- **On the host:** `git`, `curl`, `openssl` and `python3` (the scripts and the worked examples use them; the app itself runs in Docker).
- **Ports 8000 and 8001 free** (app and simulators). Postgres is not published to the host.
- **No `.env` needed for the demo.** Every setting has a dummy default in `docker-compose.yml`. `.env.example` only lists the names, so copy it
  to `.env` only if you want to change a value. The real `.env` stays out of git.
- **First build:** about 10 s on a machine that already has the two base images (`python:3.15.2-slim`, `postgres:18.6-alpine3.24`);
  measured with `docker compose -p ats-fullapp build --no-cache --pull`. On a clean machine add the time to download them (not measured).

## Run it

```bash
git clone https://github.com/cleonvoid/Pragmati-ATS-prototype && cd Pragmati-ATS-prototype
scripts/fullapp_up.sh             # = docker compose -p ats-fullapp up --build -d; db → init (migrate + seed if empty) → app on :8000, sims on :8001, worker
```

`-d` runs it in the background, so the same terminal stays free for every command below.

**Ready when** `curl -s http://localhost:8000/healthz` answers `{"ok":true}` (about 5 s after `up` returns) and
`docker compose -p ats-fullapp ps -a` shows `init` as `Exited (0)` and `app`, `sims`, `worker` and `db` as `Up`.

Then open http://localhost:8000 and pick a persona in the header. **Before you pick one, the page is HTTP `401` with the persona picker:
that is expected** (no persona, no tenant; there is never a default). The simulators' root, http://localhost:8001, is a plain `404`; their pages are under `/sim/…`.

The seed loads when the DB is empty, so **a fresh `up` needs no `--reset`**. Use `--reset` only to wipe what you changed
(the proof scripts do it themselves, before and after).

| Command | What it does |
| --- | --- |
| `docker compose -p ats-fullapp up --build -d` | Starts everything. `init` applies migrations and seeds **only an empty DB**, so a restart never wipes data. |
| `docker compose -p ats-fullapp exec app python -m app.seed --reset` | Wipes the schema and reloads the seed. Deliberate only. |
| `docker compose -p ats-fullapp exec app python -m app.seed --reset-hires` | Clears only Carbon Bank's hand-off data (see "Hand-off", below); never Silico's placements. Safe between clinic participants: imports survive. |
| `docker compose -p ats-fullapp exec app pytest` | Runs the tests against a separate database, `pragmati_test`, so the demo data is untouched. Expect **768 passed in about 2 minutes**. |
| `scripts/smoke_00.sh` | From the host, after `up`: checks health, the services, the worker heartbeat and the seed. Ends with `PASS: AC-00-01`. |
| `docker compose -p ats-fullapp logs --no-color app sims worker \| docker compose -p ats-fullapp exec -T app python tests/scan_logs.py` | Checks the container logs for any name, email, phone or national ID in the demo DB (counts only; exit 0 = clean). |
| `docker compose -p ats-fullapp exec app python scripts/make_fixtures.py` | Regenerates every fixture (deterministic; the output is committed, so `git status` stays clean). |

### Proof scripts

Run them from the repo root, on the host, after `docker compose -p ats-fullapp up --build -d`. Each prints PASS/FAIL lines, counts and codes only, never personal data,
and ends with `ALL PASS` (exit 0). On full-app, proofs 01–15 refuse at once unless the running stack has `AI_SCORING=standin` and `DEMO_INSPECTOR=0` (`scripts/require_proof_env.sh`). **Every one except `proof_02.sh` runs `--reset` before and after, so it wipes the demo DB** and leaves it freshly seeded:
don't run them while someone is using the demo. `proof_02.sh` runs `--reset-hires` instead.

| Script | Row | Expected PASS lines | Time | What it checks |
| --- | --- | --- | --- | --- |
| `scripts/proof_01.sh` | 01 shared pool | 61 | – | The three exports as the Carbon Bank recruiter (`202` at once, then the worker), idempotency and bad requests, a 150-row file, search, profile and notes (Silico), break-it checks, the database roles, and the personal-data scans. |
| `scripts/proof_02.sh` | 02 hand-off | 63 | about 13 s | Carbon Bank's hand-off: a valid hire goes out, a bad national ID is rejected and never reaches the outbox, the payroll lock (`423`, held, then released by itself), the simulator's own doors, break-it checks, and the personal-data scans. |
| `scripts/proof_03.sh` | 03 Bench ERP | 129 | about 1 min | **Includes `proof_02.sh`** (its 63 are inside the 129, so don't run both): the Bench ERP flows, the full bench cycle, 20 timed placements (roll-off reply time and webhook `latency_ms`: max and p95), the signature by hand, break-it checks and the personal-data scans (see "Proof script", below). |
| `scripts/proof_05.sh` | 05 review-row fix | 27 | – | Fix a review row (the TopDev fixture's) through the worker, a row held for HR, another pod, another tenant, no cookie and changed ids refused, and the personal-data scans. |
| `scripts/proof_06.sh` | 06 withdrawn submittals | 34 | about 5 s | Pod A places through the app, Pod B sees the banner and the list, nobody else does, the pod and the window can't be changed from a request, no ids in the HTML, route templates in the log. |
| `scripts/proof_07.sh` | 07 impact panel | 78 | – | `/impact` fresh (every Carbon Bank tile "no events yet") and filled through real routes, every figure against a direct SQL count, latency shown by n, isolation, read-only, the access log and page scans; then `demo_activity.sh` on a fresh DB, the showcase cases checked intact, and its refusal on a second run. |

(Counts are `PASS` lines in the output. `proof_06.sh` prints 37 of them but its own summary says `34 PASS / 0 FAIL`: the three log-scan `PASS` lines at the end
are printed and not counted. `proof_03` reports `proof_02.sh ran 63 passing checks and 0 failing`.)

The proof scripts leave the demo DB freshly seeded, so `/impact` is empty after them. Run `scripts/demo_activity.sh` **last** (see "Impact panel", below).

Services: `db` (Postgres 18.6), `init` (one-shot), `app` (FastAPI + uvicorn, :8000), `sims` (the outside systems' simulators, :8001),
`worker` (the outbox loop; it logs a heartbeat every 5 s).

## Stack won't start

`app`, `sims` and `worker` wait for `init`. If `init` fails, nothing else starts. See why with `docker compose -p ats-fullapp logs init`.

**`MigrationChanged: migration … was changed after it was applied (checksum mismatch)`** (or `… was applied but its file is
gone`). When the runner applies a migration it stores the file's SHA-256 in `schema_migrations.checksum`. Before it applies
anything, it checks that every applied file still matches. A mismatch means a file in `db/migrations/` was edited (or
deleted) after it ran on this database, so the database no longer matches its own history. To fix it:

1. See which file changed: `git status db/migrations/`, then `git diff db/migrations/` for the exact edit.
2. If you meant the edit as a schema change, copy it into a **new** migration (the next number, e.g. `009_….sql`) first.
3. Put the edited file back: `git restore db/migrations/<file>`. (If `git diff` shows nothing, the edit was already committed:
   `git log -p -- db/migrations/<file>` finds the commit; take the file back from before it with
   `git show <commit>^:db/migrations/<file> > db/migrations/<file>`.)
4. `docker compose -p ats-fullapp up -d` again.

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

## Impact panel (row 07, Artifact 12)

**Impact** in the nav (`GET /impact`) shows your tenant's figures, computed from the stored `events` when the page is read.
It is read-only: no table, no event and no write route of its own. The tiles come from `impact_tiles` in `app/config/tenants.py`:

| Tile | Tenant | What it shows | Source |
| --- | --- | --- | --- |
| Imports | both | rows merged into a candidate already in the pool (% of rows), rows that need review | `import_completed` |
| Hand-off to PeopleCore | Carbon Bank | hires held, released, still held now (your pod), sent more than once (must be 0), tries used by held hires (expect 1 each). **No hold time:** a hold lasts as long as the payroll lock, so its length says nothing about the product. Fixed line: *after the lock lifts, sent within 5 s, measured in proof_02 (AC-02-21)* | `handoff_held`, `handoff_released`, `handoff_sent` |
| Roll-offs and placements | Silico | *roll-off received → worker makes the engineer searchable* and the placement webhook, each shown by n: a p95 only from 20 values up; below that the value (n = 1) or the median and max, marked *too few for a p95*. Fixed line: *ATS reply to the ERP (the 202): p95 19 ms, n = 23, measured in proof_03* (the ERP's own timing; `events` doesn't store it) | `bench_rolloff_received`, `webhook_delivered` |
| Personal data in events | both | how many of the contacts and national IDs **you can read** appear in the events' text (must be 0), and how many were scanned. A count only, never the values. Logs and the outbox are scanned by the proof scripts | `events`, under your RLS |

A tile with no events says **"no events yet"**, never 0. Pods see tenant-wide totals, and no pod is named (SPEC-07 KL-07-01).
The header says how many events the figures come from and since when. On the demo database they come from scripted or demo activity, not real usage.

**To see figures at hand-in:**

```bash
docker compose -p ats-fullapp up --build -d
scripts/demo_activity.sh      # then open http://localhost:8000/impact
```

The proof scripts reset the demo DB, so run `demo_activity.sh` **last**. It drives real routes only (no plants, no SQL writes) and never resets:

- **Carbon Bank:** the three board exports, then a new accepted offer for one imported candidate who is not on the task 2 sheet and has no hire, with a fresh fake ID (`888…`). The payroll lock is on, so the hire is held; the lock lifts after about 5 s, the hire is sent, and the lock goes back to `auto`.
- **Silico:** `ERP-ENG-138` rolls off in the Bench ERP simulator, and Pod A records a placement for `ERP-ENG-100` (its only submittal is Pod A's own, so no other pod's submittal is withdrawn).

It leaves every Try-it case untouched, so reviewers can still replay them: the three seeded hires (including the payroll-lock demo hire), the five task 2 candidates, `ERP-ENG-111`, `ERP-ENG-136` and `ERP-ENG-137`.
It runs once per database. A second run stops before changing anything and says to reset with `python -m app.seed --reset`, then run it again.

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
`set_config(..., true)` (= `SET LOCAL`). Policies (`db/migrations/002_rls_and_grants.sql` and later): every ATS table is
filtered by tenant, and `candidates` hides `exec_band_L9` unless the role is `hr_exec`. **Also filtered by pod in the
database:** `pod_notes`, `hires`, `import_row_status`, and updates to `import_rows` (uploading pod only). **Tenant-only in
the database, by design:** `submittals` (so a profile can say "active in N other pods"), `events`, `import_jobs`,
`import_rows` reads, `outbox`, `candidate_sources`, `branches`. Where a page shows "only your pod" from these (the
withdrawn-submittals banner, a job's review rows), the query filters on the session's pod. RLS is **forced**, and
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
  fixed (**Edit and import**, below) or **Discard**ed. The batch continues. Only the pod that uploaded a job sees and changes its rows;
  other pods see its counts.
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

### Fixing a review row (row 05)

On the job page, the **uploading pod** sees **Edit and import** on a row whose reason is `missing_name`, `missing_name_and_contact`
or `matches_two_candidates`. The form starts from the row's raw fields (or its last edit) and lets you change the board's name, email,
phone and skills; every other field stays as the board gave it. **Submit doesn't import:** it saves the edit on the row (the raw row is
never changed), marks it `fix_queued` and queues the job. The **worker** runs the same import and dedupe as an upload, as `system`,
and the row, which polls every second, then reads:

- **Imported after edit: new candidate / merged into an existing candidate**, with a link to the profile ("Consent not verified");
- back in review with its new reason and your edit filled in, so you can try again; or
- **Held for HR review**: the edit matched someone you can't see (the `exec_band_L9` candidate). Nothing is created or changed, and the
  row leaves your list. The HR exec sees the row, its reason and your edit, but can only discard it (known limit **KL-05-01**: HR updates
  the restricted profile by hand; an Import action for HR is backlog item B-01).

The job page adds **"Fixed later: N (M held for HR review)"**; the job's original counts never change. A double submit gives one `200`
and one `409` ("Already being imported."), with one queued job. Another pod, another tenant or a hidden row gets the same `404`. The
typed values travel only in the POST body: the event `import_row_fixed` carries `job_id`, `row_id` and an outcome code, and the event
console shows `row_id` only to the pod that uploaded the job.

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
`docker compose -p ats-fullapp logs`. `app/web/access_log.py` writes one line per request instead, `method=GET route=/pool/results status=200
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
(`•••••••••123`), and errors name the problem without echoing the value. Silico uses the same hires core and outbox for its placements: see "Bench ERP both ways", below.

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

## Bench ERP both ways (row 03, Silico)

Silico's **Bench-Allocation ERP** and the ATS talk to each other in both directions, with one signature scheme:

| Direction | What happens | Where |
| --- | --- | --- |
| **ERP → ATS** | An engineer rolls off a client. The ERP sends a signed `engineer.rolled_off` event. The ATS answers `202` at once (the target is under 500 ms), and the engineer is `available`, with a release date, in **every pod's** search within seconds. | `POST /v1/erp/events` |
| **ATS → ERP** | A pod records that the client confirmed a placement. The worker sends a signed `placement.confirmed` webhook, with retries, so nobody re-keys it (0.5–2 days by hand today). | the simulator's `POST /sim/bench-erp/api/placements` |

The same confirmation also **withdraws the engineer from every other pod and blocks them** while they are placed (the multi-pod lock, below).

### Try it (clinic tasks 3 and 1 for Silico)

Open http://localhost:8000 and pick a persona. The simulator is on :8001, and the persona cookie is shared by both ports of `localhost`.

**Flow 1: a roll-off reaches every pod (a senior Go engineer, starting next week)**
1. Pick **Silico · Pod B**. Pool → skill `Go`, seniority `senior`, availability `available` → *No one matches*.
2. Open http://localhost:8001/sim/bench-erp and press **Roll off** on `ERP-ENG-111` (it is the fixture's *Đặng Thanh Giang*). The row shows `202 in N ms`.
3. Search again: that engineer is the only result, **Available from** the ERP's release date. The console shows `bench_rolloff_received`.

**Flow 2: a placement goes out, and the other pods are locked out**
1. Pick **Silico · Pod A**. Pool → skill `.NET`, seniority `junior`: the `assigned` result marked *active in your pod* and *active in 1 other pod* is `ERP-ENG-136` (*Huỳnh Bảo An*). Open the profile.
2. **Record placement (client confirmed)** asks for a start date only. Submit it: you land on **Placements** (`/hires`), and the row goes `queued` → `sent` within a second or two. The simulator page lists the placement, with a valid signature, and no pod name.
3. Pick **Silico · Pod B** and open the same profile: **Placed by another pod**, *Your pod's submittal was withdrawn*, and no *Log contact* or *Record placement*. A forced POST gets `409` and a `submittal_collision_blocked` event.
4. Back in the simulator, **Roll off** `ERP-ENG-136`. Pod B can log contact again, and the engineer is available in every search.

### The Bench ERP simulator

`http://localhost:8001/sim/bench-erp` (any persona cookie; no names and no pod names, because a pod is a client account):
the engineers by ERP id, seniority, skills, client and scheduled roll-off date (five are scheduled, the nearest first); **Roll off** and **Resend**
(the same event id again) with the ATS's answer and round trip on the row; **Fail the next 3 calls** / **Clear** (the next three placement calls answer `503
erp_unavailable`, which is how you show the failure path); and the placements it has received, newest first. It connects to Postgres as its own
role, `sim_role`, and it has **its own copy** of the signing code, so a bug in one side's signing can't pass by agreeing with itself.
The placement API (`POST /sim/bench-erp/api/placements`) answers `201` (recorded), `200` (the same key and body again: the first answer, no second record),
`401 bad_signature` / `clock_skew`, `409 idempotency_key_reused`, `422 invalid_request` or `503 erp_unavailable`.

### The signature (both directions)

| Header | Value |
| --- | --- |
| `X-Pragmati-Timestamp` | unix seconds |
| `X-Pragmati-Signature` | `sha256=` + hex(HMAC-SHA256(secret, `"{timestamp}.{idempotency_key}.{raw_body}"`)) |
| `Idempotency-Key` | the event id (roll-off) or `handoff:<hire_id>:<round>` (placement). It is **signed too**, so a changed key fails verification. |

The body is signed **as sent, byte for byte**: never re-serialised. A timestamp more than 300 s off is `401 clock_skew`. One secret per direction:
`BENCH_ERP_EVENTS_SECRET` signs roll-offs (ERP → ATS) and `BENCH_ERP_WEBHOOK_SECRET` signs placements (ATS → ERP); a request signed with the other one is refused.

**A worked example** (the dev secret from `.env.example`; every value is fake). Fixed inputs, so you can check the maths without a server:

```bash
SECRET=bench_events_dev_only
TS=1796000000
KEY=0b1c2d3e-4f50-4a61-8b72-93a4b5c6d7e8
BODY='{"type":"engineer.rolled_off","erp_id":"ERP-ENG-111","release_date":"2026-12-10"}'

printf 'sha256=%s\n' "$(printf '%s.%s.%s' "$TS" "$KEY" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -r | cut -d' ' -f1)"
# sha256=8c361a192f5b820830bf72c0f5588568de6d55c450fb50a101ddfceb983009b3
```

(`printf '%s'` adds no trailing newline: one extra byte would change the signature.) To send a real roll-off to the running ATS, use a fresh key and
the current time, and send the body exactly as signed (`--data-binary`, never `-d`'s form encoding):

```bash
SECRET=bench_events_dev_only                       # BENCH_ERP_EVENTS_SECRET
KEY=$(python3 -c 'import uuid; print(uuid.uuid4())')   # the event id; it must be a UUID
TS=$(date +%s)
BODY='{"type":"engineer.rolled_off","erp_id":"ERP-ENG-137","release_date":"2026-12-10"}'
SIG="sha256=$(printf '%s.%s.%s' "$TS" "$KEY" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -r | cut -d' ' -f1)"

curl -i http://localhost:8000/v1/erp/events \
  -H "X-Pragmati-Timestamp: $TS" -H "X-Pragmati-Signature: $SIG" -H "Idempotency-Key: $KEY" \
  -H 'Content-Type: application/json' --data-binary "$BODY"
# HTTP/1.1 202 Accepted     {"status":"accepted"}
```

Run the `curl` again **without** recomputing `KEY`, `TS` and `SIG` (running the whole block makes a new event id, so it is a new event) and you get `202 {"status":"duplicate"}`: nothing changes. Change one byte of the body, or the key, and keep the old signature: `401 {"error":"bad_signature"}`.
`scripts/proof_03.sh` runs exactly this, and the failures too.

### `POST /v1/erp/events` (ERP → ATS)

No JWT: the signature is the auth (Silico's secret identifies the tenant). Body: `{"type": "engineer.rolled_off", "erp_id": "ERP-ENG-111", "release_date": "YYYY-MM-DD"}`.

| Answer | When |
| --- | --- |
| `202 {"status":"accepted"}` | Verified and queued. **The reply comes first; the work happens after it** (Week 2 risk R6). |
| `202 {"status":"duplicate"}` | This event id was received already and is pending, running or done: one outbox row, one event, nothing changes. |
| `202 {"status":"requeued"}` | A **Resend** of an event whose work had failed for good (`dead`): the same row runs again. |
| `409 {"error":"event_mismatch"}` | A Resend of a dead event id with a different body. Nothing changes. |
| `401 {"error":"bad_signature"}` / `{"error":"clock_skew"}` | A header missing, no secret verifies (including the other direction's, or a changed key or body), or a timestamp more than 300 s off. |
| `422 {"error":"invalid_event","fields":[…]}` | Signed, but the type, `erp_id`, `release_date` or key is not valid. Field names only; the value is never echoed. |

After the reply the worker sets the engineer `available` with the release date, ends a placement that was running, and writes `bench_rolloff_received`
(`candidate_id`, `outbox_id`, and `latency_ms` from the `202` to the change). An engineer the ATS doesn't know is `202` too, with `reason: engineer_unknown`.
The route connects as its own DB role, `pragmati_integration`, which can only read, add and requeue **roll-off** rows in the outbox and add events
(migrations 009 and 010): it can't see a hire, a candidate or a note.

### The placement webhook (ATS → ERP)

**Record placement** is the same hires core as row 02: a hire, one outbox row, the worker, and a port (`HiringEventsPort`). Silico's adapters are
`NoHcmDirectory` (standalone: no national ID, no branch code; the form asks for a start date only) and `BenchErpEvents`. The webhook body holds ids and a date only:
`{"type":"placement.confirmed","hire_ref":…,"candidate_id":…,"erp_id":…,"pod_id":…,"start_date":…}`; never a name, an email or a phone.

- **Retries:** 3 attempts: fail → 1 s → fail → 2 s → fail → the row is `dead`, the hire is `failed` (*Bench ERP didn't answer*), and `webhook_alert` is raised
  (`hire_id`, `outbox_id`, `attempts`, `reason: retries_exhausted`). A timeout, an unreachable host, a `5xx` and a `429` are retried; any other `4xx` (for example `401 bad_signature`) is permanent: dead after one try. **Retry** on the Placements page sends it again; **Cancel** closes it.
- **Latency:** every attempt's round trip is a `latency_ms` on the worker's log line (`hire.handoff <id> done (attempt 1, latency_ms=14)`), and `webhook_delivered` carries `attempts` and `latency_ms`.
- The ERP ignores a repeated `Idempotency-Key` with the same body (`200`, one record), so a retry whose answer was lost can't book a placement twice.

### The multi-pod lock (`placement_locks_candidate`)

Recording a placement does these in **one transaction**: the hire is queued, other pods' active submittals for that engineer are `withdrawn` (`submittal_withdrawn` for each),
the placing pod's is `placed`, and the engineer is `placed`. While `placed`, no pod can Log contact or Record placement (`409`, `submittal_collision_blocked`).
Pods see only *Placed by your pod* / *Placed by another pod*, never a pod's name. The block lifts when a verified roll-off makes the engineer `available` again, or when
the placement is **Cancel**led (the engineer goes back to what they were). A pod blocked because another pod's hire is in progress sees only *In progress in another pod*:
hires are private to the pod that made them. Rows are always locked in one order (outbox row, candidate, hire, submittals), and `tests/test_lock_order.py` and `tests/test_placement_lock.py` prove it with real concurrent transactions.

### Withdrawn submittals (row 06)

When another pod's placement withdraws your pod's submittal, the **Pool page** shows a banner above the search: *"N of your pod's submittals were withdrawn in the last 14 days → view"*.
"view" opens `/pool/withdrawn`: every withdrawn submittal of your pod, newest first (at most 200, with a note when there are more), with the candidate, the time (Vietnam time) and a fixed reason.
The window is the tenant setting `withdrawn_banner_days` in `app/config/tenants.py` (14 for both clients; nothing in a request can change it), and the banner is drawn when the page loads: no polling, and no seen or dismiss state.
It never names the pod that placed the engineer, and a pod sees only its own withdrawals. Carbon Bank never has any, so it never sees the banner.
**Known limit (CL-10):** if the placing pod later cancels, your submittal stays withdrawn and still counts. Nothing restores a withdrawn submittal yet; Silico's leadership hasn't decided whether a contact should hold a candidate.
`scripts/proof_06.sh` (after `docker compose -p ats-fullapp up --build -d`; about 20 s) has Pod A place the collision engineer through the app and checks what each persona sees. Like the other proof scripts it runs `--reset` before and after, so it wipes the demo DB.

### Settings and the flag

| Setting | Default (`.env.example`, dummy values) | Used by |
| --- | --- | --- |
| `BENCH_ERP_EVENTS_SECRET` | `bench_events_dev_only` | signs roll-offs (simulator) and verifies them (`/v1/erp/events`) |
| `BENCH_ERP_WEBHOOK_SECRET` | `bench_webhook_dev_only` | signs placements (`BenchErpEvents`) and verifies them (simulator) |
| `BENCH_ERP_URL` | `http://sims:8001/sim/bench-erp` | where the ATS finds the simulator |
| `ATS_URL` | `http://app:8000` | where the simulator finds the ATS |
| `INTEGRATION_DB_PASSWORD` | `integration_dev_only` | the `pragmati_integration` DB role |

Tenant behaviour is configuration, never a branch in the core (`app/config/tenants.py`; `tests/test_no_core_branching.py` greps `app/core/` for client names):

| Key | Carbon Bank | Silico | Meaning |
| --- | --- | --- | --- |
| `hire_handoff` | `True` | `True` | This tenant's hand-off adapters exist (not "a Carbon Bank feature"). |
| `placement_locks_candidate` | `False` | `True` | **The flag.** Confirming a hire also places the candidate: other pods withdrawn, the engineer `placed`, the block above. Carbon Bank's hand-off stays exactly as row 02 proved it. |
| `hire_ui` | Hires, national ID + branch + start date | Placements, start date only | The words and fields of the hires pages. |
| `handoff_events` | `handoff_sent` / `handoff_failed` | `webhook_delivered` / `webhook_alert` | The event names a hand-off emits. |
| `availability_source`, `erp_events_secret_env` | – | `bench_erp`, `BENCH_ERP_EVENTS_SECRET` | Only a tenant with both receives `POST /v1/erp/events`. |

A new client is a new adapter plus a `tenants` row and an entry here, never a change to the core.

### Proof script

`scripts/proof_03.sh` (after `docker compose -p ats-fullapp up --build -d`; about a minute) runs `proof_02.sh`, then SPEC-03's seven flows over real HTTP, the full bench cycle
(roll off → search shows *Available from* → Pod A places → Pod B sees *Placed by another pod* → roll off again → available again), and a loop of **20 placements, each followed by a roll-off**.
It then prints, as `n / min / median / p95 / max` (nearest-rank percentiles): the ATS's `202` reply time to a roll-off, as the ERP simulator measured it (every reply must be under 500 ms), and the webhook `latency_ms` from the worker's log.
Then the signature by hand with `openssl`, the break-it checks, and the personal-data scans: events, outbox and the simulator's log, `docker compose -p ats-fullapp logs`, the simulator page and the consoles.
**It runs `--reset` before and after** (the Silico reset is parked, so `--reset-hires` is not enough), which wipes the demo database and leaves it freshly seeded. Don't run it while someone is using the demo.

## Mock services

Both simulators are built, as their own Compose service (`sims`, :8001): the PeopleCore/VN-PaySync simulator (row 02, above) and the Bench ERP simulator (row 03, above). Each connects as `sim_role`,
which touches only `sim_*` tables; adapters reach them over HTTP.

## Vendored front-end

| File | Source | SHA-256 |
| --- | --- | --- |
| `app/web/static/htmx-4.0.2.min.js` | https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/htmx.min.js | `fd25ba3fe5e44768756f23862a6daa4f928192199a121e825e882e719bc8aabd` |
