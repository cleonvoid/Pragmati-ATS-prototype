# FIX-07: robustness findings of the Dec 12 audit

**Status:** done (Hoang OK, Dec 12)
**Found:** Dec 12, 2026, by a whole-repo audit (Claude, ponytail audit; five area reviewers, each finding re-read in the code). **Breaks:** see each item.
**Branch:** `fix/07-robustness` from `full-app`. **Model:** opus (outbox, a migration, spend, startup checks).
**Scope (Hoang, Dec 12):** audit findings 4, 5, 6, 7, 8, 10, 12, 15, 18, 19, 20, and prod refusing placeholder secrets. Finding 14 is in the backlog.

## Steps to reproduce (each is a test in `tests/test_fix07_robustness.py`)
4. **No wait after a slow failure.** The 1 s / 2 s wait is set only when the row is claimed. A try that takes 1.2 s and fails leaves the row due again at once (`due in -0.23 s`): a 3-minute outage of PeopleCore or Bench ERP sends every hand-off to `failed` in about 6 s. *Breaks:* core rule "fail → wait 1 s → fail → wait 2 s → dead".
5. **Fixing an ITviec row that lacks keys: 500.** A row with no `ho_ten`/`email`/`so_dien_thoai` keys goes to review (`missing_name_and_contact`); Edit and import raises `ValueError: a fix may only change fields the row already has`. *Breaks:* SPEC-05 (a review row can be fixed).
6. **"None" in LinkedIn names.** A short CSV row `https://…,Anna` imports as "Anna None"; a row with only a URL as "None None", which skips review. *Breaks:* the import rule "a row missing a name … goes to review".
7. **`--reset-hires` crashes after an accepted offer.** `ForeignKeyViolation … offers_hire_id_fkey` with a traceback; nothing is reset. *Breaks:* HOW-TO's between-participants reset.
8. **`hold()` / `finish()` move final rows.** `hold()` brings a `done` or `dead` row back to `held` (two workers: a finished screening runs and is paid for again); `finish()` overwrites `dead`. *Breaks:* "the worker is safe to run twice".
10. **One bad value fails the whole import.** An ITviec `itviec_id` that is a JSON object fails the batch after 3 tries (`ProgrammingError`); a NUL character (TopDev CSV byte, ITviec `\u0000`) is parsed and would fail the insert the same way. *Breaks:* core rule "the batch continues".
12. **Outbox keys are unique across tenants.** The same event key in a second tenant is answered `duplicate` and dropped, and tells that tenant the key exists elsewhere. *Breaks:* tenant isolation of the outbox.
15. **The sweep forgets money that may have been billed.** A reservation swept after 10 minutes (a worker that died after sending) only lowers `reserved_usd`; `spent_usd` never counts it. *Breaks:* FR-15-17's fail-closed rule; FR-15-18 says "released" (changed here, Hoang Dec 12).
18. **An approval check that can never refuse.** `is_approved` returns `True` in both adapters "until row 12"; row 12 put approval at the offer stage, so the hires branch `not_approved` is dead code.
19. **No index on `candidate_id`.** `candidate_sources`, `pod_notes`, `shortlist_items`, `submittals` (partial indexes only), `screening_results` (key led by `run_id`): the retention sweep and every erasure scan whole tables.
20. **The reservation ignores the scorer's `max_tokens`.** With `max_tokens = 4000` the reservation is `0.002969` (2000 tokens); the worst case is `0.005369`: the cap is no longer an upper bound.
- **Placeholder secrets in prod.** With `DEPLOY_ENV=prod`, the app and the worker start with `DEV_JWT_SECRET=change-me` or any `*_dev_only` value.

## Fix (done Dec 12)
4. `record_failure` sets `next_try_at = now() + BACKOFF[attempts]` (the wait after the try that just failed), so the wait starts at the failure.
5. `imports.queue_fix`: drop the "only fields the row already has" check; `boards.typed_from_form` already lets only the board's editable fields through.
6. LinkedIn name: `" ".join` of the text parts only.
7. `seed --reset-hires`: refuse first, exit non-zero, no traceback: "reset-hires: an accepted Carbon Bank offer points at a hire; run --reset instead (it wipes everything)". HOW-TO 1.5 updated.
8. `hold()` and `finish()`: `and status in ('pending', 'held')`.
10. `itviec_id` through `_text()` (a number as `str()`); `parse_board` refuses any file holding a NUL character as `file_unreadable`.
12. New migration `033`: the outbox key is unique per `(tenant_id, idempotency_key)`; `enqueue` uses that conflict target.
15. `spend.sweep` adds the swept amounts to `spent_usd` as it takes them off `reserved_usd`. SPEC-15 FR-15-18: "counted as spent (fail closed)".
18. Delete `is_approved` from `ApprovalPort` and both adapters, the `not_approved` branch and message in `hires`, the line in `tests/test_approval_port.py` and `test_confirm_needs_the_approval_port_to_say_yes`. The now-unused `approval` argument goes from `hires.confirm`, `hires.record_offer` and `offers.accept` and their callers (`app/web/hires.py`, `app/web/offers.py`, tests). SPEC-10 Q2 and FR-10-02, SPEC-02 FR-02-02: approval lives at the offer stage (row 12).
19. In `033`: `create index … (candidate_id)` on the five tables.
20. Both `spend.worst` calls in `screening.py` pass `max_tokens=scorer.max_tokens`.
- `settings.refuse_placeholder_secrets()` next to `refuse_live_in_prod()` (app and worker start-up): in prod, any secret that is empty, `change-me`, or contains `dev_only` / `dev-only` refuses to start, naming the variable, never the value.

## Tests (`tests/test_fix07_robustness.py`), failing before the fix
- `backoff_starts_when_a_slow_try_fails` (4) · `hold_and_finish_leave_a_final_row_alone` ×2 (8) · `same_event_key_in_two_tenants_is_two_rows` (12)
- `fixing_an_itviec_row_with_missing_keys` (5) · `short_linkedin_rows_have_no_none_in_the_name` (6)
- `an_itviec_id_that_is_an_object_does_not_fail_the_batch`, `a_nul_character_is_an_unreadable_file` ×2 (10)
- `reset_hires_refuses_when_an_offer_has_a_hire` (7) · `sweep_counts_a_stale_reservation_as_spent` (15)
- `hires_have_no_is_approved_check` (18) · `candidate_id_lookups_have_an_index` ×5 (19) · `reservation_covers_the_scorers_max_tokens` (20)
- `prod_app_refuses_a_placeholder_secret` ×3, `prod_worker_refuses_a_placeholder_secret` (placeholder secrets)

## Result
- Before the fix: `22 failed` (tests/test_fix07_robustness.py). Every failure is the bug: `due in -0.23 s`; `hold() brought a final row back`; `another tenant's key swallowed the event`; `ValueError: a fix may only change fields the row already has`; `'Anna None' == 'Anna'`; job `failed` after `ProgrammingError` ×3; NUL `DID NOT RAISE`; `ForeignKeyViolation … offers_hire_id_fkey` with a traceback; `spent` unchanged by the sweep; `is_approved` present; no `candidate_id` index on the 5 tables; `reserved 0.002969 … 0.005369`; prod app `DID NOT RAISE` ×3; worker `exit 0`.
- After: `tests/test_fix07_robustness.py` 22 passed. Full suite: **`2106 passed, 12 skipped`** (0 failed; the run before was `1 failed, 2105 passed`: `test_sim_scorer_prod_worker_starts_in_sim_mode` started a prod worker with this suite's dev DB passwords, which prod now refuses; it now checks the worker's two start-up checks in-process with real-looking secrets, since real ones can't reach the test DB).
- Other tests changed with the behaviour: `test_spend_ledger.py` (swept reservations count as spent), `test_deploy_prod.py` (the key and flag refusals run with real-looking secrets, so the placeholder check isn't what fires), `test_hires_core.py`, `test_placement_lock.py`, `test_offers_core.py`, `test_approval_port.py` (no `approval` argument, no `is_approved`).
- **proof_deploy.sh (Hoang, Dec 12):** it never touches the dev database. It runs in its own Compose project `ats-deployproof` with its own volumes and random secrets (the superuser's too), stops the dev stack only while it holds :8000 and 80/443 and starts it again unchanged, and removes the project with `down -v` on exit (trap on EXIT, INT, TERM). `demo_reset.sh` and `fullapp_env.sh` accept `DEMO_PROJECT=ats-deployproof` (that value only). Checked: `41 PASS / 0 FAIL` (one new check: the throwaway dev-mode stack answers); the dev DB's candidates and imports unchanged (its only new events: the dev worker's own `retention_sweep` on restart); killed with TERM mid-1a: exit 130, no `ats-deployproof` project or volume left, dev stack back (healthz 200). CLAUDE.md's compose rule and the database rules name this one exception.
- All 17 proofs (`scripts/run_proofs.sh`, proof mode): 0 FAIL except proof_08's latency check once (`p95=53.21 ms`, budget 50, on a busy host; alone twice after: 43.12 and 41.28 ms, `78 PASS / 0 FAIL`): added to backlog [B-41](../backlog/B-41.md) (same cause: name matching ~85% of the masking time; Hoang, Dec 12). 01 61, 02 63, 03 129, 05 27, 06 37, 07 78, 08 77/1 then 78, 09 144, 10 113, 11 47, 12 41, 13 39, 14 62, 15 90, 17 30, 16 63, deploy 41.
- Migration ceiling: `MIGRATIONS_MAX: "032"` while building, deleted before the proofs; the demo DB now runs `033`.
- Docs: SPEC-02, SPEC-10, SPEC-15 FR-15-18; HOW-TO (`--reset-hires` refusal, deploy → 41); RUNBOOK (how proof_deploy works, placeholder refusal); CLAUDE.md, `.claude/rules/database.md`.
