# FIX-17: a placeholder email merges strangers, and erasure misses a review row's contact wrapped in tabs

**Status:** done (Dec 14; Hoang asked for all remaining fixes in one run, records checked on his return)
**Found:** Dec 13, 2026, by the Gemini codebase review (C-3), reproduced here with 8 tests. **Breaks:** `.claude/rules/core.md` Dedupe ("same person if normalized email or phone matches": a placeholder is no email) and SPEC-14 FR-14-04 (erasure clears the person's contacts in unlinked review rows).
**Branch:** `fix/17-contact-normalisation` from `full-app`. **Model:** opus (personal data, erasure). No migration.

## Steps to reproduce
1. Import a TopDev CSV with two different people, both with `N/A` in the email column and different phones: one candidate, the second merged into the first.
2. A review row (no candidate) whose email is `\tTHE.PERSON@EXAMPLE.VN\r\n`; erase the person: the row keeps the email.

## Cause
1. `identity.normalize_email` only trimmed and lower-cased, so any text was an email.
2. `erasure._UNLINKED_ROWS` compared `lower(btrim(t))`: SQL `btrim` trims spaces only, `str.strip()` every whitespace.

## Fix
- `app/core/identity.py`: `normalize_email` returns None unless the text is `x@y.z` with no spaces.
- `app/core/erasure.py`: the unlinked-row values are trimmed of every whitespace and no-break space first (as `str.strip()`), for the email and the phone checks.
- `.claude/rules/core.md` Dedupe line.

## Tests (`tests/test_fix17_contact_normalisation.py`), failing before the fix
- `a_placeholder_is_no_email` (6 cases), `two_strangers_with_a_placeholder_email_are_not_merged`, `erasure_clears_a_review_row_whose_contacts_have_tabs_and_line_breaks`; `a_real_email_is_still_read` (3 cases, pass before and after).

## Result
- Before the fix: 8 failed (the placeholders read as emails, one merged candidate, the tabbed email left), 3 passed. The tabbed phone was already cleared (digits only), only the email was left.
- After: 11 passed; with erasure, foundation core and DB, fixtures and shared-pool import: 187 passed. Full suite: `2302 passed, 12 skipped` (0 failed).
- Not changed: candidates already stored with a placeholder `email_norm` (the demo seed has none; a `--reset` rebuilds it). The import's fix form takes any email text as before (it is normalised to none).
