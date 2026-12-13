# CLAUDE.md slimdown: where each old rule went

Old file: 186 lines, 44.6 KB, all loaded every session. New CLAUDE.md: 51 lines, about 6.8 KB.
Legend: **G** = new CLAUDE.md (always loaded) · **db / core / web / tests** = `.claude/rules/<name>.md` (loaded when a matching path is read) · **skill** = workflow skill · **facts** = `docs/case-facts.md` · **hook / perm** = settings.json · **deleted** with a reason.

## What this is / Read first / How we work
| Old | New home |
|---|---|
| Prototype, mocks, real backend, plain code, Hoang explains every line | G |
| Clinic Sat Dec 5, due Dec 6 23:59 | deleted: stale (past); replaced by the "main frozen / work on full-app" line in G |
| Read first: build-plan source of truth, build order in ROADMAP-01 | G points to ROADMAP-03; build-plan is no longer the source of truth for full-app (ADR-2026-002) |
| handout.html flows, TO_BE, "Rules win" | G |
| session6-deck.txt slide 11 | deleted: Week 3 brief, done |
| Follow WORKFLOW.md, STOP at each step | G (one line) + skill (detail); docs/WORKFLOW.md is now a pointer |
| IDEA/MAP/ENGINEERING not to be created | skill ("Already settled") |
| "This file is not a scaffold; grow it" | skill ("CLAUDE.md and the rules grow"; new: global → G, else the rules file) |
| ROADMAP-01 table rows 00–04, build order, "write ROADMAP-01 in first session" | deleted: stale (ROADMAP-01 done; ROADMAP-03 active) |
| "Keep the loop fast; ~25 build hours" | deleted: stale |
| INTENT from build-plan, ask only gaps; SPEC pre-marks decided edge cases | skill |
| STOP summary ≤ 12 lines | G |
| Over the build-plan block → propose a cut-list item | skill, reworded "past its estimate → propose a cut" (build-plan blocks are past) |
| Missing templates/hook → say so at first STOP | deleted: stale (both exist) |
| No new dependency without asking; ask if unclear | G |
| (new, your change 2) STOP after every card; model rule | G + skill (Model per card, from templates/PLAN.md) |

## Stack
| Old | New home |
|---|---|
| Python 3.15.2, packages, pin, stop on source build | G |
| htmx 4.0.2 vendored, exact URL, never unversioned/npm | G (version) + web (URL, npm warning) |
| htmx 4 differences (inheritance, 4xx swap, fetch/history/events) | web |
| Postgres 18.6 tag, volume path, Postgres as queue, no Redis/Celery/Kafka | G |
| uvicorn/httpx/PyJWT/python-multipart approved Dec 3 | G (list, without the date) |
| worker service; sims service on 8001 | G |
| tests start sims on 127.0.0.1:8101 against pragmati_test | tests |
| No React/JS build; "one docker compose up" | G (the "one compose up" line deleted: contradicted -p ats-fullapp) |

## Architecture
| Old | New home |
|---|---|
| Core has no branches; adapter from tenants.py; graded | G |
| Ports table | G, **updated**: ApprovalPort is built (MatrixApproval / ClientErpApproval), row 10's undone SPEC-10 edit; ScoringPort row 15 |
| Inbound adapters list; board parsers inside import | deleted: discoverable in app/adapters/inbound |
| Worker reads outbox via HiringEventsPort | core (outbox section) |
| Simulator boundary sim_role, HTTP only | G (HTTP only) + db (sim_role grants) |
| Folder layout | deleted: Claude reads the tree (best practice) |
| "Add test_no_core_branching" | G (now "the test checks it"; it exists) |
| API paths and their in/out-of-scope notes | web, **updated**: approve = row 09, DELETE = row 14 (audit #13: the old "don't build" line contradicted ADR-2026-002) |
| Reply < 500 ms on /v1/erp/events | web + core |

## Tenancy, RLS, JWT
| Old | New home |
|---|---|
| Picker personas, dev JWT claims, cookie, pods | web, **updated** with row 10's two approver personas |
| set_config(..., true) middleware | db + web |
| Non-owner app role, FORCE RLS | G (principle) + db (detail) |
| "RLS applies to pod_notes, candidates, tier" | deleted: duplicate of the pod-scoping list, and out of date (audit #8) |
| Pod-scoping table list | db, **updated**: requisitions, requisition_decisions by pod (checked in 013's policies) |
| Approvers roles (row 10) | db |
| Guest JWT, pragmati_guest, masker, guest_link_candidates() | db (roles) + web (JWT, routes) + G (mask() only) |

## Domain facts / Seed / Tables / Telemetry / Out of scope
| Old | New home |
|---|---|
| Domain facts | facts (verbatim) |
| Seed data | facts (verbatim) |
| Tables list | deleted: in db/migrations, and stale (audit #6) |
| Telemetry: one events row per action, allowlist in events.py, seeded-PII test | core |
| Event name list | deleted: the allowlist in app/core/events.py is the list (it was missing row 10's events) |
| Event console polls /events/recent every 2 s, redacted | web |
| Out of scope on main / on full-app per ADR-2026-002 | G ("build only the active roadmap's rows" + main frozen); the row-by-row scope is the ADR's |
| Row 15 model-call rules (OpenRouter flag, $10 cap…) | G, one line (your answer): flag, DB spend cap, masked text, stand-in in tests, see ADR-2026-002; details stay in the ADR |

## Commands
| Old | New home |
|---|---|
| fullapp_up, seed --reset, seed (init), --reset-hires, pytest | G (trimmed; --reset-hires history "decided Dec 4, C-03-002" dropped, the rule kept) |
| (new) one test file; run_proofs.sh | G |

## Rules (one row each)
| Old rule | New home |
|---|---|
| Dedupe | core (verbatim content, history dropped) + db (contact columns) |
| PII never leaves the DB | G |
| PeopleCore hand-off: outbox stores hire_id, read fresh, no DB conn in outbound adapters, PII-scan exception | G (no DB conn) + core |
| Worker role system | db + core (restricted_match) |
| Consent never invented | core |
| import_rows keeps raw | core |
| Import 202, worker parses, needs_review, 60 rows | core + web (API) |
| National ID CB-F9 | core |
| Payroll lock window | core |
| Outbound webhook headers + retries | core (**fixed**: the old "1 s, 2 s, 4 s" line contradicted the 3-attempt rule; audit #7) |
| Inbound roll-off | core |
| Multi-pod lock | core |
| Idempotency everywhere | core |
| Fail closed | G + db + web |
| NEVER work on main | G + **hook** (blocks git commit on main) |
| UI never shows another pod's name + console redaction | G (one isolation line: pod names, pod-private hires and notes, isolation in the DB) + web |
| Empty tenant = no tenant; tenant/pod FKs | db |
| Outbox retries, attempt counts only when handler runs | core |
| Human checks | skill |
| No checkout/reset/stash/restore/clean over uncommitted work | G + **perm ask** (your change 1: ask, not block) |
| Logs record route templates | G (principle) + web (access_log) + tests (scan_logs) |
| National ID in forms | web |
| hire_handoff meaning | core |
| HCM keys nullable | db |
| Secrets in .env.example | G + **perm deny** Read(./.env) |
| Held hand-offs (423) | core |
| One in-progress hire per candidate, Retry/Cancel | db (index) + core (behaviour) |
| Never edit an applied migration (checksums) | G + db + **hook** (blocks Edit/Write on a migration on local or origin full-app). Known limit in db: a shell edit (sed -i) isn't blocked; the startup checksum check catches it |
| Retryable vs permanent failures | core |
| Core never names a client's system | G + core |
| Placement lock follows availability | core + web (labels) |
| Hires pod-private | G + core |
| Backfill lifts FORCE RLS + raising check | db ("008 predates this" dropped) |
| Handlers may ask for outbox_id | core |
| Resend recovers a dead roll-off | core |
| pragmati_integration grants | db |
| One lock order (≈430 words) | G (the order) + core (rules and tests); mechanics left to the locks.py docstring. **Updated**: requisition row first (row 10's undone SPEC-10 edit) |
| KL-03-01, KL-03-02 | core |
| Fixing a needs-review row runs in the worker | core |
| Full-suite totals | G + tests (rerun flags) |
| Migration ceiling MIGRATIONS_MAX | db (mechanics) + skill (PROOF deletes the line) |
| Triage until submission | G, your line: "a leak or an isolation failure gets fixed now; over-masking or a fail-safe hold-back becomes a known limit" + skill (backlog-stub mechanics) |
| Template/CSS change reruns every proof | G + web + tests (**updated**: run_proofs.sh, not the old four-script list; audit #5) |
| full-app own Compose project | G (-p ats-fullapp, down before switching) ; the Dec 17 recording note dropped |
| Never commit to main; branches off full-app, --no-ff | G + hook |
| Guest routes: own cookie, cv_text only via mask() | G + web |
| Guest pages show no internal id | web |
| async def routes; clock_timestamp() under a lock | web (routes) + core (timestamps) |
| Held for HR review markup | web + core (sees_restricted, B-35) |
| Requisition decisions append-only | db |

## Added (were not in CLAUDE.md before)
| Rule | Was only in | New home |
|---|---|---|
| Seed counts proofs 01–07 rely on (42/21/2; recruiter 57, HR exec 58) don't change | SPEC-01 AC-01-03, PLAN-01, README | tests (paths now include fixtures/** and app/seed.py) |
| demo_activity.sh never touches the reserved showcase cases | the script's header comment, README | tests |
| Read the area rules + case-facts before writing INTENT, SPEC or PLAN | (new) | skill, in each of the three steps |
| PROOF ends by updating `docs/guide/HOW-TO.md` for the row (walked over HTTP, unwalked steps marked UNVERIFIED, on-camera known issues into the recording box); a row is not Done until then | (new, Dec 9) | skill (PROOF last step; roadmap "done" line) + `docs/templates/PLAN.md` (Done check) + `docs/templates/ROADMAP.md` and ROADMAP-03 (row status comment) |
| Any change that alters a step, label, persona or known issue in `docs/guide/HOW-TO.md` updates the guide in the same commit (small changes and bugs too) | (new, Dec 9) | G (Hard rules: "Keep the guide true") |

## Also changed
- `docs/WORKFLOW.md` → `.claude/skills/workflow/SKILL.md`. Fixed in it: "merge into main" → full-app --no-ff; a STOP after every card before the commit (your change 2); "Checks" = the suite + run_proofs, never the seed resets; the "Nothing pulled after Dec 6 18:00" line deleted (stale).
- `.claude/hooks/where-we-are.sh`: the first line now says to load the workflow skill.
