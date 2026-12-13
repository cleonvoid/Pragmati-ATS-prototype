# CLAUDE.md: Pragmati ATS prototype (FDE course, Artifact 10)

## What this is
A full-stack prototype of recruiting workflows for two clients, Carbon Bank and Silico, of "Pragmati", a fictional AI-ATS vendor from a course case study. Every outside system is a mock. The backend is real: queues, RLS and signed webhooks actually work. Prefer plain, readable code: Hoang, the developer, must be able to explain every line.

Week 3 is graded; its state is kept by the tag `week3-submission`. Work happens on `full-app`: ROADMAP-03, rows 08–15 ([ADR-2026-002](docs/adr/ADR-2026-002.md)).

## How we work
- Every change follows the **workflow skill** (`.claude/skills/workflow/SKILL.md`): size the request first (small change, small feature, bug or feature); a feature goes through INTENT → SPEC → PLAN → BUILD → PROOF. Load it before you start or resume a step.
- **STOP for Hoang's OK after every step and every card**, with a summary of 12 lines or fewer, then commit.
- **Model:** use Opus for any card touching security, personal data, RLS or DB roles, locks and concurrency, signatures, migrations, the outbox or a 500 ms path. Use Sonnet for pages, templates, fixtures, README, and cards whose tests are already written.
- Build only what a row of the active roadmap builds (small changes and bugs need no row). For anything else, offer to add it to the active roadmap or park it (see the skill).
- Don't add a dependency, service or framework that isn't in Stack without asking. If a rule is unclear or contradicts a SPEC, ask; don't guess.
- Area rules load by path from `.claude/rules/`: database, core, web and tests.

## Read first
- `docs/roadmap/ROADMAP-03.md` (active rows) and the row's INTENT, SPEC and PLAN.
- `docs/case-facts.md`: domain facts and seed data. `docs/handout.html`: the case (as-is flows in `CARBON_FLOWS` / `SILICO_FLOWS`, to-be steps in `TO_BE`; use them for intent only, and where they disagree with the rules, the rules win). `docs/adr/`: decisions.

## Stack (fixed versions)
- Python 3.15.2 (`python:3.15.2-slim`), FastAPI, psycopg 3 (SQL by hand or SQLAlchemy Core, no ORM), Jinja2, pytest, uvicorn, httpx, PyJWT (HS256 only), python-multipart. Pin every package in `requirements.txt`. If pip tries to build a package from source because there's no 3.15 wheel, stop and tell Hoang.
- htmx **4.0.2**, vendored (not htmx 2: see `.claude/rules/web.md`). No React, no JS build step.
- PostgreSQL 18.6, `postgres:18.6-alpine3.24` (don't change the tag; the volume mounts at `/var/lib/postgresql`). Postgres is also the queue (`outbox` + `FOR UPDATE SKIP LOCKED`). No Redis, Celery or Kafka.
- Compose services: `app` (:8000), `worker` (`python -m app.worker`), `sims` (`uvicorn app.sims.main:app`, :8001), `db`, `init`.

## Architecture (ADR-2026-001; graded)
- One client-neutral core, with per-client adapters chosen by `app/config/tenants.py`. `app/core/` never names a tenant, a client system (PeopleCore, VN-PaySync, Bench ERP) or "payroll" (`tests/test_no_core_branching.py`). A new client is a new adapter, never a change to the core.
- Ports (`app/ports/`): `HcmDirectoryPort`, `HiringEventsPort`, `ApprovalPort`, and `JobBoardPort` (Carbon Bank: `PeopleCoreDirectory`, `PeopleCoreHandoff`, `MatrixApproval`, `SimJobBoards`; Silico: `NoHcmDirectory`, `BenchErpEvents`, `ClientErpApproval`, `SimJobBoards`). `ScoringPort` (row 15) is client-neutral and chosen by a flag, not per tenant: `StandInScorer` by default, `SimScorer` (the sims fake model, free, faults on cue) with `AI_SCORING=sim`, `OpenRouterScorer` only with `AI_SCORING_LIVE=1` (in prod only behind the gate: both caps set and a real key, which reaches the worker only; ADR-2026-002, Dec 13 amendment). Storage is Postgres with RLS.
- Inbound adapters open the transaction and set tenant context. Outbound adapters never receive a DB connection. Adapters reach the simulators only over HTTP.

## Hard rules
- **Branches:** feature branches are cut from `full-app` and merged back with `--no-ff` after Hoang's OK. Never move or delete the tag `week3-submission`.
- **Every compose command names the project `ats-fullapp`:** `-p ats-fullapp`, or `source scripts/fullapp_env.sh` in a script. Run `docker compose -p ats-fullapp down` (no `-v`; the one exception, abandoning a feature, is in the database rules) before switching branches. Only `scripts/proof_deploy.sh` uses another project, its throwaway `ats-deployproof` (own volumes, random secrets, removed with `down -v` on exit).
- **No personal data** (name, email, phone, national ID, CV text) in events, logs, webhook payloads, error messages, URLs or query strings. Refer to people by `candidate_id` or `hire_id`. `emit()` enforces an allowlist.
- **Isolation is enforced in the database, not in app code:** FORCE RLS on every tenant table, the app connects as a role that doesn't own the tables, and each kind of caller has its own DB role (app, worker, integration, guest, masker, approvers, panelists, eraser). No role is a member of another caller's role, so none can `SET ROLE` into it. Without a valid tenant context the answer is `401` or zero rows, never a default tenant.
- **Never show another pod's name; hires and notes are pod-private; tenant and pod isolation is enforced in the DB.**
- **Guests and every masked view read CV text and contacts only through `mask()`.** `pragmati_guest` can read no raw CV or contact column.
- **Lock rows in one order:** requisition → offer → shortlist → guest link → outbox → job posting → import job → import row → candidate → hire → submittals → screening result → scoring reservation → scoring ledger → screening run → interview, only through `app/core/locks.py`: `lock_for_update` takes them, and the outbox row, the import job, submittals and the four screening ranks are reported to `note_locks` just before the statement that locks them ( detail in `.claude/rules/core.md`).
- **A migration that has run anywhere is never edited:** add a new one (checksums enforce it, and a hook blocks the edit).
- **Commit before `git checkout`, `reset`, `stash`, `restore` or `clean`** when there's uncommitted work; these commands ask for permission. To read an old version, use `git show <rev>:<path>`.
- **Keep the guide true:** any change that alters a step, label, persona or known issue documented in `docs/guide/HOW-TO.md` updates the guide in the same commit (small changes and bug fixes too, not just rows).
- **Before a merge:** the full suite (quote the `N failed, M passed` line) and, if templates or CSS changed, every proof script via `scripts/run_proofs.sh`.
- **Triage:** a leak or an isolation failure gets fixed now; over-masking or a fail-safe hold-back becomes a known limit (a backlog stub, see the skill).
- **AI screening (row 15):** real model calls only behind the flag, spend cap enforced in the database, masked text only, stand-in in tests: see ADR-2026-002.
- **Secrets:** each new one goes in `.env.example` with a dummy value. `.env` is never read or committed.

## Commands
- `scripts/fullapp_up.sh` (= `docker compose -p ats-fullapp up --build -d`): app on :8000, sims on :8001, worker, db.
- `docker compose -p ats-fullapp exec app pytest`: the full suite. For one file: `… exec app pytest tests/test_lock_order.py`.
- `scripts/run_proofs.sh`: every proof script.
- `docker compose -p ats-fullapp exec app python -m app.seed --reset`: wipe and re-seed (only on purpose). Plain `python -m app.seed` (the `init` service, on every start) applies migrations and seeds only an empty DB.
- `docker compose -p ats-fullapp exec app python -m app.seed --reset-hires`: clears only Carbon Bank's hires, their outbox rows and the PeopleCore simulator's received hires, sets the lock back to `auto` and restores the 3 seeded hires. Silico data and imports survive. It writes a `demo_reset` event.
