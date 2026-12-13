# PLAN-NN: <title>

**Status:** Draft  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** SPEC-NN · **Branch:** feat/NN-short-name

## Files that change
- `path`: <why>

## Order and risks
1. <step> — risk: <what could go wrong>

## Cards
<!-- Model: opus for a card touching signatures, concurrency, RLS, migrations, the outbox or a 500 ms path; sonnet for
     pages, templates, fixtures, README, and cards whose tests are already written. Opus wins when both apply. -->
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-NN-001 | Acceptance tests from the SPEC (fail first) | all | tests run and fail for the right reason | todo | |
| C-NN-002 | | | | todo | |

## Trace check
- [ ] Every AC has at least one card.
- [ ] Every card names its ACs.
- [ ] C-NN-001 is the acceptance tests.
- [ ] The plan follows the Stack, Architecture and Rules in CLAUDE.md (or says where it can't).
- [ ] No tenant names in `app/core/` (`tests/test_no_core_branching.py` passes).

## Human checks
<!-- Checks only a person in a real browser can do. A card with a browser step adds its checklist here, with a blank
     `Result:` line per check (the steps can live in the card). Hoang runs a check and reports it; record it on that line
     with the date: `Result: pass / fail: what was seen (YYYY-MM-DD)`. A fail opens a FIX or reopens the card.
     At PROOF every result is copied into the PROOF log against its AC ids. -->
### C-NN-00X <card title> (steps: `docs/plan/cards/C-NN-00X.md`, "Human checks")
- **H-NN-00X-1** <what to do, what must be seen>. ACs: AC-NN-0X.
  Result:

## PROOF log
(Results of the Human checks are copied in here with their dates: evidence "human checked: H-NN-00X-1, <date>: <what was seen>".)

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-NN-01 | | |

## Done check
<!-- Status can move to Done only when every box is ticked. -->
- [ ] PROOF approved by the human.
- [ ] `docs/guide/HOW-TO.md` updated for this row: section added or edited, new steps walked over HTTP, steps not walked marked UNVERIFIED, known issue added to the recording runbook box if the row adds one.
