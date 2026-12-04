# Artifact 10 Build Plan: Two Days

Dec 3, 2026 · Hoang Vo

## Scope

One working app, three flows, each end to end through a real backend with mocked outside systems. You are one person with about two days, so the rule is: **every flow works from first click to last outcome, with one failure path each, before anything gets polished.**

| Flow | The demo must show | Failure path to show | Clinic question it answers |
| --- | --- | --- | --- |
| **#1 Shared pool** (CB-F3 + SI-F3) | Upload a board export; the reply comes back at once with a job ID; candidates appear deduplicated; a search across all pods finds them; each pod's notes stay private | A malformed file lands in "needs review" instead of breaking the batch | Carbon Bank: "Does it stop me opening Excel?" Silico: "Can I find an engineer in seconds?" |
| **#2 Payroll-safe hand-off** (CB-F9) | Accept an offer; the hire validates, goes to the outbox and syncs to a PeopleCore simulator | Payroll lock is on: the hire is held, then released when the lock ends; a bad national ID is sent back to the recruiter | Carbon Bank: "Is the Friday CSV crunch gone?" |
| **#3 Bench ERP, both ways** (SI-F2 + SI-F9) | A roll-off in the Bench ERP simulator makes the engineer "available" in the pool within seconds; confirming a placement sends a signed webhook back and withdraws the candidate from other pods | The ERP simulator rejects the webhook; it retries with backoff, then raises an alert | Silico: "Can I find a rolling-off engineer in seconds?" |

**Out of scope, and say so on Saturday:** AI scoring and citations, CV anonymization, the guest review link, approvals and real PDF parsing. Recruiters will ask about AI citations; your answer is that scoring builds on the shared pool, and that it's in your week-one foundation, not this prototype.

**Also included, because it's cheap and the slides ask for it:** a live event console (Artifact 12). Every action writes a PII-free JSON event, and a side panel shows them as they happen.

## Stack, data and mocks

**Stack: keep it to what you already know as a backend developer**

- **FastAPI + PostgreSQL in Docker Compose.** Postgres gives you real RLS to show, and it doubles as the queue: an outbox table and a worker loop. No Redis needed.
- **Front end:** server-rendered pages with htmx (or one plain HTML page with fetch). No React build step.
- **Tenant and pod context:** a header picker (Carbon Bank recruiter, Silico Pod A, Silico Pod B) that sets `SET LOCAL app.tenant_id` and `app.pod_id` on every transaction, so RLS does the filtering.
- **Hosting:** run it locally and share your screen. A public URL (Render or Railway) is a bonus only if Saturday's clinic needs recruiters to click it themselves.

**Tables**

- `candidates`: the shared master record. Name, hashed email and phone for dedupe, skills, `availability` (bench or available), source board, consent timestamp.
- `pod_notes`: per-pod notes, with an RLS policy on `pod_id`.
- `submittals`: candidate × pod × status, plus `contacted_at` for the "already contacted this week" flag.
- `import_jobs`: status, totals, merged count, failed rows for "needs review".
- `hires`: Carbon Bank hires with national ID, branch code and validation status.
- `outbox`: event, idempotency key, status, attempts, `next_try_at`.
- `events`: telemetry with `event_name`, `ui_trigger`, `tenant_context`, `properties`. No raw PII.

**Mock services (small FastAPI routers in the same app, each with its own page)**

- **PeopleCore + VN-PaySync simulator:** receives hires and shows them. A "payroll lock on/off" toggle.
- **Bench ERP simulator:** a "roll off engineer" button sends an inbound event to the ATS; it receives placement webhooks, checks the HMAC signature and logs latency. A "fail the next 3 calls" toggle demonstrates retries.
- **Board exports:** fixture files in ITviec, TopDev and LinkedIn shapes (JSON or CSV), zipped. The parser is honest about being a mock.

**Seed data (generate it with AI, as Tuan suggested)**

- Carbon Bank: about 60 candidates across three board exports, with about 10 people appearing on more than one board, and 2 malformed rows.
- Silico: 3 pods, about 40 engineers, 5 rolling off the bench, and 1 engineer active in two pods (the collision case).
- One confidential pod note per pod, to prove nothing leaks across pods.
- 3 accepted offers for Carbon Bank, one with an invalid national ID.

**Telemetry events to emit**

`import_completed` (rows, merged, failed, duration\_sec) · `pool_search` (latency\_ms, pods\_covered, results) · `hire_validated` / `hire_rejected` · `handoff_sent` / `handoff_held` / `handoff_released` · `webhook_delivered` (latency\_ms, attempts) · `bench_rolloff_received` · `submittal_withdrawn`.

## Schedule

The order matters: foundation first, then one flow at a time end to end, then the console, then a full dry run. Don't start a flow until the previous one works.

| When | Build | Done when |
| --- | --- | --- |
| **Thu 21:30–00:30** | Repo, Docker Compose (FastAPI + Postgres), schema, RLS policies, tenant/pod picker, seed script and AI-generated fixtures | `docker compose up` loads the seed; switching from Pod A to Pod B hides Pod A's confidential note |
| **Fri 08:00–11:00** | Flow #1, import: upload returns 202 and a job ID, a worker parses and deduplicates, bad rows go to "needs review" | All three exports import; duplicates merge; the 2 malformed rows wait in review |
| **Fri 11:00–13:00** | Flow #1, search: search across pods, profile page, pod-private notes, "contacted this week" flag | One search returns candidates from every pod; notes stay private |
| **Fri 14:00–16:30** | Flow #2: accept offer, validate, outbox, worker, PeopleCore simulator; lock toggle; invalid national ID sent back | A valid hire syncs; with the lock on it waits as "held", then is released; the bad ID never leaves the ATS |
| **Fri 16:30–19:00** | Flow #3: roll-off event in from the Bench ERP simulator; placement confirm sends a signed webhook out; other pods' submittals withdrawn; failure toggle | The rolled-off engineer shows "available" in the pool; the webhook arrives with a valid signature; three failures retry, then alert |
| **Fri 20:00–22:00** | Event console fed by the `events` table; wire every event; README with how to run it and what each mock does | Every demo click shows a JSON event in the panel; a stranger could start it from the README |
| **Fri 22:00–23:00** | Dry run of all three clinic tasks from a clean start; fix the worst problem; print the task sheet | All three tasks run without you touching the code |
| **Sat morning** | Clinic. Take notes straight into a change-log table: what they said, what you decided, what you'll change | Every comment is recorded, including the negative ones |
| **Sat afternoon – Sun 23:59** | Ship two or three clinic fixes; finish the Artifact 11 change log; record a 2-minute walkthrough video; submit | Submitted by Sunday 23:59 |

These hours assume you use an AI coding assistant for boilerplate and seed data. If you fall behind by Friday 13:00, go straight to the cut list below; don't trade sleep for features, because you have to present clearly on Saturday.

## Clinic, cuts and done

**Three hands-on tasks for Saturday (these seed Artifact 11)**

1. *Carbon Bank recruiter:* "Here's this morning's ITviec and LinkedIn export. Get these candidates into the system and tell me how many are new." Watch whether they reach for Excel.
2. *Carbon Bank RecOps:* "This candidate just accepted. Show me where the hire is, and what happens if payroll is locked right now."
3. *Silico recruiter:* "A client needs a senior Go engineer starting next week. Find someone across all pods." The rolled-off engineer should be the answer: they show as "Available from <date>", a few days ahead, because Bench ERP roll-offs come with 14–30 days' notice (SI-F2) and seeing engineers before they reach the bench is the point. (Reworded Dec 4, SPEC-03; it used to say "today".)

**Mom Test prompts (ask about the past, not about your idea)**

- "When did you last import candidates from a job board? Walk me through what you did."
- "What happened the last time a hire missed the payroll cut-off?"
- "The last time you needed an engineer urgently, where did you look first, and how long did it take?"

Avoid "Would you use this?" Everyone says yes to that.

**Cut list, in order, if you fall behind**

1. Hosting: screen-share from your laptop.
2. The "contacted this week" flag.
3. The webhook failure toggle (keep the payroll-lock failure path).
4. The roll-off inbound event; keep #3 as the outbound webhook only.
5. Styling: plain tables are fine.

**Never cut:** each flow working end to end through the backend, one failure path per flow, the seed data and the event console. The slides set those as the bar.

**Definition of done for Saturday morning**

- [ ] `docker compose up` from a clean checkout starts everything and loads the seed.
- [ ] All three flows run end to end, each with its failure path.
- [ ] Switching pods proves notes don't leak.
- [ ] The event console shows a JSON event for every demo action.
- [ ] The README lists every mock API and how to trigger it.
- [ ] The three clinic tasks are printed, and the change-log table is ready.
