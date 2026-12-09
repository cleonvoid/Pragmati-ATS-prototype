# INTENT-14: Live dashboards, personal-data retention and erasure (Decree 13)

**Status:** Approved (Dec 9, Hoang; decisions D1–D12 in SPEC-14)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 14 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** CB-F10 (pipeline tracking, executive reporting,
PDPA exceptions), SI-F10 (cross-pod pool governance, visibility, compliance audits) · backlog [B-11](../backlog/B-11.md)
(first card) · needs row 07 (`/impact`) and row 01 (the shared pool)
**Mode:** full workflow, Opus (personal data, deletion, access). **Branch:** `feat/14-dashboards-retention` off `full-app`.
**Migrations:** new ones start at 017; while unproven, `docker-compose.yml` sets `MIGRATIONS_MAX=016` (never lower: the
demo DB already runs 016).

## Problem
- **PRB-14-01 (both, erasure):** an unhired candidate's personal data stays forever: name, contacts, CV text, the board's raw
  row, pod notes, guest comments, screening quotes. Nobody can honour a Decree 13 erasure request, or prove one was
  honoured ("orphaned unhired CVs violate Decree 13"; Carbon Bank's CISO, Silico's US/EU client audits; Silico's $135K deal).
- **PRB-14-02 (both, retention):** there is no expiry. Imported candidates have `consent_at` NULL ("Consent not
  verified") and are kept with no limit ("no automated consent expiry").
- **PRB-14-03 (both, proof):** the audit trail (`events`) can be changed by the app and worker roles today (B-11), so an
  erasure can't be shown to have left the audit trail alone, and nothing proves no event holds personal data.
- **PRB-14-04 (both, visibility):** pipeline and pool figures are rolled up by hand: Carbon Bank 4–6 h/week (Monday pivot
  deck, stale by Tuesday), Silico 15–25 h/week across 18 pods. `/impact` shows the prototype's own figures, not the pipeline.

## Who it's for
- **The candidate** who asks to be forgotten, and **the HR exec / DPO** (Carbon Bank HR Ops, SH-5; Silico's CTO, SH-7) who
  must carry the request out and show an auditor that it was done, and that only what was allowed was kept.
- **Carbon Bank's CISO (SH-4) and Silico's client auditors**, who need erasure and retention enforced by the system, not by
  a promise.
- **HR Ops and the CFO (Carbon Bank), Mai Truong (SH-8) and the COO (Silico)**, who want pipeline and pool numbers that
  are live and match the data, without a Monday rollup.

## Outcome
- **OUT-14-01 (← PRB-14-01):** an authorised person erases one unhired candidate (`DELETE /v1/candidates/{id}`). After it,
  **none of their personal data is in any table we own**: checked by the PII scan with the candidate's values captured
  just before erasure. A candidate in a live hire is refused with a reason, never half-erased.
- **OUT-14-02 (← PRB-14-02):** a retention job in the worker erases candidates past the retention rule, the same way, and
  reports counts only.
- **OUT-14-03 (← PRB-14-03):** `events` is append-only in the database (B-11): the app and worker roles are refused
  `update` and `delete`. An erasure leaves every event unchanged, and a test scans every event payload, of every event
  type rows 08–15 add, and finds no name, email or phone.
- **OUT-14-04 (← PRB-14-04):** live pipeline and pool dashboards per tenant, extending `/impact`. Every tile matches a
  direct SQL count (as `proof_07.sh` does), and a tile never shows another pod's name or pod-private data.

## What "better" looks like
| Id | Hypothesis | Measure (where) | Pass | Fail |
| --- | --- | --- | --- | --- |
| H-14-01 | Erasure removes every personal value we hold | PII scan before/after erasure of planted candidates (one per data path: import, merge, notes, guest comment, screening, Bench ERP) | 0 hits for the erased candidates in any table we own; their events byte-identical | Any hit, or an event changed |
| H-14-02 | The audit trail can't be edited | As `pragmati_app` / `pragmati_worker`: `update events`, `delete from events` | Refused (permission denied) | Either succeeds |
| H-14-03 | Dashboards are live and right | Each tile vs a direct SQL count, after imports, hires and an erasure | Equal, every tile | Any mismatch |
| H-14-04 | Retention runs without a person | Worker run with planted candidates past and inside the rule | Only those past the rule are erased; an event with counts only | Any wrong one erased or kept |

## Out
- Erasing a **hired** candidate (an employee: labour-law retention, and the copy in PeopleCore / Bench ERP is the client's
  system). Refused with a reason.
- Changing or deleting **events**, ever (they stay as the audit trail; what they may hold is a SPEC decision).
- Erasure in the **outside systems** (PeopleCore, Bench ERP, the model provider's logs); the simulators' tables are not ours.
- A consent-collection flow, a candidate self-service portal (the guest apply portal stays out, ADR-2026-002), exports or
  scheduled reports. Dashboards are on-screen only.
- If time runs short, the roadmap's cut list drops the dashboards first and keeps B-11 and erasure.
