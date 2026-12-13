# INTENT-12: Offers + counter-offers

**Status:** Approved (Dec 11, Hoang; all leans)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 12 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** CB-F8 (offer drafting, dual sign-off and
counter-offer negotiation) · ROADMAP-02 Parked CL-3 ([clinic log](../clinic/2026-12-05-clinic-change-log.md)) ·
needs row 02 (hires core + PeopleCore hand-off) and row 10 (`ApprovalPort` + `pragmati_approver` DB roles)
**Mode:** full workflow, Opus (immutable versioned offers, `ApprovalPort` dual sign-off in DB, `pragmati_approver`
boundary, single hire hand-off path without breaking `proof_02.sh`, erasure & PII-free events); Sonnet for templates,
comparison UI, proofs and HOW-TO. **Branch:** `feat/12-offers` off `docs/readme-refresh`.

## Problem
- **PRB-12-01 (Carbon Bank, CB-F8):** recruiters draft offers by hand-editing local Word templates (salary, allowances,
  grade, start date), leading to outdated legal clauses and manual typing errors. Offer drafting and sign-off take
  **6 days** (target **4 days**).
- **PRB-12-02 (Carbon Bank, CB-F8):** Word offers circulate over Outlook email for Branch + C&B + Risk approval while
  status is logged in `v14.xlsm`, with zero system pay-band check and real off-band compensation risk.
- **PRB-12-03 (Carbon Bank, CB-F8 + CL-3):** when a candidate counters via phone/Zalo, recruiters save unversioned files
  (`Offer_v2_FINAL_revised.docx`) and restart the full email chain from scratch. Clinic testing (CL-3) found that every
  small revision triggered a 4-step re-approval loop, even when an in-band offer only needed the direct branch manager's
  OK — losing version lineage and top candidates to rival offers.
- **PRB-12-04 (Carbon Bank, CB-F8):** signed offers are emailed as scanned PDFs to RecOps to wait for Friday onboarding
  reconciliation, disconnecting offer acceptance from the existing hires hand-off core (row 02).

## Who it's for
- **Carbon Bank recruiter (and HR exec):** drafts an offer from a structured template, compares counter-offer versions
  side by side, sends an approved offer to the candidate, and records candidate acceptance so it flows straight into
  the existing hires hand-off.
- **Carbon Bank approvers (`cb_branch_manager`, `cb_risk_approver`):** review offer compensation terms and band status
  (without seeing raw candidate PII) and record append-only sign-off or rejection decisions.
- **Silico pod recruiter (adapter parity):** keeps standalone placement flow untouched (`ClientErpApproval` requires no
  internal dual sign-off matrix; `proof_03.sh` stays green).

## Outcome
- **OUT-12-01 (← PRB-12-01, PRB-12-03): template-based offers with immutable, comparable versions.** A recruiter creates
  an offer from a grade/band template (base salary, allowance, grade, branch, start date, standard clauses). Every
  revision / counter-offer creates a new immutable version (`v1`, `v2`, …) — PostgreSQL triggers refuse editing or
  deleting committed versions — and the offer page renders a side-by-side version comparison showing every field change.
- **OUT-12-02 (← PRB-12-02, CL-3): pay-band check + dual Branch/Risk sign-off via `ApprovalPort`.** Each version is
  automatically classified as **in-band** (within template band) or **out-of-band** (above band ceiling). Per CL-3 and
  ROADMAP-03, an in-band version requires **Branch manager** sign-off only; an **out-of-band** version cannot be sent
  without **both** Branch manager and HQ/Risk sign-off (in either order, enforced in PostgreSQL with append-only
  `offer_decisions` timestamps, mirroring row 10).
- **OUT-12-03 (← PRB-12-04): single hire path on acceptance.** Accepting a sent, approved offer creates **exactly one**
  hire by calling the existing `app/core/hires.py` (`record_offer` → `confirm` → `outbox` → `HiringEventsPort`) — no
  second hire path. That hire immediately follows row 02's validation, payroll-lock hold, and PeopleCore hand-off, while
  existing direct hire flows (`proof_02.sh`, `proof_03.sh`) keep passing unchanged.
- **OUT-12-04 (← all): privacy, erasure, audit and proof.** Salary, allowances and candidate details never enter
  `events`, logs or URLs. `pragmati_approver` sees zero raw candidate PII (`full_name`, `email`, `phone`, `national_id`,
  `cv_text`). Unhired candidates' offer compensation terms are erased by `DELETE /v1/candidates/{id}` (row 14) while
  pseudonymous audit records stay intact. `proof_12.sh` and `docs/guide/HOW-TO.md` cover every flow.

## What "better" looks like
| Id | Hypothesis | Measure (where) | Pass | Fail |
| --- | --- | --- | --- | --- |
| H-12-01 | Versions are immutable and comparable | Create `v1`, counter-offer `v2`, attempt SQL `UPDATE`/`DELETE` on `offer_versions`, inspect compare view (DB + HTTP tests, `proof_12`) | `v1` and `v2` both exist with diffs shown; DB trigger refuses `UPDATE`/`DELETE` on `offer_versions` | Version overwritten, missing diff, or edit succeeds |
| H-12-02 | Out-of-band offers cannot be sent without both sign-offs | Create out-of-band offer; try to send with 0 approvals and with only Branch approved; approve both (`branch` + `hq_risk`) in either order then send (DB + HTTP tests, `proof_12`) | Sending with 0 or 1 approval refused (`409`); after both approvals (either order), send succeeds (`303`) | Out-of-band offer sent with fewer than 2 approvals |
| H-12-03 | In-band offers need only Branch sign-off (CL-3) | Create in-band offer; Branch approves → send succeeds without HQ/Risk; counter-offer pushing salary out-of-band resets approval and requires both (test + `proof_12`) | In-band sends after Branch OK; out-of-band counter-offer requires both Branch and HQ/Risk | In-band blocked waiting for Risk, or counter-offer reuses stale approval |
| H-12-04 | Accepted offer creates exactly one hire via existing hires core | Accept sent approved offer with valid national ID; retry accept concurrently/twice; run worker with PeopleCore locked then unlocked (test + `proof_12`) | Exactly 1 hire created and linked; repeat/concurrent accept → `409`; hire flows through row 02 outbox + PeopleCore hand-off; `proof_02.sh` passes unchanged | Duplicate hire, second hand-off path, or `proof_02.sh` regression |
| H-12-05 | Zero PII leaks & approver isolation | `test_approver_role.py` catalog scan, `test_zz_no_pii_in_events.py`, `tests/pii_scan.py`, erasure test (`proof_12`) | `pragmati_approver` has 0 `RAW_NAME` columns; 0 salary/PII in `events` or logs; erasing an unhired candidate removes offer compensation terms | Any raw PII reachable by approvers or leaked into events/logs |

## Out
- **E-signature / PDF generation / DocuSign / email delivery:** offer letters render as clean printable HTML from
  structured template fields; sending marks the approved version `sent` in Postgres (no SMTP/PDF library added).
- **Candidate self-service portal (`POST /v1/applications` / guest offer acceptance):** recruiter records candidate
  counter-offer, decline, or acceptance in the ATS (matching CB-F8's phone/Zalo candidate loop).
- **Requisition headcount consumption / auto-closing requisitions** (deferred to a later row).
- **Job-board posting** (row 13) and **visual restyle** (design system arrives separately).
- **Changing existing direct-hire flows or seed counts** relied on by `proof_01`–`proof_07`.

## Decisions put to Hoang (the leans)
- **D1. In-band vs out-of-band approval rule (`CL-3` + `ROADMAP-03`).**
  - **(a) Lean:** Extend `ApprovalPort` with `offer_steps(in_band: bool) -> tuple[str, ...]`: Carbon Bank `MatrixApproval`
    returns `("branch",)` for **in-band** offers (CL-3) and `("branch", "hq_risk")` for **out-of-band** offers (above
    the template's `max_salary`, ROADMAP-03 Done-when); Silico `ClientErpApproval` returns `()` (auto-approved). Every
    new counter-offer version gets its own fresh approval check (never inheriting approval from an earlier version).
  - **(b) Alternative:** Require both `("branch", "hq_risk")` on every Carbon Bank offer regardless of pay band.
- **D2. Approver DB role & route scope (`pragmati_approver`).**
  - **(a) Lean:** Reuse Row 10's existing `cb_branch_manager` (`pragmati_branch_approver`) and `cb_risk_approver`
    (`pragmati_risk_approver`) personas and `pragmati_approver` group role — widening `/requisitions*` to
    `(/requisitions*, /offers*)` and granting least-privilege access on `offer_templates`, `offers`, `offer_versions`,
    `offer_decisions`, and `offer_%` events (keeping **zero** access to `candidates`, `hires`, or any `RAW_NAME` PII
    column). Updates `test_approver_role.py`'s allowlist cleanly.
  - **(b) Alternative:** Create two new offer-specific approver personas and DB logins so Row 10's `pragmati_approver`
    never touches offer tables.
- **D3. Accepting an offer → single hires core (`proof_02.sh` preservation).**
  - **(a) Lean:** Keep `ApprovalPort.is_approved()` returning `True` for existing direct `/candidates/{id}/hires` calls
    so `proof_02.sh` and `proof_03.sh` pass untouched. On `POST /offers/{id}/accept`, lock `offer` → call
    `hires.record_offer(...)` inside the same transaction with `national_id` (from the accept form), `branch_code`, and
    `start_date` (from the accepted offer version). Link `offers.hire_id` and mark `offers.status = 'accepted'`; any
    repeat or concurrent accept gets `409`.
  - **(b) Alternative:** Block direct `/candidates/{id}/hires` unless an approved offer exists (would break `proof_02.sh`).
- **D4. Template structure & currency.**
  - **Lean:** Seed 4 Carbon Bank grade templates (e.g. `G5 Analyst`, `G6 Senior Engineer`, `G7 Lead / Architect`,
    `G8 Branch Specialist`) + 1 generic Silico template in a `offer_templates` reference table (`min_salary`,
    `max_salary`, `currency`, `default_allowance`, `probation_days`, `notice_days`, `clauses` text). All amounts stored
    as `bigint` VND (or integer minor units + `currency`), never floats.
- **D5. Erasure of unhired offers vs append-only audit.**
  - **Lean:** `offer_decisions` is append-only (no `UPDATE`/`DELETE`, holds ONLY UUIDs + step + decision + reason code +
    DB timestamp — zero salary or PII, like `requisition_decisions`). `offer_versions` is immutable for `pragmati_app`
    and `pragmati_approver` (trigger refuses edits/deletes), while `pragmati_eraser` (and ONLY `pragmati_eraser`) clears
    salary/allowance/notes on unhired candidates' `offer_versions` during `DELETE /v1/candidates/{id}` (remember hires
    already block erasure with `hire_exists`). Zero personal/comp data survives erasure while the audit trail stays intact.
- **D6. Branch base, migration numbering, and workflow mode.**
  - **Migration number:** `docs/readme-refresh` ends at `023`; **Lean:** use `024_offers.sql` on `feat/12-offers` (and
    `down -v` before live proofs), plus the 1-line htmx-4.0.2 SHA-256 restore in `README.md` so `test_foundation_web.py`
    passes on this branch.
  - **Mode:** standard INTENT → SPEC → PLAN → BUILD → PROOF (stopping after INTENT now).
