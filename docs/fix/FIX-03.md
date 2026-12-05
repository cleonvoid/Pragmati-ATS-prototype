# FIX-03: The fix form accepts a phone the app can't read, and stores it unread

**Status:** done  <!-- todo → doing → done -->
**Found:** Sat Dec 5, 2026, by Hoang during Human check H-05-006-1 (typed `09012333210`, 11 digits). **Breaks:** SPEC-05
FR-05-11 ("Email and phone are normalized … The form checks only length") left an unreadable phone to become "no phone"
silently; Hoang: "I can't allow this."

## Steps to reproduce
1. As the CB recruiter, open a TopDev job's `missing_name_and_contact` row and Edit and import it with a name and phone
   `09012333210`.
2. The fix is accepted (`200`), the worker creates the candidate, and the phone is stored as typed with `phone_norm` NULL:
   it never takes part in dedupe, and nobody is told.
3. Should have: `422`, the form re-shown with the value in the field and "Phone not recognised: check the number".

## Cause
`identity.normalize_phone_vn` reads only 10-digit `0…` numbers and `84…`/`+84…` mobiles and returns None for anything else,
and the fix POST checked only field lengths, so None meant "no phone" without a word.

## Fix (decided by Hoang, Dec 5)
- Form only: the fix POST answers `422` "Phone not recognised: check the number" for a phone it can't read. The value stays
  in the field, never in the message, a URL, a log or an event. An empty phone is still allowed.
- `normalize_phone` (renamed from `normalize_phone_vn`) also reads:
  - valid numbers written with `+` and a country code (8–15 digits, not starting with 0): `+1 415 555 0100` → `+14155550100`;
  - Vietnamese landlines: 11 digits starting `02` (or `+84 2…`): `024 3826 1234` → `+842438261234`.
  An 11-digit `09…` number is still not read. CLAUDE.md's Dedupe rule is updated.
- Not in this fix: imports keep an unreadable phone as given without a flag, and the core doesn't validate (backlog B-07,
  including Hoang's "the backend must validate this too in the future").

## Tests, failing before the fix
- `tests/test_foundation_core.py::test_identity_phone_numbers_other_countries_and_landlines`: the new formats are read; an
  11-digit `09…`, `12345`, `+84 12345`, digits with no `+` are not.
- `tests/test_review_row_fix.py::test_fix_phone_the_app_cannot_read_is_422_and_nothing_is_written`: `09012333210` → `422`,
  message, value once (in the field), nothing written, not in the access log; clearing the phone is then accepted.
- `tests/test_review_row_fix.py::test_fix_with_an_international_or_landline_phone_is_accepted_and_imported`: `+1 …` and
  `024 …` are accepted and imported with their E.164 `phone_norm`.

## Result
- Before the fix: the 4 new tests failed for the right reason: `ImportError: cannot import name 'normalize_phone'`;
  `assert 200 == 422` (the fix POST accepted `09012333210`); `assert None == '+14155550002'` and
  `assert None == '+842438041204'` (a `+1` number and a Hanoi landline were stored unread).
- After: the 4 pass. **Mutation check:** with the form's phone check removed, the 422 test fails (`assert 200 == 422`);
  restored from a saved copy, it passes. Full suite **726 passed, 0 failed**. Proof scripts (PASS / FAIL): `proof_01.sh`
  61 / 0, `proof_02.sh` 63 / 0, `proof_03.sh` 129 / 0, `proof_05.sh` 27 / 0. The seeded import stays 42 / 21 / 2.
- Then (Hoang, Dec 5): SPEC-05 AC-05-18 added; the 422 test also covers a pre-2018 `01x` mobile (`0162 345 6789`) and checks
  that no event carries the value; the accept test covers `+1`, `+49`, a 10-digit VN mobile and a VN landline. Mutation:
  the form check removed → both `422` cases fail; restored → green. Full suite **729 passed, 0 failed**; proof scripts
  61 / 0, 63 / 0, 129 / 0, 27 / 0.
- Not changed: import flagging, the profile, migrations, and core-level validation (backlog B-07).
