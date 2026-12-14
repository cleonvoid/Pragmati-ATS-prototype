---
paths:
  - "tests/**"
  - "scripts/**"
  - "fixtures/**"
  - "app/seed.py"
---

# Tests and proof scripts

- **The seed counts proofs 01–07 rely on don't change:** after a fresh `--reset` and the three board exports, 42 created / 21 merged / 2 needs review, and the Carbon Bank recruiter sees 57 candidates, the HR exec 58 (SPEC-01 AC-01-03). A change to `app/seed.py` or `fixtures/` that would move them needs a SPEC change first.
- **`scripts/demo_activity.sh` never touches the reserved showcase cases:** `ERP-ENG-111`, `ERP-ENG-136`, `ERP-ENG-137`, the three seeded Carbon Bank hires (including the payroll-lock hire) and the five task 2 candidates (`fixtures/clinic_task2_ids.md`). It uses other engineers and a new hire instead.
- **Test-run rule (a card):** run the card's tests and the test files of modules it touches (`--lf` while fixing). The full suite runs once, before the card's commit, only when the card touches migrations, grants/RLS/roles, `tests/conftest.py`, `scripts/fullapp_env.sh` or another shared script, masking, erasure or locks; after that, only the affected files. Proofs: only those for flows whose code changed; the full `scripts/run_proofs.sh` at the row's PROOF. Every STOP lists what ran and what this rule skipped (detail: the workflow skill).
- A full-suite report quotes the `N failed, M passed` line. If `-q` hides it, rerun with `-rN --no-header -p no:randomly -o addopts=""`. A list of failing names is not a total.
- Proof scripts: `scripts/proof_NN.sh`, all run by `scripts/run_proofs.sh` (which sources `scripts/fullapp_env.sh`). Proofs 01–15 and `run_proofs.sh` also source `scripts/require_proof_env.sh`: they refuse unless the running app and worker have `AI_SCORING=standin` and `DEMO_INSPECTOR=0` (16 and deploy switch the env themselves). `scripts/fullapp_mode.sh proof|demo` switches the local stack between the two without editing `.env`. PROOF pipes `docker compose logs` (app, sims, worker and db: B-83) through `tests/scan_logs.py`.
- Find elements by `data-*` attributes or ids, never by page text, classes or layout (a message the SPEC fixes, e.g. "Held for HR review", may be checked as text).
- Tests start their own sims on `127.0.0.1:8101` against `pragmati_test`, over real HTTP. `tests/conftest.py` removes `MIGRATIONS_MAX`.
- A race test must show the wait (`pg_blocking_pids`) and a consistent end state. A lock-order check is shown failing on a planted case.
- A mutation check restores the file from a saved copy or a commit, never from whatever git last saw. Live checks use the test DB or a fresh `--reset`, never hand-deleted demo rows.
