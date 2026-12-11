# INTENT-13: Job posting to boards

**Status:** Approved (Dec 11, Hoang; all leans)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 13 · **Serves:** CB-F2 (Multi-Channel Job Posting & Manual Syndication) · **Needs:** Row 10 (Requisitions & approvals)

## Problem
- PRB-13-01: Once a requisition is approved, Carbon Bank recruiters manually log into ITviec, TopDev, LinkedIn, and the careers page separately to copy-paste job descriptions (1–2 hours per requisition, 15+ hours/week across the team).
- PRB-13-02: Because postings are manual and unlinked from requisition status, unapproved roles can leak early, JD text drifts across boards, and filled or closed requisitions leave stale ads live burning paid clicks.
- PRB-13-03: Because boards receive no structured source tag tied back to the posting, imported applicants lose source-of-hire attribution between the board posting and the ATS candidate record.

## Who it's for
- **Recruiters and HR execs** (`cb_recruiter`, `cb_hr_exec`; and Silico pod recruiters for configured channels) right after a requisition reaches `open` status and again when they close the requisition.
- **Public job seekers** viewing the read-only careers listing (no login, no candidate PII, no apply portal).

## Outcome
- OUT-13-01 (← PRB-13-01): Recruiters publish an `open` requisition to configured job boards (ITviec, TopDev, LinkedIn simulators in `sims`, plus the careers page) from the requisition page through the durable outbox, with idempotent delivery so each board receives exactly one posting per requisition even if the worker runs repeatedly.
- OUT-13-02 (← PRB-13-02): Only `open` (approved) requisitions can be published (enforced in core and in PostgreSQL); closing a requisition automatically queues takedown jobs through the outbox that remove every live ad from the boards and the careers page.
- OUT-13-03 (← PRB-13-03): Each posting carries a unique, PII-free `source_tag` sent to the board and accepted back on candidate imports (optional job-level picker/field or row-level column), stored on `candidate_sources` and shown on the candidate page.

## What "better" looks like
- Publishing to all 4 channels takes one action on an `open` requisition (`0` copy-paste loops); pending, rejected, or closed requisitions are refused (`409` and DB-enforced).
- Re-running the worker or clicking Publish twice produces **exactly 1** posting per `(requisition, channel)` on each board simulator.
- Closing a requisition removes all its live ads from the board simulators and the public careers page within seconds via the outbox, with retry on transient board failures and `0` PII in outbound payloads, events, or logs.
- Importing an applicant with a posting's `source_tag` links `candidate_sources` back to that posting and displays the source attribution without breaking any existing fixture import counts (`42 created / 21 merged / 2 needs review`).

## Out
- **`POST /v1/applications` (public candidate apply portal):** explicitly out of scope per `ROADMAP-03.md` / `ADR-2026-002`. The careers page is read-only.
- **Real external board API keys / live paid postings:** all boards are local HTTP simulators in `app/sims/` (`sim_role`), never real internet calls.
- **Salary-band / approval workflow changes:** Row 10's approval DAG is unchanged; approvers still cannot create, post, or close requisitions.

## Decided (Dec 11, Hoang; all leans)
1. **Q1 — Tenants & channels:** Client-neutral `JobBoardPort` with per-tenant configured channels in `tenants.py` — Carbon Bank gets `("itviec", "topdev", "linkedin", "careers")`; Silico gets `("linkedin", "careers")`. Recruiters/HR execs in the owning pod may publish and close; approvers and pod-less `silico_delivery_lead` get `403`.
2. **Q2 — Public careers page:** All 4 channels (including `careers`) sync through `JobBoardPort` → outbox → `app/sims/boards.py` (`sim_board_postings`), and the ATS exposes a public read-only `GET /careers/{tenant_id}` page (no login, reads live `careers` postings from `sims` over HTTP, zero DB role changes, zero candidate PII or pod names).
3. **Q3 — Source tag flow into imports:** Accept optional `source_tag` both at job level (dropdown on `/imports` + optional form field on `POST /v1/candidates/import`) and at row level (optional `source_tag` key/column in ITviec JSON / TopDev & LinkedIn CSV — existing fixtures untouched); store `source_tag` + resolved `posting_id` on `candidate_sources` and show it on the candidate page.
4. **Q4 — Closing a requisition & failure recovery:** Add `'closed'` status to `requisitions` (`POST /requisitions/{id}/close`); closing queues `posting.remove` outbox rows for every active posting; transient board errors retry 3× via the outbox and surface a **Retry** button on failed postings (`posting.publish` / `posting.remove`).
