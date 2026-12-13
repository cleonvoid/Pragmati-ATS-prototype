# FIX-04: Disguised emails pass the blind-CV masker and the leftover check

**Status:** done  <!-- todo → doing → done -->
**Found:** Dec 9, 2026, by Hoang (hardening request). **Breaks:** CLAUDE.md "Guests and every masked view read CV text and
contacts only through `mask()`" and SPEC-08 FR-08-04 / FR-08-08: an email in a CV must be masked, or the CV withheld.

## Steps to reproduce
1. A CV line `Email: test.cvpii.a[at]example.vn` (or `(at)`, ` at `, `dot com`, `a còng`, `chấm com`, `chấm vn`).
2. `_mask_text` leaves it as is, and `find_leftovers` returns `[]`, so the blind CV shows the address.
3. Should have: `[EMAIL]` in its place; and the check, on its own, reports `leftover_email` on the unmasked line.

## Cause
Both email rules need a literal `@` and a literal `.` (`masking._CONTACTS` EMAIL, `leftover_check.EMAIL`).

## Fix (decided by Hoang, Dec 9)
- `app/core/masking.py`: `_DISGUISED_EMAIL`, tried before the plain EMAIL rule, kind `EMAIL`. An explicit at sign
  (`[at]`, `(at)`, `a còng`, or `@` with a said dot) takes any 2-6 letter ending; a plain " at " a known ending
  (com, vn, net, org, edu, io) with a said dot, or a written dot when the left part has `._+` or a digit, or a webmail host.
- `app/core/leftover_check.py`, its own wording: `SPOKEN_EMAIL` (the explicit forms, any ending) and, broader on purpose,
  `LOWERCASE_AT_HOST` (a lowercase word, " at ", a dotted host): an unclear case is held back. Both count as `leftover_email`.
- `app/core/screening.py`: `criteria_refusal` also refuses `SPOKEN_EMAIL` (`looks_personal`).
- Both regexes start only at a word start and read the left part once: the first version added ~10 ms on the 28k CV and
  failed PROOF-08's 50 ms p95 (52+); this one adds ~4 ms.
- Speed and line breaks (Hoang, Dec 9): the patterns run only on two-line windows: a line with a trigger and the next
  line, and a line that starts with a trigger and the line before. Triggers: "@", "[", "(", the whole words "at", "dot",
  "còng", and "chấm" before a 2-6 letter ending (so "chấm công", "data", "that" don't trigger). A match holds at most one
  line break; a line break next to "@" counts as a split address. On the 28k CV, 37 of 692 lines trigger (94 with substrings).
- `MASK_RULES_VERSION` m1 → m2 (`events.MASK_RULES_VERSIONS` keeps m1 for old events; SPEC-08 FR-08-07/11, `proof_08.sh`,
  `test_blind_cv_route.py` updated). Masked text is never stored: every blind-CV and guest view calls `mask()` fresh, so
  every view is m2 at once. Row 15's cache key holds the masked text's SHA-256, so a CV whose masked text changed is
  re-scored; one whose text didn't change keeps its cached result (the same bytes were sent). Past runs keep their quotes.
- Known limit: backlog B-40 ("engineer at Tiki.vn" holds the CV back; "Node.js at tiki.vn" is over-masked).

## Tests (`tests/test_disguised_emails.py`), failing before the fix
- `test_masker_replaces_a_disguised_email`: 12 planted CV lines (EN and VN, one or more per pattern) become `[EMAIL]`.
- `test_check_finds_a_disguised_email`: the same 12 lines, unmasked, give `leftover_email`.
- 14 planted lines (adds "huy [at] startup chấm ai", "lan (at) studio dot dev").
- `test_prose_fires_neither`: 9 prose lines ("chấm công", "dot-com era", "meet at the office", "a còng" about the
  symbol, "[at] risk", "chấm điểm", "@Transactional") are left unchanged and give no `leftover_email`.
- `test_check_holds_back_a_plain_at_with_a_host`: "nguyenvana at company.vn", "engineer at Tiki.vn": masker leaves, check flags.
- `test_masker_replaces_an_email_split_over_two_lines` / `test_check_finds_an_email_split_over_two_lines`:
  "huy [at]\ngmail chấm com", "nguyen.van.a\n@gmail.com" (4 failed before the line-join change).
- `test_prose_paragraph_triggers_nothing` (spies on the patterns: never run on "data/that/management/chấm công" prose) and
  `test_lines_three_apart_are_not_joined` ("lan" three lines above "[at] team chấm vn"): 2 failed before the pairs change.
- `test_criteria_refuse_a_disguised_email` / `test_criteria_with_the_same_words_are_kept`.

Assumptions the tests add: see the test module's docstring.

## Result
- Before the fix: `24 failed, 10 passed`; with Hoang's Dec 9 additions `30 failed, 11 passed` (every planted case, both
  check-only lines and the planted criterion fail; the prose lines and the clean criterion pass).
- After: the new file 43 passed; full suite `1564 passed, 1 warning`; PROOF-15 90 PASS / 0 FAIL.
- PROOF-08 long-CV p95, 10 runs each (Dec 9, same machine): pre-fix code median 43.6 / max 59.65 ms (1 fail); FIX-04 final
  median 45.4 / max 49.9 ms (0 fails). The rest of the time is name matching (backlog B-41).
- Fixture counts, before = after: 121 fixture CVs withheld 0 (plain names 0), over-masked carbon_bank NAME 16; 33 CV-PII
  cases held 3 (CV-PII-16 digits, 18 money, 30 name part); lines matching the broad check in the fixtures: 0.
- Not changed: the screening worker already sends only
  `mask(purpose="model")` text.
