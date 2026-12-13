# Pragmati: an AI recruiting workbench for two very different clients

![What we built: one shared core, per-client configuration, a safety layer, and the outside systems](docs/diagrams/system.svg)

## 1. What Pragmati is

Pragmati is an applicant-tracking system (ATS) that has to serve **Carbon Bank** and **Silico** from one codebase, without turning into a custom-development shop. They hire in opposite ways. Carbon Bank (3,400 staff, 42 branches) pushes every hire through spreadsheets, a Friday upload window and a 48-hour payroll lock: time-to-offer is 46 calendar days against a target of 24, and the Friday upload burst hits a 6,840 ms P99 and 18.7% HTTP 504 errors. Silico (1,900 engineers, 18 client pods, 180+ placements a quarter) loses engineers to pods that never hear about them: when someone rolls off a project only the original pod is told, so 17 of 18 pods never see it, and going from a client request to a shortlist takes 5 days against a target of under 4 hours.

On top of that, AI screening is unaffordable as it stands: $4.12 per run, and 19.4% gross margin on Silico against a 65% floor; the target is at most $0.08 per evaluation. This prototype is the answer: a shared core, two thin client configurations, AI that only ever sees masked text, and humans who make every decision. All outside systems (payroll, the engineering-bench ERP, job boards, the AI model on the hosted demo) are simulators, but the backend is real: queues, row-level security, signed webhooks and the spend cap all work.

Sources for the numbers above: [docs/case-facts.md](docs/case-facts.md), the [Data Room update](docs/clinic/pragmati_clean_data_room_update_v2_0.md) and the [case handout](docs/handout.html).

## 2. Live demo

- **App:** https://prats.uspark.space — the browser asks for a login first; **the credentials are in the submission email**. Then pick a persona (there is no real sign-in; the picker is the demo's way in, and the database decides what each persona may see).
- **Simulators:** https://sims.prats.uspark.space — the landing page links to the payroll system (PeopleCore) and the bench ERP, the outside systems the app talks to. Same login.
- The hosted demo scores CVs with a **free fake model**, so scores are repeatable and no money is spent. Real AI only runs locally, with your own key (section 8).

**Try this (about 10 minutes):**

1. **See the evidence.** Pick *Carbon Bank · Recruiter* → **Requisitions** → "Corporate Credit Director" → open its run under **Past runs**. Every band comes with claim-by-claim quotes taken from the masked CV, "Missing signals" where a claim has no support, and the whole CV was read (over 10,000 characters; the old tool cut it at 4,096).
2. **Try to break it.** In the same run, one row reads **Held for review: possible hidden contact**: its CV hides an email written in words, and nothing from it was sent to the model. Then pick *Silico · Pod A* → **Pod Demands** → "Principal Java Architect" and open its run: one candidate's card shows **possible instructions in CV** (a hidden "Rank 99%" line); the band still comes from the evidence. To feed it your own tricky CVs: *Silico · Pod A* → **Board imports** → **Load sample: tricky CVs**.
3. **Use the kill-switch.** Pick *Carbon Bank · HR exec* → **Requisitions** → **Pause AI screening**. Switch to *Carbon Bank · Recruiter* and try to screen: "AI screening is paused for your company. Ask the HR exec to resume it." (Press **Resume AI screening** afterwards: the demo is shared.)
4. **Send a guest approval link.** As *Carbon Bank · Recruiter*: **Shortlists** → new shortlist → add a candidate → **Share with hiring manager** → copy the link (it is shown once). Open it in a private window: no login, a masked CV, **Approve / Reject** with a reason. Back in the recruiter's window the decision is on the shortlist; press **Revoke** and the link stops working.
5. **Switch the client.** Pick *Silico · Pod A* in the persona picker: same product, now "Silico Talent Platform" with top navigation, "Pod Demands" and "Internal Bench (Rolling Off)". A Silico guest link opens with Silico's brand and none of ours.

The full click-by-click guide, with failure paths for every feature, is [docs/guide/HOW-TO.md](docs/guide/HOW-TO.md).

## 3. What we built

![Carbon Bank screening run: bands with quoted, masked evidence](docs/readme/carbon-bank-screening.png)

![Silico screening run: the same screen in Silico's white-label shell](docs/readme/silico-screening.png)

**Carbon Bank**
- Imports from ITviec, TopDev and LinkedIn exports in seconds instead of chunks of 25 (the upload returns at once and a worker reads the file), with duplicates merged by email or phone.
- Requisitions need **two approvers in parallel** (Branch manager and HQ/Risk), each with their own database login; decisions are append-only.
- Blind CVs hide salary; a confidential executive record is visible only to the HR exec and is never sent to the AI.
- AI screening with quoted evidence; guest review links for the Risk Committee, who have no seat in the system.
- Interviews with blind scorecards for two panelists; offers with every counter-offer kept: Branch sign-off, plus HQ/Risk when the offer is out of band (enforced by the database, even in raw SQL).
- Hires are checked while the recruiter can still fix them (12-digit national ID, 42 branch codes), held automatically during the 48-hour payroll lock, and sent within 5 seconds of the lock lifting.

**Silico**
- A shared pool of 40 engineers across three pods, searched in one go; each pod's notes, submittals and hires stay private, and no page ever names another pod.
- **Bench ERP both ways:** a signed roll-off event makes the engineer searchable at once; placing someone signs a webhook out, retries on failure, and withdraws the other pods' submittals in the same transaction. A pod about to pitch an engineer another pod already pitched sees a warning and must say why.
- Seats open automatically from the client's ERP (no approval step); blind CVs hide past employers.
- **White-label:** Silico's own name, colours, top navigation and vocabulary, including on guest pages. No cost figures for recruiters. A Delivery lead role sees the whole company read-only, can erase imported candidates and flips the AI switch.

**Both**
- Job posting to ITviec, TopDev, LinkedIn and a public careers page, taken down when the requisition closes.
- Erasure and retention, a live event console and an impact panel, and a demo inspector drawer for the presenter.

## 4. Shared core vs client config

The Data Room asks us to prove that most of the solution is shared between Carbon Bank and Silico and that client differences sit in configuration and adapters, not in forks. Its target band is **60–75% shared, 25–40% client configuration and adapters**, measured across modules, workflows and services rather than lines of code. So the primary measure here is **by capability**.

**Method.** We list the 26 capabilities the app demonstrates (the same ones as in the [diagram](docs/diagrams/system.svg) and the [guide](docs/guide/HOW-TO.md)); each counts once. For each, we ask what a *new* client would have to do to get it:

- **Shared core:** nothing. It works unchanged.
- **Shared core + client configuration:** add a configuration entry (words, theme, roles, switches, which fields to mask). No new code.
- **Client-specific adapter:** write new code for that client's own system or policy.

"Shared logic" below means the first two classes: the behaviour is written once. The classification is our judgement; the last column names the file where the difference lives, so every row can be checked. A capability a client does not use is left out of that client's percentages.

| # | Capability | Class | Used by | Why, and where the difference lives |
| --- | --- | --- | --- | --- |
| 1 | Board import, dedupe, review queue | Core | Both | Same parsers and rules for every client (`app/adapters/inbound/`) |
| 2 | Cross-pod search, pod-private notes | Core | Both | Isolation is row-level security, not client code |
| 3 | AI scoring: bands, quote check, cache | Core | Both | The scorer is chosen by a flag, never per client (`app/adapters/scoring/`) |
| 4 | Human-in-the-loop rules | Core | Both | Reason for a low band, recorded disagreement: identical for everyone |
| 5 | Double-pitch warning across pods | Core | Both | Fires when another pod already submitted someone; Carbon Bank has one pod, so it never fires there |
| 6 | Spend cap and ledger | Core | Both | One platform-wide cap, checked in the database |
| 7 | Outbox queue, retries, idempotency | Core | Both | One queue for every outbound message |
| 8 | Tenant and pod isolation, database roles | Core | Both | Same roles and policies for every client |
| 9 | Audit events and personal-data scan | Core | Both | One allow-list and one scan |
| 10 | Privacy masking | Core + config | Both | Which fields to hide is configuration: salary (Carbon Bank), past employers (Silico) |
| 11 | Evidence card, screening run page | Core + config | Both | Whether recruiters see cost, and the words, are configuration |
| 12 | Shortlists and sharing | Core + config | Both | Button and reviewer wording per client (`share_ui`) |
| 13 | Guest review links | Core + config | Both | Brand and header per client; neutral for Carbon Bank, Silico's own for Silico |
| 14 | Interviews, blind scorecards | Core + config | Both | Time zone and internal panelists per client (`interview_ui`) |
| 15 | AI kill-switch | Core + config | Both | Which role may flip it and how messages name them |
| 16 | Erasure and retention | Core + config | Both | Which roles may erase; wording names the client's system |
| 17 | Job posting and careers page | Core + config | Both | Same board adapter; the list of boards per client (`posting_channels`) |
| 18 | Impact panel | Core + config | Both | Which tiles and labels per client (`impact_tiles`) |
| 19 | Theme and terminology | Core + config | Both | White-label is a stylesheet and a vocabulary entry (`ui_theme`) |
| 20 | Multi-pod placement lock | Core + config | Silico only | A switch (`placement_locks_candidate`) that is on for Silico and off for Carbon Bank |
| 21 | Requisition approvals | Adapter | Both | The policy is each client's approval adapter: Branch + HQ/Risk in parallel vs seats opened by the ERP |
| 22 | Offer sign-off and counter-offers | Adapter | Both | The sign-off steps come from the approval adapter (Branch, plus HQ/Risk out of band, vs none); versioning is core |
| 23 | Hire hand-off to the client's system | Adapter | Both | PeopleCore hand-off vs signed Bench ERP webhook (`app/adapters/carbon_bank/`, `app/adapters/silico/`) |
| 24 | Hold while the client's system is locked | Adapter | Both | Each adapter reads its own system's "locked" answer: the 48-hour payroll lock vs the ERP refusing writes |
| 25 | Directory check: national ID, branch code | Adapter | Carbon Bank only | PeopleCore's rules; Silico has no company directory |
| 26 | Bench ERP roll-off events in | Adapter | Silico only | Signed events and availability are Bench ERP's (`app/adapters/inbound/erp_events.py`) |

**Result (counted from the table above):**

| | Core | Core + config | Adapter | Shared logic (core + config) |
| --- | ---: | ---: | ---: | ---: |
| All 26 capabilities | 9 (34.6%) | 11 (42.3%) | 6 (23.1%) | **20 of 26 (76.9%)** |
| Carbon Bank (24 used) | 9 (37.5%) | 10 (41.7%) | 5 (20.8%) | **19 of 24 (79.2%)** |
| Silico (25 used) | 9 (36.0%) | 11 (44.0%) | 5 (20.0%) | **20 of 25 (80.0%)** |

**Read it honestly.** Shared logic comes out at 77–80%, a little above the Data Room's band of 60–75%; only 35% of capabilities need no client configuration at all. A capability that is 5 lines of config counts the same as one that is 500 lines of adapter, and the classification is ours, so treat the percentages as a map of where client differences live rather than a precise score. A third client would mean one configuration entry plus adapters for roughly the 5–6 capabilities in the last class; an automated test fails if the core ever names a client or one of its systems.

*By code volume, about 90% is shared (89.9% of Python files, 95.0% of Python lines, 98.8% of routes, all 51 templates), because client behaviour lives in configuration and small adapters. Rerun it with [scripts/measure_shared_core.sh](scripts/measure_shared_core.sh); it counts everything under `app/` except the simulators, and treats a client's adapter folders, the tenant configuration, Silico's stylesheet and the Bench ERP inbound adapter as client-specific.*

## 5. Architecture

- **Diagrams:** [what we built](docs/diagrams/system.svg) (the picture at the top) and [one candidate's journey](docs/diagrams/journey.svg), which marks every human decision and where AI may not decide. Sources and PNGs are in [docs/diagrams/](docs/diagrams/).
- **Shape:** one client-neutral core; five ports (company directory, hiring events, approvals, job boards, scoring); a small adapter per client for each port, chosen by configuration. Adapters reach the simulators only over HTTP and never get a database connection.
- **Stack:** Python 3.15.2, FastAPI, psycopg 3 (hand-written SQL, no ORM), Jinja2, htmx 4.0.2 (vendored, no JavaScript build; SHA-256 of the file `fd25ba3fe5e44768756f23862a6daa4f928192199a121e825e882e719bc8aabd`), PostgreSQL 18.6, Docker Compose.
- **Why Postgres for everything.** One database is the **queue** (an outbox table claimed with `FOR UPDATE SKIP LOCKED`, so the worker is safe to run twice), the **cache** (a table of scoring results keyed by a hash of the CV and the criteria) and the **isolation layer** (row-level security on every tenant table). No Redis, no Celery, no second system to keep consistent or to leak across clients.

## 6. Safety and privacy

- **Masking before AI.** The model only ever receives text that went through the masking function: names, contacts, national IDs, profile links and (per client) salary or employers are replaced. A leftover check holds back any CV where something got through, instead of sending it.
- **Per-client data isolation in the database, not in app code.** Row-level security is forced on every tenant table; the app, the worker, guests, approvers, panelists and the eraser each connect as their own database role, and none can switch into another. Without a valid tenant the answer is "not logged in" or zero rows, never a default tenant.
- **Kill-switch.** Each client's AI can be paused by its own admin role; the pause is enforced by the database, stops a run in progress and says so on the page.
- **Spend cap.** Real model calls are behind an explicit flag; every call reserves its worst-case cost first and the $5.00 cap is checked in the database, so two workers cannot overspend it.
- **Injection defense.** CV text is untrusted: lines that look like instructions are flagged, every quote must be a verbatim piece of the masked CV, and the band is computed by our code from the evidence, never taken from the model.
- **Erasure (Decree 13).** An unhired candidate's personal data (details, CV, notes, screening quotes) can be erased on request, and a daily sweep erases inactive records after 365 days without consent or 730 with it. The audit trail stays and holds no personal data. Erasure is refused for hired candidates and for engineers managed in the bench ERP.
- **Humans decide.** AI never rejects or advances anyone. A low-alignment candidate can only advance with a written reason; pitching an engineer another pod already pitched needs an explicit acknowledgement; recruiters can record why they disagree with a score; guests approve or decline; offers need sign-off; a person confirms every hire. No personal data appears in events, logs, webhooks or error messages (automated tests scan them for every seeded name, email, phone and ID).

## 7. Measured results

| What | Result | Where it comes from |
| --- | --- | --- |
| Automated tests | **2,229 passed, 12 skipped, 0 failed** (10 min 30 s). The 12 skipped belong to dashboards we have not built. | `docker compose -p ats-fullapp exec app pytest`, Dec 13 |
| Live proof scripts | **21 of 21, 0 failures** (about 13 min) | `scripts/run_proofs.sh`, Dec 13; each script prints its own totals |
| AI cost per evaluation | **$0.000308** on average over 56 CVs (target: at most $0.08) | live run with DeepSeek Flash through OpenRouter, Dec 9: `scripts/live_calibrate_15.sh`; recorded in `docs/plan/` (search for `0.000308`) |
| Repeat run | **56 of 56 answered from cache**, $0.00 | same run |
| AI latency | median **1.8 s**, p95 **4.1 s** per CV (live model) | same run |
| Bench ERP roll-off reply | median **12 ms**, p95 **18 ms**, max 31 ms over 23 calls (target: under 500 ms) | `scripts/proof_03.sh`, Dec 13 |
| Hand-off after the payroll lock lifts | sent **within 5 s** | `scripts/proof_02.sh`, Dec 13 |
| Blind-CV masking | p95 **4.4 ms** on the largest fixture CV; p95 **47.6 ms** on a 28,000-character CV (budget 50 ms; this check fails about one run in ten on a busy laptop) | `scripts/proof_08.sh`, Dec 13; the flake is noted in the guide |

The live AI figures come from our own 56 fixture CVs, not from real candidates; there are none.

## 8. Run it locally

**You need:** Docker with Compose v2, and free ports 8000 (app) and 8001 (simulators). No Python install and no `.env` file: dummy defaults are built in.

```bash
scripts/fullapp_up.sh                    # builds and starts app, worker, simulators and database (project ats-fullapp)
curl -s http://localhost:8000/healthz    # ready when it prints {"ok":true}
scripts/fullapp_mode.sh demo             # fake model + inspector drawer + the demo CVs (what the hosted demo runs)
```

Open http://localhost:8000 and pick a persona (the simulators are at http://localhost:8001).

**Two modes.** *Demo* uses the free fake model, shows the inspector drawer and loads the demo CVs. *Proof* uses a deterministic stand-in scorer and is what the tests and proof scripts require; switch with `scripts/fullapp_mode.sh proof` before running them, and back to demo afterwards. The proofs refuse to run while the demo CVs are loaded, so reset first (below).

```bash
docker compose -p ats-fullapp exec app pytest   # the test suite (about 10 min)
scripts/fullapp_mode.sh proof && scripts/run_proofs.sh   # all proof scripts (about 13 min); they wipe and re-seed the demo data
docker compose -p ats-fullapp down              # stop; never add -v unless you want to wipe the database
```

Every command names the project `ats-fullapp`. A clean slate is `docker compose -p ats-fullapp exec app python -m app.seed --reset`; use it on purpose, it deletes everything.

**Real AI (optional, costs money).** Put `AI_SCORING_LIVE=1` and `OPENROUTER_API_KEY=…` in a file named `.env.live`, which git ignores. Only `scripts/live_smoke_15.sh` and `scripts/live_calibrate_15.sh` read it, against the test database, with masked text only and a $4.00 total limit on top of the $5.00 database cap; `--dry-run` shows what would be sent without sending anything. Never put the key in `.env`: the hosted server refuses to start with a live key, and the live scripts check afterwards that the app and worker never received one.

## 9. Known limits and Phase 2

Not built, on purpose, and honest about it:

- **Scanned PDFs and OCR.** Imports use structured board exports with the CV as text; we do not read PDF or Word files.
- **Codility and other assessment integrations.** A CV may mention a test result; we do not fetch one.
- **Headhunter agencies** and their dispute handling for Silico.
- **Retention per pod.** One retention window per company (365 or 730 days), not one per pod.
- **English/Vietnamese interface toggle.** The interface is English only; Vietnamese appears in names and CVs.
- **Name search sent as a POST.** Search terms currently travel as a query parameter on background requests.
- **Real sign-in (SSO).** The persona picker stands in for it; guest links use real signed, expiring tokens.
- **Live payroll, ERP and job-board connections.** Those are simulators.
- **Executive dashboards and charts, and email or calendar delivery.** Counters show on the impact page; links and slots are managed inside the app.
- **Blind-CV speed on very long CVs** sits close to its 50 ms budget (section 7).

## 10. Repo map

| Path | What is there |
| --- | --- |
| `app/core/` | The client-neutral core: import, masking, screening, shortlists, offers, hires, erasure, locks |
| `app/ports/`, `app/adapters/` | The five ports and each client's adapters (Carbon Bank, Silico, boards, scoring) |
| `app/config/tenants.py` | Per-client configuration: vocabulary, theme, approval and hand-off choices |
| `app/web/` | Pages, routes and templates; `app/worker.py` is the background worker |
| `app/sims/` | The simulators: payroll, bench ERP, job boards, fake AI model |
| `db/migrations/` | Database schema, security roles and row-level-security policies |
| `fixtures/` | Board exports, demo CVs and tricky CVs used by the seed, tests and demo |
| `tests/`, `scripts/` | The test suite; start-up, mode, proof, reset and measurement scripts |
| `docs/guide/HOW-TO.md` | Click-by-click guide for every feature |
| `docs/deploy/RUNBOOK.md` | Hosting: server, HTTPS, reset and update steps |
| `docs/diagrams/`, `docs/readme/` | The two diagrams; the screenshots in this README |
| `docs/adr/`, `docs/roadmap/`, `docs/spec/`, `docs/plan/` | Decisions, roadmaps, specifications and plans with their proof logs |
| `docs/case-facts.md`, `docs/clinic/`, `docs/handout.html` | The case facts, Data Room and handout the numbers come from |
| `docs/artifacts/` | Course submission artifacts |
| `CLAUDE.md` | The working rules and hard constraints for building this repo |
