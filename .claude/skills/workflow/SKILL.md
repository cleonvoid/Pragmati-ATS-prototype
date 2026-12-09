---
name: workflow
description: How every change in this repo is made - sizing a request, the INTENT → SPEC → PLAN → BUILD → PROOF records, STOPs, cards, commits, human checks, the roadmap, backlog and triage. Load it before starting, resuming or finishing any step, card, bug fix or backlog item.
---

# How we work — one feature at a time

Anthropic's loop (explore → plan → implement → verify → commit) with a written record at each step.
Same number = one feature: `INTENT-01` → `SPEC-01` → `PLAN-01` → cards `C-01-001…`. Each record starts from its template in `docs/templates/` (copy it, fill it, drop what doesn't apply and say why);
the ids chain from one to the next — PRB → OUT → FR → AC → card. Every step ends with a STOP:
show a short summary (≤12 lines, the file holds the detail), wait for the human's OK, then commit.

**Two words used everywhere:**
- **Checks** = the full suite (`docker compose -p ats-fullapp exec app pytest`, quoting its `N failed, M passed` line) and `scripts/run_proofs.sh`, at a row's PROOF (before a merge: as CLAUDE.md says). Never the seed resets. "Run the checks" means run them and show the real output. While building a card, run only what the test-run rule below asks.
- **Test-run rule (a card):**
  - While building: the card's tests and the test files of modules you touched; `--lf` while fixing.
  - Full suite once, just before the card's commit, only if the card touches migrations, grants/RLS/roles,
    `tests/conftest.py`, `scripts/fullapp_env.sh` or another shared script, masking, erasure or locks. Otherwise skip it.
    Not again after small fixes: rerun only the affected files.
  - Proofs: only those for flows whose code changed. The full `scripts/run_proofs.sh` only at the row's PROOF.
  - Every STOP says which tests ran and which were skipped by this rule.
- **Status** (top of every INTENT / SPEC / PLAN): `Draft` → `Approved` → `Building (C-NN-00X)` → `Proof` → `Done`. Only these values.

## Start of a session

A SessionStart hook (`.claude/hooks/where-we-are.sh`) puts the latest INTENT / SPEC / PLAN and their Status in your
context. Tell the human in one line where we are before anything else.

## End of a session (or when stopping mid-feature)

Before stopping, update the PLAN's Status line with the current card and one line on the next action
(e.g. `Building (C-02-003) — next: worker retries on 423`). Commit it. The next session starts from that line.

## Branches and commits

- Check the branch before any change. `feat/NN-name` for features, `fix/NN-name` for bugs, `chore/name` for small
  changes. Merge into `full-app` (`--no-ff`) only after the human's OK; `main` is frozen.
- Commit each record (INTENT, SPEC, PLAN) on the human's OK.
- Commit **each card** once its done-check passes and the human has OK'd it at the card's STOP, as `C-NN-00X: <what it does>`. Never leave an approved card uncommitted.
- Merge the feature branch after PROOF is approved.

## CLAUDE.md and the rules grow with the project

- A rule the human states twice, or a mistake that happens twice → one line. A mistake that touches security, access or
  personal data counts the first time. It goes in CLAUDE.md only if it applies to every task; otherwise in the
  `.claude/rules/*.md` file whose `paths:` cover where it applies. No history in the line ("decided Dec 4, C-03-…"):
  the SPEC, ADR and git hold that.
- Show the CLAUDE.md or rules change in the same STOP as the step that caused it.

## The roadmap — what gets built next (and nothing else)

- A new roadmap (`docs/roadmap/ROADMAP-NN.md`) is drafted from
  `docs/templates/ROADMAP.md`. Order the rows by what must exist first (say which row needs which), and ask the human
  to reorder by what the business needs first. **STOP.** On OK it becomes `Status: Active`.
- Every feature and small feature names its roadmap row (in the INTENT or the card). A request with no row: say so,
  and offer two options — add it to the active roadmap (the human places it) or park it in *Parked*. Never build off-roadmap.
- New work found while building a card is not built inside that card: add a card to the PLAN if it serves the same ACs,
  otherwise park it. Say which at the next STOP.
- A row is `done` when its feature's PROOF is approved **and `docs/guide/HOW-TO.md` is updated for it** (PROOF's last step). When every row is done: set the roadmap `Status: Done`, draft the
  next `ROADMAP-NN` from the ADRs' open items, the *Parked* list, and what the users asked for. **STOP** for approval.
- Small changes and bugs don't need a row.

## The backlog — small, evidenced work waiting its turn

`docs/backlog/BACKLOG.md` is an ordered queue, highest value first; each item is a stub `docs/backlog/B-NN.md` (Why with
linked evidence, What, Done-check, Size S or M, Model, Path). Items get there by the Triage rule at the end of this skill.
- **Pull rule:** a backlog item is started only after the current roadmap rows are done, only with the human's OK, and
  only through its WORKFLOW path (small change, small feature, or the full feature loop). Pulling it sets its Status to
  `pulled` and names the card or roadmap row it became.
- An item that turns out larger than M is not built from the backlog: move it to the roadmap's *Parked* list.

## Size the request first

Say which path and why, in one line:
- **Small change** (copy, styling, docs, a config value that doesn't touch access, money or personal data): make it,
  show before/after, commit on OK. No test.
- **Small feature** (one clear outcome on one screen, reads data that already exists, stores nothing new): one card
  `docs/plan/cards/C-NN-001.md` from `docs/templates/CARD.md` with its why and done-check → STOP → build it → show it
  working. Commit on OK.
- **Bug** (the app does something other than what was agreed): `docs/fix/FIX-NN.md` from `docs/templates/FIX.md` — the steps to reproduce, add a test that fails
  on the current code, fix the cause, show the test passing. Commit on OK.
- **Feature** (anything else — always when it touches money, access, personal data, the data model, or deleting):
  the full loop below.

## Fast lane (only when the human says "fast lane")

For deadlines. Same records, same trace, fewer stops:
- INTENT and SPEC are drafted together and approved in **one** STOP.
- Up to three related questions may go in one AskUserQuestion.
- PLAN and PROOF keep their own STOPs. Access and personal-data checks in PROOF are never skipped.
The fast lane ends when the human says so, or when the feature's PROOF is approved.

## 1. INTENT — why · `docs/intent/INTENT-NN.md` from `docs/templates/INTENT.md`   (explore)
- **Before writing it:** read the `.claude/rules/` file for every area the row touches (database, core, web, tests) and `docs/case-facts.md`.
- Read the roadmap row and its ADR; then interview the human only on what they don't answer —
  AskUserQuestion, one question per message.
- Capture: who it's for, the one main outcome, what "better" looks like, what's out. Keep the solution out of it —
  if they name a fix ("add a button"), ask what's wrong today.
- Name the roadmap row it serves. **STOP.**

## 2. SPEC — what exactly · `docs/spec/SPEC-NN.md` from `docs/templates/SPEC.md`   (explore)
- **Before writing it:** read the `.claude/rules/` file for every area the row touches (database, core, web, tests) and `docs/case-facts.md`.
- Research current official docs for anything the feature uses — especially libraries newer than your training data.
- Requirements traced to the intent · the data · the flows · edge cases (input, duplicates, two people at once,
  failure and retry, permissions, money, time) — the human marks each *now*, *later*, or *n/a* · security ·
  acceptance checks someone can verify from outside, each with an id (`AC-NN-01…`). **STOP.**

## 3. PLAN — how, in small steps · `docs/plan/PLAN-NN.md` + `docs/plan/cards/C-NN-NNN.md` from `docs/templates/PLAN.md` + `CARD.md`   (plan mode)
- **Before writing it:** read the `.claude/rules/` file for every area the row touches (database, core, web, tests) and `docs/case-facts.md`.
- Plan in plan mode (it is read-only: no files are written here). Plan: the files that change, the order, the risks,
  and cards — one small job each, with its own done-check and the AC ids it serves.
- **Card C-NN-001 is always the acceptance tests**, written from the SPEC — when there is an API they call it exactly as
  the SPEC's API contract says. The app's OpenAPI is updated by the next card, before any handler.
- The plan follows CLAUDE.md, `.claude/rules/` and the ADRs; if it can't, say so instead of breaking a rule. Tick the trace check. **STOP.**
- On OK: leave plan mode, write the PLAN and card files, commit them. No product code before this.

## 4. BUILD — one card at a time   (implement)
- C-NN-001 first: write the acceptance tests, run them, **show them failing** for the right reason. **STOP** for the human's OK, then commit.
- Then each card: build it, run the tests the test-run rule asks for, show the real output, say what's next, **STOP** for the human's OK, then commit. Only the tests the card's risk needs.
- Set the PLAN Status to `Building (C-NN-00X)` as you go.
- A card with a browser step (anything a person must click through that the tests and curl can't prove) writes its steps in
  the card ("Human checks (browser)") and adds each check to the PLAN's **Human checks** section with a blank `Result:` line.
  When the human runs a check and reports it, record the result on that line with the date. Never fill a result you didn't get.
- The plan turns out wrong → stop, explain, propose the change, wait.
- A requirement turns out wrong or missing → stop, propose the SPEC change, and after OK update the SPEC, the trace
  and the affected cards before building on.

## 5. PROOF — does it really work?   (verify → commit)
- Set the PLAN Status to `Proof`. Run all the checks and show the real output.
- Prove each new endpoint with real calls (curl or the test client) and show the responses. Don't claim a UI or
  `/docs` (Swagger UI) check you couldn't run: put those steps in the PLAN's Human checks section.
- In the PLAN's PROOF log, list **every AC id** with pass / fail and its evidence (test name, command output, or
  "human checked: …"). Copy every result from the PLAN's Human checks section into the log, with its date, against the check's
  AC ids. A Human check with a blank result is not a pass: ask the human to run it, or list it as open at the STOP.
- Give the human a short checklist of what to try in the app and what they must see, including the *now* edge cases.
- Personal data or access → try to break it: call it without logging in, change an id, look for data a stranger
  shouldn't see. Write it all in the PROOF log.
- **Last step, before the STOP: update `docs/guide/HOW-TO.md` for this row.**
  - Add or edit the feature's section: available on main / full-app only, setup, steps (each with what you should see),
    a failure path, and what shows in the event console (and `/impact`). Row and card ids go only in its "Source" line.
  - Walk the new steps over HTTP on the running stack (curl, one cookie jar per persona), the way the guide was first
    walked. A step you couldn't walk is marked **UNVERIFIED** in the guide, with why (add it to the guide's Unverified list).
  - If the row adds a known issue to avoid on camera, add it to the recording runbook's known-issues box.
  - Show the guide's diff at the STOP. A row is not Done until this is OK'd.
- **STOP.** On OK: commit, merge the branch, and set the PLAN's Status to Done.

## Already settled for this project

- IDEA.md, MAP.md and ENGINEERING.md are covered by CLAUDE.md, `.claude/rules/` and the ADRs. Don't create them.
- INTENT: the who, outcome and out-of-scope usually come from the active roadmap row and its ADR. Draft from them and ask
  Hoang only about real gaps. SPEC: edge cases already decided in CLAUDE.md or `.claude/rules/` are pre-marked *now*;
  only ask about new ones.
- If a feature runs well past its estimate, say so at the next STOP and propose a cut.
- **Model per card** (the PLAN's Model column): opus for a card touching security, personal data, RLS or DB roles,
  signatures, concurrency and locks, migrations, the outbox or a 500 ms path; sonnet for pages, templates, fixtures,
  README and cards whose tests are already written. Opus wins when both apply.
- **Human checks:** a card with a browser step adds its checklist to the PLAN's "Human checks" section with a blank
  `Result:` line; when Hoang reports a result, record it there with the date (never fill one in unreported); at PROOF copy
  the results into the PROOF log against their AC ids. Every PLAN has the section (`docs/templates/PLAN.md`).
- **Triage** (CLAUDE.md has the short form): a leak or an isolation failure gets fixed now. Anything else found (over-masking,
  a fail-safe hold-back, a Heads-up, an edge case) becomes a known limit: a backlog stub (`docs/backlog/B-NN.md`, queued in
  `docs/backlog/BACKLOG.md`), not a code change, and Hoang is told in one line: "Backlog: B-NN, <title>". An item larger
  than M (three cards) goes to the active roadmap's *Parked* list instead.
- **A feature's migrations run only on the test DB until its PROOF:** while it has unproven migrations,
  `docker-compose.yml` sets `MIGRATIONS_MAX` in the shared environment; the PROOF step deletes that line (not just raises
  it) once the migration is final and right before the browser checks. Detail: `.claude/rules/database.md`.
