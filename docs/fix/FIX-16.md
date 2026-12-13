# FIX-16: the whole national ID in the Confirm form, and interview and slot ids on the guest page

**Status:** done (Dec 14; Hoang asked for all remaining fixes in one run, records checked on his return)
**Found:** Dec 13, 2026, by the Gemini codebase review (H-6), reproduced here with 5 tests. **Breaks:** CLAUDE.md "no personal data … in URLs" and `hires.py`'s own "the list never shows a whole national ID" (the input's value did, in the page source, cache and history); `guest_auth.ref`: "two links to the same candidate share no identifier and no internal id is shown".
**Branch:** `fix/16-ids-in-pages` from `full-app`. **Model:** opus (personal data, guest pages). No migration.

## Steps to reproduce
1. Carbon Bank recruiter → **Hires** (fresh seed): the page source holds `value="999292724925"` in Trang's Confirm form.
2. Silico guest link with an interview slot → the item page holds `data-guest-interview-id="<uuid>"`, `data-slot-id="<uuid>"` and the uuid in the pick form's action.

## Cause
`row_of` and `offer_context` put the stored ID into the form's `typed` values; `guest_item` passed interview and slot rows through as read.

## Fix
- `app/web/hires.py`: the Confirm form and the Record accepted offer form start with an empty ID; the masked ID on file is the input's placeholder (`_hire_row.html`, `_offer_form.html`). An empty ID on POST means the one on file (the hire's, or the candidate's confirmable hire's), read inside the transaction; none on file → `national_id_missing` as before. A rejected POST is still re-shown with what was typed (web rules).
- `app/web/guest.py`: interview and slot ids become `guest_auth.ref(link_id, id)` before the template; the pick route finds the slot whose ref matches, else 404 (a raw id matches nothing).
- `tests/test_interviews_web.py` and `scripts/proof_11.sh`: pick by the ref (the proof reads it from the page and checks the id is absent). HOW-TO 3.5: the empty field and the placeholder.

## Tests (`tests/test_fix16_ids_in_pages.py`), failing before the fix
- `hires_page_has_no_whole_national_id`, `an_empty_id_on_confirm_keeps_the_one_on_file`, `offer_form_after_a_rejection_has_no_whole_id_and_keeps_it`, `guest_item_page_shows_no_interview_or_slot_id`, `guest_picks_a_slot_by_its_ref_and_not_by_its_id`; `an_empty_id_with_none_on_file_is_still_required` (passes before and after).

## Result
- Before the fix: 5 failed (the ID in `value=`, `rejected` on an empty ID, the uuids on the guest page, a raw slot id accepted), 1 passed.
- After: 6 passed; hires, offers, interviews, guest role, CV paths, delivery lead, placement lock, first look, Carbon Bank unchanged: 191 passed + the updated interviews test. Full suite: `2291 passed, 12 skipped` (0 failed).
- Not changed: `Cache-Control: no-store` on /hires (no whole ID left to cache); feedback ids are read but not shown on the guest page.
