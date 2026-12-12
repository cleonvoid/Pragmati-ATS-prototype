# FIX-10: the direct "Record accepted offer" form bypasses offer approval

**Status:** done (Hoang OK, Dec 12)
**Found:** Dec 12, 2026, by `/code-review high` on `full-app` (finding 4, pre-existing). **Breaks:** SPEC-12 (an offer needs its approvals before it is sent and accepted) and CLAUDE.md "the hire comes from an accepted offer" (row 12).
**Branch:** `fix/10-direct-hire-form` from `full-app`. **Model:** opus (access to the hand-off).
**Scope (Hoang, Dec 12):** closing the route was estimated at about 3 to 4 hours (over the 2 h budget): hide the form, add a known limit and a backlog item; rework HOW-TO 3.5 to start from an approved offer. Plus a small chore: PROOF-11's test candidate.

## Steps to reproduce
1. Carbon Bank · Recruiter opens any candidate → tab **Hire** → "Record accepted offer" with a national ID, branch and start date.
2. A hire is created and queued for PeopleCore. No offer exists, no Branch manager or HQ/Risk approval was given.
3. Expected: a tenant whose offers need approval starts a hire only from an approved, sent offer.

## Cause
Row 12 added offers and their approvals beside the row-02 form; the form was never retired for Carbon Bank.

## Fix
- `app/web/hires.py` `offer_context`: `via_offer` is true when the tenant's ApprovalPort has offer steps (`offer_steps(True)`): config-driven through the adapter `tenants.py` chooses, never a tenant name.
- `app/web/templates/candidate.html`: with `via_offer`, the Hire tab shows "A hire here starts from an approved offer" (`data-hire-via-offer`) and a **Draft offer** link instead of the form. Silico (no offer steps) keeps "Record placement".
- Tests that pinned the old form updated: `test_carbon_bank_unchanged.py::test_cb_unchanged_offer_form_and_nav_are_as_before`, `test_handoff_web.py::test_offer_form_is_on_the_profile_for_carbon_bank`. SPEC-02 change note (FR-02-07 amended, full-app only).
- HOW-TO 3.5 starts from an approved, sent offer (typo ID → 422 on the offer, lock on → held, off → sent); walked over HTTP on the stack (below).
- Chore: `scripts/proof_11.sh` picks a C1 with no hire (ids are random per reset; a hired C1 made erasure answer `409 hire_exists`, FIX-09 result).

## Known limit
- **KL-F10-01:** a direct `POST /candidates/{id}/hires` is still accepted for a tenant whose offers need approval; the UI path goes through offer approval. Planned fix: a server-side refusal, B-61. Pinned by `test_fix10_known_limit_a_direct_post_is_still_accepted`. `scripts/demo_activity.sh` still uses that POST.

## Tests (`tests/test_fix10_direct_hire_form.py`), failing before the fix
- `carbon_bank_candidate_page_has_no_direct_hire_form` (failed before: the form was on the page).
- Guards (pass before and after): `silico_keeps_record_placement`, `known_limit_a_direct_post_is_still_accepted`.

## Result
- Before the fix: 1 failed ("the direct form is shown to a tenant whose offers need approval").
- After: the FIX-10 file and the hand-off, Carbon Bank, placement and offers files pass (45 passed); full suite `2127 passed, 12 skipped` (0 failed); every proof 0 FAIL (PROOF-11 47 PASS with the new C1), proof_deploy 41.
- HOW-TO 3.5 walked over HTTP (Dec 12): Hire tab note yes, form no; offer pending_approval → approved → sent; typo accept 422 with "National ID must be 12 digits", ID not echoed, offer still sent, hire rejected; lock on, valid accept 303 → offer accepted, one hire, held; lock off → sent in 2 s, masked `•••••••••188` on Hires; lock auto; `seed --reset` after.
