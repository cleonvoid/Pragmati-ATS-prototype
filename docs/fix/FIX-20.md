# FIX-20: offer state gaps (revising a rejected offer, a 51st version, a rejected hire left by a closed offer)

**Status:** done (Dec 14; Hoang asked for all remaining fixes in one run, records checked on his return)
**Found:** Dec 13, 2026, by the Gemini codebase review (C-6), reproduced here with 4 tests. **Breaks:** SPEC-12 (one active offer per candidate and pod, answered as `active_offer_exists`, not a 500; the event ranges); CLAUDE.md hires: one in-progress hire per candidate, so a dead `rejected` hire blocks the next one and the erasure (`hire_exists`).
**Branch:** `fix/20-offer-states` (commit on top of FIX-19, see the run notes). **Model:** opus (state, locks). No migration.

## Steps to reproduce
1. Offer A rejected by Risk; offer B drafted for the same candidate; revise A → `UniqueViolation offers_one_active_per_candidate` (500).
2. An offer at version 50; revise → `ValueError` in `emit` (`version_no` is 1-50).
3. Accept a sent offer with an ID PeopleCore refuses (`12345`): a `rejected` hire is kept so the next accept fixes it in place. Decline or withdraw the offer: the hire stays `rejected` for good.

## Cause
1. `revise` moved a closed-by-rejection offer back to active without the guard `create` has. 2. No limit on versions. 3. `close` never looked at the hire an accept left.

## Fix
- `app/core/offers.py`: `revise` inserts the version and updates the offer in a savepoint and answers `active_offer_exists` on that index (as `create`); refuses `too_many_versions` past `MAX_VERSIONS = 50`; `close` (declined or withdrawn) cancels the candidate's `rejected` hire through `hires.cancel` (candidate, then hire, after the offer: the lock order).
- `app/web/offers.py`: the message for `too_many_versions` (409).

## Tests (`tests/test_fix20_offer_states.py`), failing before the fix
- `revising_a_rejected_offer_while_another_is_active_is_refused`, `a_51st_version_is_refused`, `closing_an_offer_cancels_the_rejected_hire_it_left` (declined, withdrawn).

## Result
- Before the fix: `UniqueViolation`; the two close cases `['rejected'] == ['cancelled']`. The 51st-version test first failed on its own set-up (versions are immutable; it now plants them with triggers off), so it was shown failing by a mutation check instead: with the guard disabled (file saved and restored), `ValueError: offer_version_created: property 'version_no' …`.
- After: 4 passed; with offers core and web, FIX-13 gates, hires retry/cancel: 39 passed. Full suite: `2362 passed, 12 skipped` (0 failed).
- Not changed: review C-6's `hires.run_handoff` rejecting a queued hire without releasing the placement: only Silico places candidates, and its directory never rejects (`NoHcmDirectory.check_hire` is always ok), so it can't happen today. Cancelling a hire does not reopen an `accepted` offer (the offer stays a record of what was accepted). A rejected hire made by the direct form (KL-F10-01) is cancelled too when the candidate's offer closes.
