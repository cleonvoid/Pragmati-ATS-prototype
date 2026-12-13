# INTENT-11: Interview scheduling + structured feedback

**Status:** Approved (Dec 11, Hoang; all leans)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 11 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** CB-F6 (interview scheduling and reschedule
coordination), CB-F7 (interview evaluation, feedback collection and debrief), SI-F8 (3-party client–candidate interview
scheduling and feedback) · ROADMAP-02 Parked CL-1, CL-2 ([clinic log](../clinic/2026-12-05-clinic-change-log.md)) ·
needs row 09 (guest review links) and row 10 (requisitions and DB role isolation)
**Mode:** full workflow, Opus (DB-enforced blind scorecards, concurrency/double-booking prevention, guest-link slot
picking and feedback, erasure coverage, events); Sonnet for UI templates, proofs and HOW-TO. **Branch:**
`feat/11-interviews` off `docs/readme-refresh`.

## Problem
- **PRB-11-01 (Carbon Bank, CB-F6 + CL-1):** recruiters hunt branch director and risk panelist availability in Outlook,
  ping-pong slots with candidates over Zalo or phone, and overwrite dates in personal Excel files. A last-minute panelist
  decline forces a full manual restart (**4–6 days** lost), and reschedule and no-show history disappears into chat.
  Clinic testing (CL-1) also showed that auto-booking directors' calendars without asking led to **~20%** of senior
  interviews being cancelled: the confirmation step cannot be skipped.
- **PRB-11-02 (Carbon Bank, CB-F7 + CL-2):** episodic branch interviewers abandon slow VDI scorecard screens (15-minute
  Citrix timeout) and reply-all on Outlook from their phones ("Good background, weak SQL"). Junior panelists see the
  branch manager's score first (**anchoring bias**), rubrics go unused, debrief takes **3–5 days** of chasing replies,
  and no structured decision record exists for audit. Clinic testing (CL-2) confirmed managers answer from mobile/light
  screens and that the 5 PM deadline was recruiter-driven, not manager-driven.
- **PRB-11-03 (Silico, SI-F8):** coordinating a Vietnam engineer (ICT) with a US/EU client reviewer (EST/PST/CET) takes
  4–6 messages across Slack, email and Zalo (**1–3 days** of timezone ping-pong). When a client sprint release triggers a
  reschedule, the coordinator restarts manually across all parties.
- **PRB-11-04 (Silico, SI-F8):** foreign client technical feedback lands as unstructured Slack messages and is copied as
  a truncated note into pod Excel. It must be captured in a structured form on the pod's record while staying strictly
  **pod-private** (client NDA isolation; cross-pod sharing was parked in CL-16).

## Who it's for
- **Carbon Bank recruiter:** offers interview slots to a candidate and assigned panelists, records confirmations,
  reschedules and no-shows, and tracks scorecard completion.
- **Carbon Bank panelists (e.g. branch and technical/risk interviewers):** submit structured scorecards from a fast,
  plain HTML form (works on low-bandwidth VDI or phone) without seeing other panelists' scores until they submit their own.
- **Silico pod recruiter:** offers slots for a shortlisted candidate and reads structured client interview feedback inside
  their own pod only.
- **Silico client reviewer (guest):** opens their existing guest review link, sees offered slots in their own timezone,
  picks a slot (or requests a reschedule), and submits structured client feedback — still seeing only masked candidate
  details.

## Outcome
- **OUT-11-01 (← PRB-11-01, PRB-11-03): offer-and-pick scheduling with double-booking prevention and full history.**
  A recruiter creates an interview for a candidate (linked to a shortlist item or standalone for Carbon Bank) and offers
  one or more candidate/panelist time slots — never auto-booking without an explicit pick/confirmation (CL-1). Picking a
  slot schedules the interview; reschedules, cancellations and no-shows append to an immutable history (never overwriting
  prior slots). The database prevents double-booking the same panelist into overlapping scheduled slots, even under
  concurrent requests.
- **OUT-11-02 (← PRB-11-03): UTC storage with per-party timezone display.** Every slot start and end time is stored in
  UTC (`timestamptz`) and displayed in each viewer's timezone (default ICT for internal users; selectable IANA timezone
  on the guest link, e.g. `America/New_York`, `Europe/Berlin`, `Asia/Ho_Chi_Minh`).
- **OUT-11-03 (← PRB-11-02): database-enforced blind scorecards.** Each assigned panelist submits a lightweight HTML
  scorecard (fixed rubric ratings + recommendation + optional comment ≤ 500 characters). PostgreSQL RLS refuses a
  panelist from reading another panelist's scorecard on that interview until their own scorecard is submitted.
- **OUT-11-04 (← PRB-11-03, PRB-11-04): guest-link slot picking and pod-private client feedback.** Through the existing
  Row 09 guest link (`pragmati_guest`, zero raw candidate PII), a client reviewer picks from offered slots in their
  timezone, can request a reschedule, and submits structured client feedback. That feedback is visible only to the owning
  pod (enforced by pod RLS; invisible to other pods and delivery lead write routes).
- **OUT-11-05 (← all): privacy, erasure, audit and proof.** Free-text scorecard and client-feedback comments stay on
  candidate-linked rows only — never in `events`, logs or URLs — and are erased by `DELETE /v1/candidates/{id}` (row 14)
  and covered by `tests/pii_scan.py`. Every scheduling, reschedule, no-show, scorecard and client-feedback action emits an
  allowlisted PII-free event. `proof_11.sh` and `docs/guide/HOW-TO.md` cover every flow.

## What "better" looks like
| Id | Hypothesis | Measure (where) | Pass | Fail |
| --- | --- | --- | --- | --- |
| H-11-01 | No panelist can be double-booked | Two concurrent bookings for the same panelist on overlapping UTC ranges (DB + HTTP tests, `proof_11`) | Exactly 1 succeeds (`201`/`303`); the second is refused (`409` / DB exclusion or lock error) with 0 overlapping scheduled rows | Both succeed, or any overlapping scheduled pair exists |
| H-11-02 | Times are stored in UTC and shown in each party's timezone | Create slots in ICT, view and pick as US/EU guest in `America/New_York` / `Europe/Berlin`, inspect DB (test + `proof_11`) | DB stores exact UTC `timestamptz`; internal view renders ICT; guest view renders the guest's chosen zone accurately (DST-safe via `zoneinfo`) | Offset error, naive timestamp in DB, or mismatched slot after pick |
| H-11-03 | Blind scorecards are enforced by PostgreSQL, not just UI | Panelist A queries `interview_scorecards` directly in SQL and via HTTP before and after submitting own scorecard (DB + HTTP tests, `proof_11`) | Before submit: Panelist B's submitted scorecard returns 0 rows to Panelist A (even on direct SQL); after Panelist A submits: Panelist B's scorecard becomes visible | Panelist A reads Panelist B's scorecard before submitting |
| H-11-04 | Client feedback is pod-private and guest-safe | Silico guest picks slot and submits feedback; Pod A, Pod B and raw-CV crawl check access (DB + HTTP tests, `proof_11`) | Pod A sees the slot and feedback; Pod B gets 0 rows / 404; guest routes expose 0 raw candidate PII (`name`, `email`, `phone`, `cv_text`) | Cross-pod leak or any raw PII on guest pages |
| H-11-05 | Reschedules and no-shows keep full history | Schedule → reschedule → mark no-show → reschedule → complete (test + `proof_11`) | Every prior slot and status transition remains queryable in history; freed slots allow new bookings for that panelist | Overwritten timestamp, missing history, or stale lock blocking re-booking |
| H-11-06 | Zero PII leaks and clean erasure | `tests/pii_scan.py` over all new tables/events + candidate erasure test (`proof_11`) | 0 PII hits in `events`; erasing an unhired candidate removes all scorecard/client-feedback text and interview PII links while keeping audit events intact | Any PII in `events` or leftover comment text after erasure |

## Out
- **Real calendar, video or chat integrations** (Outlook/Exchange, Google Calendar, Zoom, Teams, Zalo): slot offer/pick
  and reschedule history live in Postgres; external sync stays out of scope.
- **Auto-booking without confirmation** (explicitly rejected by CL-1).
- **Candidate self-service portal or candidate login** (`POST /v1/applications` remains out of scope per ADR-2026-002):
  recruiters record the candidate's confirmed slot on internal loops; external clients pick via the existing guest link.
- **Cross-pod sharing of client feedback** (parked in CL-16; NDA isolation keeps client feedback pod-private).
- **Enforced 5 PM scorecard deadlines, reminder emails or escalation timers** (CL-2: recruiter-driven, not manager need).
- **Visual restyle** (design system arrives separately) and **changing seed counts** relied on by `proof_01`–`proof_07`.
- **Offers and counter-offers** (row 12) and **job-board posting** (row 13).

## Decisions put to Hoang (the leans)
- **D1. Panelist personas & DB enforcement of blind scorecards.**
  - **(a) Lean:** Add two Carbon Bank panelist personas (`cb_panelist_1` "Branch interviewer", `cb_panelist_2`
    "Technical interviewer") with their own least-privilege DB login roles (`pragmati_panelist_1`,
    `pragmati_panelist_2`) under a `pragmati_panelist` group role — mirroring Row 10's `pragmati_approver` pattern.
    RLS checks `current_user` (cannot be forged via `SET LOCAL`), refuses reading another panelist's scorecard until
    the caller's own scorecard is submitted, and keeps `pragmati_approver` + `tests/test_approver_role.py` completely
    untouched. Recruiters/HR execs (`pragmati_app`) schedule interviews and see submitted scorecards (or only once all
    panelists submit — confirm preference).
  - **(b) Alternative:** Reuse `cb_branch_manager` and `cb_risk_approver` as the two panelists by expanding
    `pragmati_approver`'s DB grants and `/requisitions*` route gate to include interviews and scorecards. Fewer personas
    in the picker, but widens Row 10's strict approver role boundary.
- **D2. Double-booking prevention mechanism.**
  - **(a) Lean:** PostgreSQL `EXCLUDE USING gist` constraint (via built-in `btree_gist`) on scheduled panelist time
    ranges `tstzrange(starts_at, ends_at, '[)') WHERE (status = 'scheduled')`, plus explicit lock-order integration in
    `app/core/locks.py`. Guarantees zero overlaps even under concurrent requests or direct SQL.
  - **(b) Alternative:** Dedicated `panelists` lock row + SQL overlap check in `app/core/` (if `btree_gist` is unavailable
    or unwanted).
- **D3. Timezone handling scope (`ROADMAP-03` cut list item 3).**
  - **(a) Lean:** Keep full UTC storage (`timestamptz`) + per-party timezone rendering using Python stdlib `zoneinfo`
    (zero new dependencies; satisfies `SI-F8` and the Done-when line).
  - **(b) Alternative:** Take cut list item 3 — single ICT zone for Carbon Bank scheduling + blind scorecards only,
    skipping cross-timezone conversion.
- **D4. Guest slot picking & client feedback entry point.**
  - **(a) Lean:** Extend the existing Row 09 guest link (`/guest` and `/guest/items/{ref}`) — no second token system.
    When an interview with offered slots exists for a shortlisted candidate, the guest sees offered slots in their
    chosen timezone, picks one (or requests reschedule), and submits structured client feedback on the same masked page.
    `pragmati_guest` gets minimal grants on interview slots + client feedback only (zero raw candidate tables).
  - **(b) Alternative:** Issue a separate interview-only guest link.
- **D5. Scorecard rubric & debrief visibility for recruiters.**
  - **Lean:** 3 fixed numeric ratings (1–5: Role/Technical fit, Problem solving, Communication) + recommendation
    (`strong_yes`, `yes`, `no`, `strong_no`) + optional comment (≤ 500 chars, deleted on erasure, never in `events`).
    Recruiters/HR execs see completion count ("1 of 2 submitted") and individual scorecards once submitted (while
    assigned panelists stay blind to peers until they submit their own).
- **D6. Branch base, migration numbering, and workflow mode.**
  - **Migration number:** `docs/readme-refresh` ends at `023_screening_runs_zero_candidates.sql`, while `feat/17-first-look`
    also uses `024_screening_disagreements.sql` (and the local `ats-fullapp` DB volume currently has that `024` applied).
    **Lean:** use `024_interviews.sql` on `feat/11-interviews` (and `down -v` before live proofs), or start at `025` if
    you plan to merge `feat/17-first-look` before Row 11.
  - **README checksum test:** `tests/test_foundation_web.py::test_htmx_vendored_and_checksum_in_readme` fails on
    `docs/readme-refresh` because the refreshed `README.md` omits the vendored htmx-4.0.2 SHA-256 string. **Lean:** fix
    that 1 line in `README.md` in C-11-001 (or cherry-pick) so the full pytest suite is 0 failed on this branch.
  - **Mode:** `ROADMAP-03` allows fast lane (INTENT + SPEC together) for Row 11, or standard step-by-step STOPs.
    Stopping at INTENT now; let me know if you want standard SPEC next or any fast-lane adjustments.
