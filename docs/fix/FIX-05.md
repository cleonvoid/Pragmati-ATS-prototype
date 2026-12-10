# FIX-05: findings of the repo review of Dec 11

**Status:** done (Hoang OK, Dec 11)
**Found:** Dec 11, 2026, by a whole-repo review (Claude, ponytail audit; four area reviewers, each finding re-read in the code). **Breaks:** see each item.
**Branch:** `fix/review-findings` from `full-app`. **Model:** opus (erasure, locks, outbox, a migration, spend).
**Scope (Hoang, Dec 11):** fix review findings 1–8, 10 and 15 now. Finding 9 only if SPEC-15 allows it (it doesn't: see below). Findings 11–14 and the 6 smaller ones go to the backlog.

## Steps to reproduce (one per finding; each is a test in `tests/test_fix05_review_findings.py` unless noted)
1. **Erasure crash.** A screening run over exactly one candidate; erase that candidate → `CheckViolation` on `screening_runs_candidates_check` (`candidates between 1 and 150`). The retention sweep swallows it (`except Exception: pass`), so it fails every night, silently. *Breaks:* SPEC-14 (erasure), "no swallowed errors".
2. **Run stuck "running".** A worker killed mid-call leaves the result `running`. The outbox lease (1 s) runs out long before the claim is stale (10 min), so the next worker can't claim it, returns `Done` and marks the outbox row `done`. Nothing ever retries the result and the run never finishes. *Breaks:* SPEC-15 failure paths ("the row can be claimed again").
3. **ITviec non-text field.** A row with `"so_dien_thoai": 912345678` → `.strip()` on an int → the whole batch fails after 3 tries. *Breaks:* core rule "a bad row goes to needs_review; the batch continues".
4. **Guest cookie not Secure.** `/g/{token}` sets `pragmati_guest` without `Secure` on the hosted demo (the persona cookie has it). *Breaks:* the hosted demo's HTTPS-only cookies.
5. **Two workers miss closing a run.** Each stores one of the last two results; each `finish_run_if_done` still sees the other's row `running` (uncommitted), so neither closes the run. *Breaks:* "the worker is safe to run twice".
6. **Reservation left open.** An exception other than `ScoringError` after `spend.reserve` (a `TypeError` in `_actual`, a DB error in the final transaction) leaves the reservation `open` until the 10-minute sweep, which then releases money that was billed. *Breaks:* SPEC-15 FR-15-17 ("closed in a `finally`").
7. **Dev scripts on the server.** `scripts/fullapp_env.sh` doesn't notice a hosted-demo checkout, so `run_proofs.sh` there would `--reset` the live demo.
8. **Chunk merge drops evidence.** For each criterion the merge keeps the highest score even with no valid quote; chunk 1 at 90 (quote dropped) beats chunk 2 at 60 (valid quote), and the result reads `insufficient_evidence`. *Breaks:* FR-15-10 (a criterion counts only with a valid quote).
10. **Bench ERP sim races (B-24).** Two Roll off clicks both read "not rolled off" and send two event ids. Two placement calls both read the fail counter at 3 and both write 2.
15. **Event console.** `id::text = any(%s)` can't use the primary key: a full scan of candidates, hires and import rows on every 2 s poll of every tab.

## Cause and fix (to do; filled in as each lands)
1. New migration `023_screening_runs_zero_candidates.sql`: the check becomes `between 0 and 150` (the list check `cardinality = candidates` already holds at 0). `retention.sweep` counts every failure except `NotFound` (already erased) in `counts["failed"]`; `retention_sweep` gets `failed` in its allowlist; the CLI prints it.
2. `STALE_CLAIM_MINUTES` 10 → **2** (Hoang, Dec 11: more than 4× the 30 s live-call timeout, so a call still in flight is never claimed twice; the reason sits next to the constant). When the claim fails on a row that is still `running`, `score()` returns `outbox.HELD`; `run_outside` parks the outbox row with `outbox.hold(…, STALE_CLAIM_MINUTES * 60)` instead of finishing it. A held row gives its try back. SPEC-15's failure path gets "2 minutes" for the claim; the reservation sweep stays at 10.
   **Long CVs (Hoang, Dec 11, after a heads-up):** before each chunk's call after the first, `_refresh_claim` sets `claimed_at` again, in the same short transaction as that chunk's reservation (result row 8, then reservation 9 and ledger 10; no lock is held during the call). So the window only has to cover one 30 s call, whatever the number of chunks. If the row is no longer `running` (taken over or final), no further call is made.
   **Chunks per CV:** there is no cap today. A CV makes ⌈length / 120,000⌉ chunks (FR-15-09), bounded only by the import's 10 MB upload limit: up to about 88 chunks. The suite's longest is 3 (300,000 characters). A cap changes FR-15-09 ("nothing dropped") and needs an outcome, a reason code and page text, so it is a question for Hoang (see Result).
3. (B-14) **Hoang, Dec 11:**
   - `so_dien_thoai`: a JSON number becomes `str(v)` (not a bool) and goes through the normal phone normalisation.
   - `ho_ten`, `email` and `cv_text`: a value that isn't text is empty.
   - `ky_nang`: only its text items are kept (B-14's second case: a number failed the `text[]` insert).
   - If normalisation rejects the phone, the row follows the normal import rules. It goes to review when nothing else identifies it (`missing_name_and_contact`). A row that also has a name or an email keeps the unreadable phone as given (core rule, B-07).
4. `secure=settings.is_prod()` on the guest cookie.
5. `finish_run_if_done` takes `select … from screening_runs where id = %s for update` first, so the second worker waits and then sees the first one's commit. Every path already touches the run row after its result rows (store → finish; `_halt`; `retry_run`; settle → finish), so the order is result (8) → reservation (9) → ledger (10) → **screening run (11)**. It is reported through `note_locks`, and the lock order in `CLAUDE.md`, `.claude/rules/core.md` and the `locks.py` docstring gains it.
6. `score()` keeps the reservation that is not yet closed and closes it in a `finally`. Per FR-15-17: **released** if the call was never sent; **settled** if it was (with the actual cost when known, else the full reservation: fail closed). Both are conditional on `status = 'open'`, so a path that already closed it is a no-op.
7. `fullapp_env.sh` refuses (`exit 3`, "REFUSED: hosted-demo checkout") when `.env.prod` exists next to `scripts/`. `demo_reset.sh`, the server's own script, doesn't source it. `proof_deploy.sh` writes its env file to a temp folder.
8. Merge key `(bool(quotes), score)`: an answer with a valid quote wins over a higher one without.
10. Roll off: one `update … set rolloff_event_id = coalesce(rolloff_event_id, %s) … returning rolloff_event_id`; the second click waits on the row and resends the first id, which the ATS dedupes. Fail counter: `update … set value = to_jsonb(value::int - 1) where … and value::int > 0 returning value`. B-24 → fixed.
15. `id = any(%s::uuid[])` for the three lookups, after dropping any wanted id that isn't a UUID (an event's ids are UUIDs by the allowlist; the drop keeps a bad stored value from turning the console into a 500).

**Not done: finding 9** (saving criteria writes no event). SPEC-15 FR-15-21 lists every allowed screening event and AC-15-24 pins it, so a `screening_criteria_saved` event is a SPEC change. Skipped, as agreed; it needs a SPEC-15 change first.

## Migration without a ceiling (an exception, this card only)
Hoang, Dec 11: migration `023` goes in without `MIGRATIONS_MAX` in `docker-compose.yml`. The ceiling exists so that a feature's unproven migration never reaches the demo DB before its PROOF. This card runs the full suite and every proof script before it merges, and the migration only widens a check (`1–150` → `0–150`): no row that is valid today becomes invalid, and nothing reads the new range. The rule stands for every other card.

## Backlog (Hoang, Dec 11)
- Finding 9 → [B-46](../backlog/B-46.md). Findings 11, 13 and 14 → [B-47](../backlog/B-47.md), [B-48](../backlog/B-48.md) and [B-49](../backlog/B-49.md) (the login half of 14 is already [B-25](../backlog/B-25.md)). Finding 12 → added to [B-26](../backlog/B-26.md).
- The 6 smaller findings → [B-50](../backlog/B-50.md) … [B-55](../backlog/B-55.md).
- Fixed here: [B-14](../backlog/B-14.md) (finding 3) and [B-24](../backlog/B-24.md) (finding 10).

## Tests (`tests/test_fix05_review_findings.py`; the guest cookie in `tests/test_deploy_prod.py`), failing before the fix
- `erasing_the_only_candidate_of_a_screening_run`: erase succeeds; the run keeps 0 candidates and an empty list. (1)
- `retention_counts_a_failed_erasure_in_the_event`, `retention_cli_prints_the_failed_count`: a failed erasure is counted in the sweep, its event and the printout. (1)
- `stale_claim_window_is_2_minutes`: 2, and more than 4 × 30 s. (2)
- `a_long_cv_keeps_its_claim_between_chunks`: 3 chunks, each call "70 s" (the claim is backdated inside it). A second worker's claim attempt inside every call fails, and the CV is scored once. It failed with the refresh switched off (`the claim was refreshed before each chunk's call`) and passes with it. (2)
- `a_young_claim_is_held_not_finished_then_reclaimed_after_2_minutes`: a claim 1 min 50 s old is not called again and its outbox row is `held`; 20 s later (timestamps moved back, no status reset) it is claimed once, scored, and the run finishes. (2)
- `two_workers_storing_the_last_two_results_close_the_run`: two worker connections interleaved; the second waits on the first (`pg_blocking_pids`); the run is closed, with one `screening_run_finished`. (5)
- `reservation_is_closed_when_the_cost_cannot_be_computed` / `…_when_the_final_transaction_fails`: the reservation ends `settled`, never `open`; nothing stays reserved. (6)
- `chunk_merge_keeps_the_answer_with_a_valid_quote`: a two-chunk CV ends `scored`, band B, 60. (8)
- `itviec_non_text_fields_do_not_fail_the_batch`: 3 rows → done, 2 created, 1 needs review. The phone number `84912345678` is accepted as `+84912345678`; `912345679`, which normalisation rejects, on a row with nothing else usable → review `missing_name_and_contact`. A number skill is dropped. (3)
- `deploy_guest_cookie_secure_in_prod` (+ `…_not_secure_in_dev`, passes already). (4)
- `fullapp_env_refuses_a_hosted_demo_checkout`: a copy of the script in a temp checkout: sources fine, then exits 3 once `.env.prod` is there. (7)
- `double_click_roll_off_sends_one_event`, `fail_counter_loses_no_count_under_two_calls`: the test holds the row so both requests reach their write (both shown waiting), then lets go. (10)
- `console_lookups_compare_uuids_not_text` (a source check: on tables this small the planner seq-scans either way, so a plan check can't tell), `console_survives_an_id_that_is_not_a_uuid` (a guard, passes already). (15)

## Result
- Before the fix (Dec 11, `pytest tests/test_fix05_review_findings.py tests/test_deploy_prod.py`): **15 failed, 11 passed**. Each fails on the bug itself:
  - (1) `CheckViolation … screening_runs_candidates_check`, `KeyError: 'failed'`, and the CLI printout has no failed count.
  - (2) `assert 10 == 2`, and the outbox row is `'done' == 'held'`.
  - (5) the run was not closed.
  - (6) the reservation was left open, twice.
  - (8) `('insufficient_evidence', None, None) == ('scored', 'B', 60)`.
  - (3) the parser passes the ints through ("a number is the phone as text").
  - (7) exit `0 == 3`.
  - (10) 2 roll-off events, and the counter at 2 instead of 1.
  - (15) `id::text = any(` found.
  - (4) no `secure` on the guest cookie.
- After (Dec 11):
  - The FIX-05 tests: all pass (16 in the file, plus the two guest-cookie tests).
  - Full suite: **`1807 passed, 12 skipped`** (0 failed), one warning (B-13's `opentelemetry`).
  - `scripts/run_proofs.sh`, every proof 0 FAIL: 01 61, 02 63, 03 129, 05 27, 06 37, 07 78, 08 78, 09 141, 10 113, 14 62, 15 90, 16 63, deploy 40 PASS.
  - **How 06 and 15 were run:** the local stack runs `AI_SCORING=sim` and `DEMO_INSPECTOR=1`, but those two proofs expect the defaults (`proof_16.sh` switches to sim by itself). In the first full run that env failed them on things unrelated to this fix: an inspector hidden input on `/pool` (06) and `sim-v1` instead of `standin-v1` (15). Rerun with `AI_SCORING=standin DEMO_INSPECTOR=0` for app and worker, then the env put back:
    - 06: 37 / 0.
    - 15: 89 / 1 on the first rerun. The failing check read the startup log line before the swapped containers had written it.
    - 15 again, after waiting for that line: 90 / 0.
  - Migration 023 applied on the demo DB (`applied up to 023`).
- Chunk cap: no cap today (up to ~88 chunks, ~$0.03, bounded by the $5 cap): parked as [B-56](../backlog/B-56.md).
- Not changed: finding 9 (needs a SPEC-15 change); findings 11–14 and the 6 smaller ones (backlog stubs).
