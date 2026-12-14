# FIX-18: masking gaps that passed both the masker and the leftover check

**Status:** done (Dec 14; Hoang asked for all remaining fixes in one run, records checked on his return)
**Found:** Dec 13, 2026, by the Gemini codebase review (C-2, H-12.1 and H-12.2); each case below reproduced on Dec 14 by running `_mask_text` and `find_leftovers` on it (the value stayed, no leftover found). **Breaks:** SPEC-08 FR-08-04/05/06 (contacts, ids and labelled personal values are masked; the check holds back what is left) for guests and the model.
**Branch:** `fix/18-masking-gaps` (commit on top of FIX-17, see the run notes). **Model:** opus (personal data, masking). No migration.

## Steps to reproduce (each one line of a CV, any tenant profile)
1. `Skills: Python | Địa chỉ: 123 Lê Lợi, Q1 | Giới tính: Nam | Ngày sinh: 01/02/1995`: nothing masked, nothing found.
2. `dev.ops @ acme . vn`, `dev.ops @ acme.vn`, `dev.ops@acme . vn`, `bob [at] acme [dot] digital`: left as written.
3. `0912_345_678`, `0912,345,678`, `001_299_012_001`: left as written.
4. `Địa chỉ: 12 Lê Lợi` then `Phường Bến Nghé, Quận 1, TP HCM`: the second line left. `Sinh năm 1995`: left. `born 1995-05-15`: `-05-15` left.
5. `t.me/devops_vn`, `x.com/devopsvn`: left. Criteria `Call 0912-345-678 first` or with `t.me/…`: accepted and sent to the model.

## Cause
Labels were read only at the start of a line; the spaced and long-ending email forms, `_` and `,` between digits, an address's next line, `sinh năm`, ISO dates and these hosts were in no rule of the masker or the check; criteria were checked for 9 digits in a row only.

## Fix
- `app/core/masking.py` (rules version `m4`, allowed in `events.MASK_RULES_VERSIONS`): a label opens any `|` column; spaced `@` and spaced last dot; endings up to 24 letters; `_` and `,` between phone digits; `ddd_ddd_ddd(_ddd)` ids; a ward/district/city line right after an address value; `sinh năm`; ISO dates; `x.com`, `twitter`, `instagram`, `tiktok`, `t.me`, `zalo.me` handles.
- `app/core/leftover_check.py` (its own rules, not imported): the same email, digit, URL, `sinh năm` and ISO-date forms, and labels in any column.
- `app/core/screening.py` `criteria_refusal`: NFKC, then also the check's `DIGITS` and `URL`.
- `tests/test_fix06_privacy.py`, `tests/test_blind_cv_route.py`, `scripts/proof_08.sh`: the rules version is `m4`.

## Tests (`tests/test_fix18_masking_gaps.py`), failing before the fix
- `the_masker_masks_it` (15 cases × 2 tenants), `the_check_holds_it_back_on_its_own` (12), `criteria_with_a_contact_are_refused` (4); `ordinary_lines_are_left_alone` (6, pass before and after).

## Result
- Before the fix: every masker case failed with the value in the output (`'123 Lê Lợi' not in …`, `'acme' not in …`, `'345' not in …`, `'05-15' not in …`).
- After: 52 passed. Full suite: `2356 passed, 12 skipped` (0 failed). A first full run had 5 failures: `m3` pinned in `test_blind_cv_route.py` (updated), and 4 over-holds from my first rules (`92/100, 2024` read as nine digits, `Tagged @devops.team` read as an email); a comma or underscore now joins digits only with no space around it, and a spaced `@` needs spaces on both sides or a spaced dot. Both cases are in `ordinary_lines_are_left_alone`.
- Not changed (backlog B-82): `Nơi sinh`, `Quốc tịch` (new kinds: a SPEC-08 change), salary shorthand (`35tr`, `35M`), 2-letter given names, a merged candidate's earlier names, and multi-chunk spend accounting (H-12.3). The check does not follow an address onto its next line or read an ISO date after `born` (the masker does).
