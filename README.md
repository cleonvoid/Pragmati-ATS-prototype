# Pragmati: an AI recruiting workbench for two very different clients

![What we built: one shared core, per-client configuration, a safety layer, and the outside systems](docs/diagrams/system.svg)

## 1. What Pragmati is

Pragmati is an applicant-tracking system (ATS) that has to serve **Carbon Bank** and **Silico** from one codebase, without turning into a custom-development shop. They hire in opposite ways. Carbon Bank (3,400 staff, 42 branches) pushes every hire through spreadsheets, a Friday upload window and a 48-hour payroll lock: time-to-offer is 46 calendar days against a target of 24, and the Friday upload burst hits a 6,840 ms P99 and 18.7% HTTP 504 errors. Silico (1,900 engineers, 18 client pods, 180+ placements a quarter) loses engineers to pods that never hear about them: when someone rolls off a project only the original pod is told, so 17 of 18 pods never see it, and going from a client request to a shortlist takes 5 days against a target of under 4 hours.

On top of that, AI screening is unaffordable as it stands: $4.12 per run, and 19.4% gross margin on Silico against a 65% floor; the target is at most $0.08 per evaluation. This prototype is the answer: a shared core, two thin client configurations, AI that only ever sees masked text, and humans who make every decision. All outside systems (payroll, the engineering-bench ERP, job boards, the AI model on the hosted demo) are simulators, but the backend is real: queues, row-level security, signed webhooks and the spend cap all work.

Sources for the numbers above: [docs/case-facts.md](docs/case-facts.md), the [Data Room update](docs/clinic/pragmati_clean_data_room_update_v2_0.md) and the [case handout](docs/handout.html).

## 2. Live demo

- **App:** https://prats.uspark.space — the browser asks for a login first; **the credentials are in the submission email**. Then pick a persona (there is no real sign-in; the picker is the demo's way in, and the database decides what each persona may see).
- **Simulators:** https://sims.prats.uspark.space — the landing page links to the payroll system (PeopleCore) and the bench ERP, the outside systems the app talks to. Same login.
- **Which model scores the CVs.** By default the hosted demo uses a **free fake model**: scores are repeatable and no money is spent. Its operator can switch it to the **real model** (DeepSeek through OpenRouter); that only works when the server has the live flag, both spend caps and the key, and the key is removed after Dec 19. With real AI on, spending is capped at **$3.00 in total and $0.50 a day**, enforced in the database: over a cap, screening pauses with a banner, nothing more is spent and the CVs can be retried later. If the provider fails on 3 different CVs in a row, the rest of that run is scored by the fake model and each of those cards says **Scored by fallback model**. You can also run real AI locally with your own key (section 8).
- **Please don't upload real personal data to the demo.** Use made-up candidates only (the seed data is made up). CV text goes to the model only after masking, but masking is a prototype scrubber, not a guarantee, and nothing here is built or checked for real people's data.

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

The Data Room (v2.0, section 4 and line 19) asks for **60–75% Shared Core and 25–40% Tenant Config & Adapters**, measured across modules, workflows, services, API contracts and UI components, not lines of code, with client configuration counted on the client side. Its matrix has capability layers as rows and the columns Shared Core, Carbon Bank Adapter/Config, Silico Adapter/Config and Phase 2. This section uses that shape and that definition.

**Method.** One unit is one of:

- **Module:** a Python file under `app/` (not the simulators, `seed.py` or `__init__.py`). A client adapter file counts on that client's side; the Bench ERP inbound adapter counts for Silico.
- **Workflow:** one of the 26 capabilities in the table below. Its engine is one shared unit. If the class is *Core + config* or *Adapter*, each client that uses it adds one unit on its own side: its config entry or its adapter. A capability only one client uses adds a unit for that client only.
- **Service:** a compose service of the product (`app`, `worker`, `db`, `init`; `sims` is an outside system).
- **API contract:** an HTTP route the app serves, a port interface (5), or a call to a client's own system (PeopleCore: 2, Bench ERP: 1). The Bench ERP inbound route counts for Silico.
- **UI component:** a template or a stylesheet. Only `silico-theme.css` is client-side; Carbon Bank's theme is a config entry.

The 26 capabilities (the same as in the [diagram](docs/diagrams/system.svg) and the [guide](docs/guide/HOW-TO.md)); the classification and the layer are our judgement, and the last column names where the difference lives:

| # | Capability | Layer | Class | Used by | Why, and where the difference lives |
| --- | --- | ---: | --- | --- | --- |
| 1 | Board import, dedupe, review queue | 1 | Core | Both | Same parsers and rules for every client (`app/adapters/inbound/`) |
| 2 | Cross-pod search, pod-private notes | 3 | Core | Both | Isolation is row-level security, not client code |
| 3 | AI scoring: bands, quote check, cache | 1 | Core | Both | The scorer is chosen by a flag, never per client (`app/adapters/scoring/`) |
| 4 | Human-in-the-loop rules | 1 | Core | Both | Reason for a low band, recorded disagreement: identical for everyone |
| 5 | Double-pitch warning across pods | 3 | Core | Both | Fires when another pod already submitted someone; Carbon Bank has one pod, so it never fires there |
| 6 | Spend cap and ledger | 1 | Core | Both | One platform-wide total cap and daily cap, checked in the database |
| 7 | Outbox queue, retries, idempotency | 4 | Core | Both | One queue for every outbound message |
| 8 | Tenant and pod isolation, database roles | 2 | Core | Both | Same roles and policies for every client |
| 9 | Audit events and personal-data scan | 2 | Core | Both | One allow-list and one scan |
| 10 | Privacy masking | 2 | Core + config | Both | Which fields to hide is configuration: salary (Carbon Bank), past employers (Silico) |
| 11 | Evidence card, screening run page | 1 | Core + config | Both | Whether recruiters see cost, and the words, are configuration |
| 12 | Shortlists and sharing | 3 | Core + config | Both | Button and reviewer wording per client (`share_ui`) |
| 13 | Guest review links | 3 | Core + config | Both | Brand and header per client; neutral for Carbon Bank, Silico's own for Silico |
| 14 | Interviews, blind scorecards | 3 | Core + config | Both | Time zone and internal panelists per client (`interview_ui`) |
| 15 | AI kill-switch | 1 | Core + config | Both | Which role may flip it and how messages name them |
| 16 | Erasure and retention | 2 | Core + config | Both | Which roles may erase; wording names the client's system |
| 17 | Job posting and careers page | 4 | Core + config | Both | Same board adapter; the list of boards per client (`posting_channels`) |
| 18 | Impact panel | 3 | Core + config | Both | Which tiles and labels per client (`impact_tiles`) |
| 19 | Theme and terminology | 3 | Core + config | Both | White-label is a stylesheet and a vocabulary entry (`ui_theme`) |
| 20 | Multi-pod placement lock | 3 | Core + config | Silico only | A switch (`placement_locks_candidate`) that is on for Silico and off for Carbon Bank |
| 21 | Requisition approvals | 3 | Adapter | Both | The policy is each client's approval adapter: Branch + HQ/Risk in parallel vs seats opened by the ERP |
| 22 | Offer sign-off and counter-offers | 3 | Adapter | Both | The sign-off steps come from the approval adapter (Branch, plus HQ/Risk out of band, vs none); versioning is core |
| 23 | Hire hand-off to the client's system | 4 | Adapter | Both | PeopleCore hand-off vs signed Bench ERP webhook (`app/adapters/carbon_bank/`, `app/adapters/silico/`) |
| 24 | Hold while the client's system is locked | 4 | Adapter | Both | Each adapter reads its own system's "locked" answer: the 48-hour payroll lock vs the ERP refusing writes |
| 25 | Directory check: national ID, branch code | 4 | Adapter | Carbon Bank only | PeopleCore's rules; Silico has no company directory |
| 26 | Bench ERP roll-off events in | 4 | Adapter | Silico only | Signed events and availability are Bench ERP's (`app/adapters/inbound/erp_events.py`) |

**Result** (`python3 scripts/measure_units.py` counts every cell; the Phase 2 column is typed by hand from section 9 and is outside the percentages, as in the Data Room):

| Capability layer | Shared Core | Carbon Bank Adapter/Config | Silico Adapter/Config | Phase 2 (not built) |
| --- | --- | --- | --- | --- |
| **1. Ingestion, parsing and AI trust** | **51** (92.7%): 15 modules (import parsers, scoring adapters, screening, spend cap), 6 workflows, 19 contracts, 11 UI components | **2:** evidence-card wording and cost visibility; who may pause AI (HR exec) | **2:** the same two entries (Delivery lead pauses AI; no cost shown to recruiters) | **2:** scanned-PDF OCR; Codility badge |
| **2. Privacy, redaction and security** | **28** (87.5%): 14 modules (masking, erasure, events, locks, RLS session), 4 workflows, 3 contracts, 5 UI components, 2 services | **2:** mask salary; who may erase (HR exec) | **2:** mask past employers; who may erase (Delivery lead) | **2:** retention per pod; real sign-in (SSO) |
| **3. Candidate master, workflows and reviews** | **117** (86.7%): 20 modules, 10 workflows, 54 contracts (routes), 32 UI components, 1 service | **8:** `MatrixApproval` and 7 workflow entries (share wording, guest brand, time zone, impact tiles, theme and terms, requisition approval steps, offer sign-off steps) | **10:** `ClientErpApproval`, `silico-theme.css`, 8 config entries (the same 7, plus the multi-pod placement lock) | **3:** headhunter-agency log; Vietnamese interface; dashboards, email and calendar |
| **4. External ports and sync** | **34** (69.4%): 12 modules (outbox, hires, postings, ports, worker), 6 workflows, 10 contracts, 5 UI components, 1 service | **7:** `peoplecore.py` (directory and hand-off adapters), 2 PeopleCore calls, 4 workflow entries (board list, hand-off, payroll hold, directory check) | **8:** `BenchErpEvents`, the ERP inbound adapter, 1 Bench ERP call, the inbound route, 4 workflow entries (board list, hand-off, ERP hold, roll-off events) | **1:** live payroll, ERP and board connections |
| **All layers (271 units)** | **230 (84.9%)** | **19 (7.0%)** | **22 (8.1%)** | 8, not counted |

By unit type:

| Unit type | Shared Core | Carbon Bank | Silico | Total |
| --- | ---: | ---: | ---: | ---: |
| Modules | 61 (92.4%) | 2 (3.0%) | 3 (4.5%) | 66 |
| Workflows | 26 (45.6%) | 15 (26.3%) | 16 (28.1%) | 57 |
| Services | 4 (100%) | 0 | 0 | 4 |
| API contracts | 86 (95.6%) | 2 (2.2%) | 2 (2.2%) | 90 |
| UI components | 53 (98.1%) | 0 | 1 (1.9%) | 54 |
| **All units** | **230 (84.9%)** | **19 (7.0%)** | **22 (8.1%)** | **271** |

**Read it honestly.** By this method the shared core is **84.9%**, above the Data Room's 60–75%; client adapters and config are 15.1%, below its 25–40%. The reason: 144 of the 271 units are API contracts (mostly routes) and UI components, which are written once whatever the client, while the units where clients differ are few. Count only workflows and the shared share falls to 45.6%, because there each client's config entry counts as much as the engine. Two more things move the figure. A module and the workflow it implements are both counted (an adapter file is a module and a workflow unit), and a config entry counts as one unit however many keys it holds: counting every key in `tenants.py` as its own client unit (27 for Carbon Bank, 29 for Silico, in place of the 21 workflow entries) gives 230 of 306, **75.2%**. So the result sits between 75% and 85% depending on that one choice. A new client would be one config entry per capability it uses plus adapters for the capabilities in the *Adapter* class; an automated test fails if the core ever names a client or one of its systems.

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
- **Spend cap.** Real model calls are behind an explicit flag; every call reserves its worst-case cost first and the caps are checked in the database ($5.00 in total at most; the hosted demo uses $3.00 in total and $0.50 a day), so two workers cannot overspend them. Over a cap a run pauses with a banner; it never switches to another model silently.
- **Injection defense.** CV text is untrusted: lines that look like instructions are flagged, every quote must be a verbatim piece of the masked CV, and the band is computed by our code from the evidence, never taken from the model.
- **Erasure (Decree 13).** An unhired candidate's personal data (details, CV, notes, screening quotes) can be erased on request, and a daily sweep erases inactive records after 365 days without consent or 730 with it. The audit trail stays and holds no personal data. Erasure is refused for hired candidates and for engineers managed in the bench ERP.
- **Humans decide.** AI never rejects or advances anyone. A low-alignment candidate can only advance with a written reason; pitching an engineer another pod already pitched needs an explicit acknowledgement; recruiters can record why they disagree with a score; guests approve or decline; offers need sign-off; a person confirms every hire. No personal data appears in events, logs, webhooks or error messages (automated tests scan them for every seeded name, email, phone and ID).

## 7. Measured results

| What | Result | Where it comes from |
| --- | --- | --- |
| Automated tests | **2,229 passed, 12 skipped, 0 failed** (10 min 30 s). The 12 skipped belong to dashboards we have not built. | `docker compose -p ats-fullapp exec app pytest`, Dec 13 |
| Live proof scripts | **22 of 22, 0 failures** (about 14 min) | `scripts/run_proofs.sh`, Dec 13; each script prints its own totals |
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

**Real AI (optional, costs money).** Put `AI_SCORING_LIVE=1` and `OPENROUTER_API_KEY=…` in a file named `.env.live`, which git ignores. Only `scripts/live_smoke_15.sh` and `scripts/live_calibrate_15.sh` read it, against the test database, with masked text only and a $4.00 total limit on top of the $5.00 database cap; `--dry-run` shows what would be sent without sending anything. Never put the key in `.env`: the live scripts check afterwards that the app and worker never received one. The hosted server runs live only when its operator turns it on with both spend caps and the key, which reaches the worker only ([RUNBOOK](docs/deploy/RUNBOOK.md) section 9).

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
- **More things to hide in blind CVs.** Place of birth, nationality, salary written in short form ("35tr", "35M", "2.5k") and a merged candidate's earlier names can still show in a blind CV today. All four will be hidden in Phase 2 (B-82). Two-letter first names such as "An" or "Vy" stay visible on purpose: they are also ordinary words, and hiding them would hide too much.
- **Erasure is enforced by application-level locks;** a database-level guard on every candidate-linked table is designed (Phase 2).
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
