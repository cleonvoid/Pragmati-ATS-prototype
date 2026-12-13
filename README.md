# Pragmati AI-ATS Prototype

A full-stack recruiting prototype for two fictional clients of **Pragmati** (a course case study): **Carbon Bank** (a bank) and **Silico** (an offshore engineering firm).

Both clients run on one shared, client-neutral core (`app/core/`). Every client difference lives in adapters (`app/adapters/`) and tenant config (`app/config/tenants.py`). The backend is real: FastAPI, Jinja2 with vendored htmx 4.0.2, PostgreSQL 18.6 with forced row-level security (RLS), Postgres as the outbox queue, and HMAC-SHA256 signed webhooks. Outside systems (PeopleCore / VN-PaySync and Bench ERP) are local simulators (`sims`).

## Branches

| Branch | Purpose |
| --- | --- |
| `main` | Week 3 submission, graded; the tag `week3-submission` keeps that state. No longer frozen. |
| `full-app` | Integration branch for all later work (blind CV, guest links, approvals, AI screening, erasure, demo controls, hosted demo, and review fixes). |
| `release/final` | Tested demo version used for recordings and the hosted demo (fast-forwarded from `full-app` at each freeze). |

## What's built

![What we built: shared core, client configs, safety layer, outside systems](docs/diagrams/system.svg)

Solid border = real, dashed = simulated. The [candidate's journey](docs/diagrams/journey.svg) shows each human decision and where AI may not decide (sources and PNGs in `docs/diagrams/`).

- **Shared pool** (`main`, `full-app`, `release/final`) — Async board imports (ITviec ZIP/JSON, TopDev CSV, LinkedIn CSV) with idempotent `202` replies, email/phone deduplication, review-row editing, cross-pod search, pod-private notes, and an HR-only restricted candidate (`exec_band_L9`).
- **Payroll hand-off** (`main`, `full-app`, `release/final`) — Carbon Bank offers validate 12-digit national IDs and 42 branch codes against PeopleCore before queueing, hold hires on `423` during the 48-hour payroll lock, and send them automatically within 5 s once the lock lifts.
- **Bench ERP** (`main`, `full-app`, `release/final`) — Two-way HMAC-SHA256 signed webhooks for Silico: inbound roll-offs answer `202` (p95 19 ms across 23 calls in `proof_03`), outbound placements retry on failure, and placing an engineer locks out other pods with a 14-day withdrawn-submittals banner.
- **Approvals** (`full-app`, `release/final`) — Carbon Bank requisitions require parallel Branch manager and HQ/Risk approvals (either order, append-only decisions) through separate database logins; Silico seats open automatically from signed Bench ERP events.
- **Blind CV + guest links** (`full-app`, `release/final`) — Deterministic masking hides personal fields per tenant config (Silico also hides employers; Carbon Bank hides salary) with a leftover-PII guard, shared via expiring (24 h or 72 h), revocable guest review links.
- **AI screening** (`full-app`, `release/final`) — Worker-run screening against up to 8 requisition criteria on masked CV text only, with document-hash caching, quote checks, and a database-enforced spend cap.
- **Erasure and retention** (`full-app`, `release/final`) — Carbon Bank HR exec and Silico Delivery lead can erase unhired, non-Bench-managed candidates while keeping `events` append-only and PII-free; a daily worker sweep erases inactive records after 365 days without consent or 730 days with consent.
- **Demo controls** (`full-app`, `release/final`) — Per-tenant DB-enforced AI kill-switch, optional FDE Inspector drawer (`DEMO_INSPECTOR=1`), injectable fake-model faults with Retry (`AI_SCORING=sim`), a 7-CV tricky sample (6 prompt-injection, 1 withheld for leftover email), plus the live Event console and `/impact` panel (console and `/impact` are on `main` too).
- **First-look UX** (`full-app`) — "Start here" landing page with persona tasks, pipeline status and next action on Pool and Candidate, "Not given by the board" for blank fields, contacts with Copy on internal shortlists (never on guest pages), one-click "Share with client" link, plain-English screening failures, and "Disagree with this score" with fixed reasons.
- **Interviews** (`full-app`) — Offer-and-pick interview slots (never auto-booked), panelist double-booking refused by Postgres, reschedule and no-show history kept, times stored in UTC and shown in each party's zone, DB-enforced blind scorecards for two Carbon Bank panelist logins, and pod-private client feedback through the existing guest link.
- **Offers** (`full-app`) — Offers from grade templates with immutable, side-by-side comparable versions; in-band offers need Branch manager sign-off, out-of-band need Branch and HQ/Risk (enforced by a database trigger, even in SQL); accepting a sent offer creates exactly one hire through the existing PeopleCore hand-off.
- **Job posting** (`full-app`) — Publish an open requisition to ITviec, TopDev, LinkedIn (local simulators) and a public read-only careers page through the outbox (one ad per board however often the worker runs); closing the requisition takes the ads down; each posting's source tag flows back into imports.

## Architecture and database roles

One shared, client-neutral domain core (`app/core/`) serves both clients without naming any tenant or client system (enforced by automated tests). Client behavior plugs in through five hexagonal ports (`app/ports/`) selected by `app/config/tenants.py`: `HcmDirectoryPort` (`PeopleCoreDirectory` / `NoHcmDirectory`), `HiringEventsPort` (`PeopleCoreHandoff` / `BenchErpEvents`), `ApprovalPort` (`MatrixApproval` / `ClientErpApproval`), `JobBoardPort` (`SimJobBoards` for both), and client-neutral `ScoringPort` (`StandInScorer`, `SimScorer`, or opt-in `OpenRouterScorer`).

Tenant and pod isolation is enforced in PostgreSQL (`FORCE ROW LEVEL SECURITY` on every tenant table). Each caller connects as its own non-owner role with no role membership in any other caller:

- `pragmati_app` — Internal web routes, scoped to session `app.tenant_id`, `app.pod_id`, and `app.role`.
- `pragmati_worker` — Background outbox worker (`app.role = 'system'`, one tenant per transaction).
- `pragmati_integration` — Signed inbound `POST /v1/erp/events` only (outbox enqueue + events).
- `pragmati_guest` — Expiring guest review links, restricted to one shortlist with zero raw CV or contact access.
- `pragmati_masker` — Short connection used by `mask(purpose="guest")` through a security-definer function for valid links only.
- `pragmati_branch_approver` / `pragmati_risk_approver` (`pragmati_approver`) — Requisitions, append-only decisions, and requisition events only; zero access to candidates or hires.
- `pragmati_panelist_1` / `pragmati_panelist_2` (`pragmati_panelist`) — Carbon Bank interview panelists: assigned interviews and blind scorecards only; no candidate contacts or CV text.
- `pragmati_eraser` — Tenant-wide erasure of unhired personal rows while leaving append-only `events` untouched.
- `sim_role` — Local simulator tables (`sim_*`) only.

## Run it locally

**Prerequisites:** Docker with Compose v2 (`docker compose`) and free ports `8000` (app) and `8001` (sims). No `.env` is required for the default local demo; dummy defaults live in `docker-compose.yml`.

Start the `full-app` (or `release/final`) stack using project name `ats-fullapp`:

```bash
git branch --show-current              # must be full-app or release/final
scripts/fullapp_up.sh                  # = docker compose -p ats-fullapp up --build -d
curl -s http://localhost:8000/healthz  # ready when it prints {"ok":true} (about 5-10 s)
docker compose -p ats-fullapp ps -a    # init = Exited (0); app, sims, worker, db = Up
```

Open http://localhost:8000 and pick a persona. Before picking one, HTTP `401` with the persona picker is expected (there is never a default tenant). Simulators live at http://localhost:8001 (`/sim/peoplecore` and `/sim/bench-erp`).

To enable the FDE Inspector drawer and fake-model fault injection locally, set `DEMO_INSPECTOR=1` and `AI_SCORING=sim` in `.env` (see `.env.example`).

To populate `/impact` with scripted activity over real routes (takes about 10 s; run last):

```bash
scripts/demo_activity.sh
```

Stop the stack without deleting the database (never add `-v` unless you intend to wipe the volume):

```bash
docker compose -p ats-fullapp down
```

### Personas

The top-left picker issues a dev session cookie (8 hours) shared by ports `8000` and `8001`. Anyone can pick any persona; Postgres RLS and role logins enforce what each can see or do. (`full-app` and `release/final` have 8 personas; `main` has 5.)

| Persona | Tenant · pod · role | Branches | Can see / do | Cannot |
| --- | --- | --- | --- | --- |
| Carbon Bank · Recruiter | `carbon_bank` · `cb-ta` · `recruiter` | all | Pool (15 seeded), imports, hires, pod notes; `full-app` adds shortlists, requisitions (create), blind CV, screening | Hidden candidate; decide approvals |
| Carbon Bank · HR exec | `carbon_bank` · `cb-ta` · `hr_exec` | all | Everything Recruiter sees plus hidden candidate (16 seeded); `full-app` adds Erase personal data and AI switch | Decide approvals |
| Carbon Bank · Branch manager | `carbon_bank` · `cb-ta` · `branch_manager` | `full-app`, `release/final` | Approve or reject the Branch manager step on Requisitions (own DB login) | Pool, Impact, Overview, creating requisitions (`403`) |
| Carbon Bank · HQ/Risk approver | `carbon_bank` · `cb-ta` · `risk_approver` | `full-app`, `release/final` | Approve or reject the HQ / Risk step on Requisitions (own DB login) | Pool, Impact, Overview, creating requisitions (`403`) |
| Silico · Pod A / B / C | `silico` · `pod-a` / `pod-b` / `pod-c` · `recruiter` | all | Shared pool of 40 engineers; own pod's notes, placements, withdrawn list, requisitions | Other pods' names, notes, hires, or requisitions |
| Silico · Delivery lead | `silico` · (no pod) · `delivery_lead` | `full-app`, `release/final` | Read-only pool, blind CV, Overview, Impact, console; erase board-imported candidates; flip AI switch | Any pod action (notes, contacts, shortlists, imports, screening, placements: `403`) |

### Reset the database

A normal `up` never wipes data (`init` seeds only an empty database). Use an explicit reset when you want a clean slate:

```bash
# Wipe everything and reload the seed (56 candidates, 3 hires, 6 submittals, 4 pod notes, 40 Bench ERP engineers)
docker compose -p ats-fullapp exec app python -m app.seed --reset

# Clear only Carbon Bank hires, reset payroll lock to auto, clear fault plan, restore 3 seeded hires (imports and Silico stay)
docker compose -p ats-fullapp exec app python -m app.seed --reset-hires
```

## Hosted demo

The `release/final` stack runs on HTTPS behind Caddy with only ports 80 and 443 exposed:

- **ATS:** https://prats.uspark.space
- **Simulators:** https://sims.prats.uspark.space (`/sim/peoplecore`, `/sim/bench-erp`)

Both hosts ask for a browser login first (user `demo`; **password in the submission email**), then show the persona picker. Guest review links (`https://prats.uspark.space/g/...`) skip the login box because the link token is the guest's login.

On the server, reset demo data before a session with `scripts/demo_reset.sh` (add `--with-activity` to fill `/impact`).

## Tests and proofs

Run from the repo root with the `ats-fullapp` stack up. Tests use a separate `pragmati_test` database and leave demo data untouched. Every proof script except `proof_02.sh` wipes and re-seeds the demo database, so run `scripts/demo_activity.sh` afterwards if you want `/impact` filled.

```bash
docker compose -p ats-fullapp exec app pytest   # full test suite (about 10 min)
scripts/smoke_00.sh                             # quick health, worker heartbeat, and seed check (about 7 s)
scripts/fullapp_mode.sh proof                   # required if .env sets DEMO_INSPECTOR=1 or AI_SCORING=sim
scripts/run_proofs.sh                           # all 21 live proof scripts (about 13 min); pass numbers for a subset, e.g. 07 09
scripts/fullapp_mode.sh demo                    # switch back to sim scorer + inspector afterwards
```

**Latest recorded totals:**

| Suite | Result | Source |
| --- | --- | --- |
| Full pytest suite (`full-app`) | **2229 passed, 12 skipped, 0 failed** in 630 s (12 skipped = deferred dashboard tests) | Rerun Dec 13 after FIX-11 |
| All 21 proof scripts (`full-app`) | **0 FAIL** across all 21 — PASS lines: `01` (61), `02` (63), `03` (129, includes `02`), `05` (27), `06` (37), `07` (78), `08` (78), `09` (144), `10` (113), `11` (47), `12` (41), `13` (39), `14` (62), `15` (90), `17` (30), `18` (30), `19` (24), `21` (24), `16` (63), `20` (49), `deploy` (44) | Rerun Dec 13 after FIX-11 (`scripts/run_proofs.sh`) |
| Frozen `main` (`week3-submission`) | **768 passed** in 124 s; proofs `01`, `03` (includes `02`), `05`, `06`, `07` all PASS | `docs/guide/HOW-TO.md` |

## Where to read more

- [`docs/guide/HOW-TO.md`](docs/guide/HOW-TO.md) — Step-by-step clicks, failure paths, simulator controls, proof details, troubleshooting ("If something won't start"), known flakes, and recording checklist.
- [`docs/deploy/RUNBOOK.md`](docs/deploy/RUNBOOK.md) — VPS setup, Caddy HTTPS, `.env.prod`, logs, resets, updates, and `release/final` freeze steps.
- [`CLAUDE.md`](CLAUDE.md) — Fixed stack, hexagonal port/adapter architecture, database role isolation, and hard rules. Vendored `htmx-4.0.2.min.js` SHA-256: `fd25ba3fe5e44768756f23862a6daa4f928192199a121e825e882e719bc8aabd`.

`docs/` layout:

- `docs/adr/` — Architectural decisions (`ADR-2026-002.md` for full-app scope and AI screening rules).
- `docs/diagrams/` — System and candidate-journey diagrams for mentors and judges (Mermaid source, SVG, PNG).
- `docs/roadmap/` — Build roadmaps (`ROADMAP-01.md` to `ROADMAP-03.md`).
- `docs/intent/`, `docs/spec/`, `docs/plan/` — Per-flow intent, specifications, plans, and proof logs.
- `docs/fix/` — Bug-fix records and verification totals (`FIX-01.md` to `FIX-05.md`).
- `docs/backlog/` — Deferred items and known limits (`BACKLOG.md`).
- `docs/case-facts.md`, `docs/clinic/`, `docs/artifacts/` — Case facts and seed data, clinic change log, and course submission artifacts.

## Safety notes

- **Stand-in or sim AI only on the demo.** Local runs default to the deterministic stand-in (`AI_SCORING=standin`). The hosted demo runs the free fake-model simulator (`AI_SCORING=sim`). In `DEPLOY_ENV=prod`, setting `AI_SCORING_LIVE=1` or `OPENROUTER_API_KEY` stops the app and worker from starting.
- **Live AI is opt-in through scripts only.** `scripts/live_smoke_15.sh` and `scripts/live_calibrate_15.sh` read `OPENROUTER_API_KEY` only from a gitignored `.env.live` file, run against the test database, send masked CV text only, and enforce spend caps ($5 database cap in code, $4.00 cumulative script limit; see `docs/adr/ADR-2026-002.md`). Use `--dry-run` to inspect payloads with no network calls.
- **No real personal data.** Every seeded and fixture name, email (`@example.vn`), phone (`+84 900 000 xxx`), national ID (`999…`), and CV is fake. Do not upload real CVs or real personal data. Events, logs, webhooks, and error messages never store or print personal data.
- **Vendored htmx 4.0.2:** `app/web/static/htmx-4.0.2.min.js` SHA-256 `fd25ba3fe5e44768756f23862a6daa4f928192199a121e825e882e719bc8aabd`.
