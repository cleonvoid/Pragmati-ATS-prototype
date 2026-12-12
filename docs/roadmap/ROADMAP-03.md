# ROADMAP-03: The remaining flows (full app)

**Status:** Active  <!-- Draft → Active → Done -->
**Window:** Mon Dec 7 → **full-app work stops Dec 14 EOD (ICT); Dec 15–17 are for the cold-clone check and recording.** · **Branch:** `full-app` (feature branches come off it and merge back with `--no-ff`; `main` is frozen at tag `week3-submission` until grading is done)
**Sources:** the handout flows not served yet (CB-F1, F2, F4–F8, F10; SI-F1, F4, F5, F7, F8, F10), ROADMAP-02 *Parked*, backlog B-02 and B-11, [ADR-2026-002](../adr/ADR-2026-002.md) (scope change)
**Mode, per row:** **full workflow, Opus, for rows 08, 14 and 15** (personal data, erasure, model calls: INTENT → SPEC → PLAN → BUILD → PROOF, a STOP after each step). **Fast lane for rows 09–13** (INTENT + SPEC in one STOP; PLAN and PROOF keep their own; access and personal-data checks in PROOF are never skipped). Every row: a STOP after each card, and every proof script reruns on any template or CSS change.

The feature number = the row ID (`INTENT-08` is row 08). Rows carry on from ROADMAP-02 (05–07). Every rule in `CLAUDE.md`
still applies (no core branching, PII never leaves the database, RLS, outbox, lock order); ADR-2026-002 changes only what
is in scope.

## Rows, in build order
| Order | Row | What | Size | Serves | Needs | Done when | Slot | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 08 | **Blind CV + Carbon Bank masking**: a deterministic scrubber makes a masked CV (Silico's blind client template; Carbon Bank's reviewer view with contacts and national ID masked); which fields go is tenant config, not core branching | feature (personal data) | SI-F5, CB-F5 · ROADMAP-02 Parked CL-14 | 01 | **An automated leftover-PII check runs the scrubber over every fixture CV in `fixtures/` and fails the test run on any hit** (any seeded name, email, phone in its 3 forms, national ID or profile URL), with a planted-value check proving it catches each kind; the masked view never reads the raw CV; `exec_band_L9` stays hidden from recruiters | – | done (PROOF approved Dec 7, H-08-005-1 and 2 pass; merged into `full-app`) |
| 2 | 09 | **Guest review links**: a pod or recruiter shares a shortlist through a signed, expiring, revocable guest link (guest JWT) showing only masked CVs; the reviewer approves or rejects each candidate (`POST /v1/shortlists/{id}/approve`) | feature (access + personal data) | CB-F5, SI-F7 | 08 | A link opens only its own shortlist's masked CVs (anything else, the pool or a raw CV → `404`); revoked or expired → refused; every view and decision is an event; no other pod's shortlist is reachable | – | **Done** (Dec 7, PROOF-09 141/0, 5 browser checks PASS) |
| 3 | 10 | **Approval workflow + standalone ERP requests**: Carbon Bank requisitions with parallel branch + HQ/risk approval and append-only decision timestamps; Silico's Bench ERP opens a seat with a signed event on `POST /v1/erp/events` that creates a requisition with no HCM keys. Real `ApprovalPort` adapters replace `AutoApprove`. **First card: backlog [B-02](../backlog/B-02.md)** (burst-load the 500 ms path before a second event kind uses it) | feature (data model + inbound integration) | CB-F1, SI-F1 · B-02 | 03 | A Carbon Bank requisition opens only after both approvals, in either order, and a decision can't be edited; one signed seat event makes exactly one requisition; 50 concurrent signed events all get `202` in < 500 ms (p95 reported) and each is processed once | – | **Done** (Dec 8, PROOF-10 113/0, 3 browser checks PASS) |
| 4 | 11 | **Interview scheduling + structured feedback**: slots offered and picked (the client through its guest link, in its time zone), reschedules and no-shows kept; scorecards are blind until the panelist submits their own | feature (data model) | CB-F6, CB-F7, SI-F8 · ROADMAP-02 Parked CL-1, CL-2 | 09, 10 | A panelist can't be double-booked; times are stored in UTC and shown in each party's zone; the database refuses a panelist another's scorecard before they submit; client feedback is visible to its pod only | – | done (merged into `full-app` Dec 11, `95a4c41`: suite 0 failed / 1983 passed, 12 skipped; all 15 proofs 0 FAIL, proof_11 47; H-11-005-1..3 pass, Hoang, Dec 12) |
| 5 | 12 | **Offers + counter-offers**: offers from a template, every version kept; dual Branch + Risk sign-off through `ApprovalPort`; a counter-offer is a new version; an accepted offer becomes the hire through the existing hires core (no second path) | feature (data model) | CB-F8 · ROADMAP-02 Parked CL-3 | 02, 10, 11 | Versions are immutable and comparable; an out-of-band offer can't be sent without both sign-offs; an accepted offer creates exactly one hire that then follows PROOF-02's hand-off; `proof_02.sh` still passes | – | done (PROOF approved Dec 11: suite 0 failed / 1864 passed, 12 skipped; all 14 proofs 0 FAIL, proof_12 41, proof_02 63; H-12-005-1..3 pass; `feat/12-offers`) |
| 6 | 13 | **Job posting to boards**: an approved requisition is posted to ITviec, TopDev, LinkedIn (new simulators in `sims`) and the careers page through the outbox; closing it takes the ads down; the posting's source tag flows back into imports | feature (outbound integration) | CB-F2 | 10 | Only an approved requisition can post; each board gets one posting however often the worker runs; a closed requisition's ads are removed; an imported applicant carries the posting's source | – | done (PROOF approved Dec 11: suite 0 failed / 1855 passed, 12 skipped; all 14 proofs 0 FAIL, proof_13 39; H-13-005-1..3 pass; `feat/13-job-posting`) |
| 7 | 14 | **Dashboards + personal-data retention** (dashboards **cut Dec 9**, Hoang: → row 14b, [B-43](../backlog/B-43.md)): live pipeline and pool dashboards per tenant (extends `/impact`); a retention job and an erasure request (`DELETE /v1/candidates/{id}`) remove an unhired candidate's personal data. **First card: backlog [B-11](../backlog/B-11.md)** (`events` append-only in the database, so erasure provably leaves the audit trail alone) | feature (personal data + access) | CB-F10, SI-F10 · B-11 | 07, 01 | ~~Every tile matches a direct SQL count (as `proof_07.sh`)~~ (cut: B-43); the app and worker roles are refused `update` and `delete` on `events`; **a test scans every `events` payload and finds no personal data (names, emails, phones)**, including every event type rows 08–15 add; after erasure the PII scan (with the erased candidate's values captured before erasure) finds nothing for them in any table, while their events stay unchanged | – | done (PROOF approved Dec 10: suite 0 failed / 1653 passed, 12 skipped; every proof 0 FAIL, proof_14 62; H-14-005-1, 2 and H-14-006-1 pass; dashboards cut to B-43; merged into `full-app`) |
| 8 | 15 | **AI screening**: rank candidates against a requisition through `ScoringPort`, in the worker, on masked text only; a deterministic stand-in scorer for tests and an OpenRouter adapter behind an explicit flag (rules in ADR-2026-002) | feature (personal data + outside service) | CB-F4, SI-F4 · ROADMAP-02 Parked CL-5 (trust in review) | 08, 10 | With the flag off no network call is made; tests use only the stand-in; the spend cap refuses a call that could pass it; a repeat document is a cache hit costing 0; every call emits `token_cost_usd` and `cache_hit`; outgoing request bodies contain no seeded PII; a hidden (`exec_band_L9`) candidate is never scored for a recruiter | – | done (PROOF approved Dec 9: suite 0 failed / 1517 passed, every proof 0 FAIL, H-15-007-1…3 and H-15-009-1, 2 pass; merged into `full-app`; backlog B-38, B-39 from it) |
| 9 | 16 | **Demo controls**: per-tenant AI kill-switch in the DB (flips live, the other tenant unaffected); failures injectable on cue through the fake model with plain per-CV states and Retry; an FDE Inspector drawer (event console + controls, `DEMO_INSPECTOR=1`); "try to break it" CVs on the demo stack; B-44 and the persona-page wording | feature (tenant isolation + AI) | showcase brief · B-44 | 15 | Switch off mid-run: 0 further model requests for that tenant, the rest "Not screened: AI paused", 0 open reservations, the other tenant's run completes; only the designated role flips it (DB-enforced); every injected fault ends in a plain final state with no 500; Retry recovers the failed CVs; injection badge and Withheld result shown live; new events allowlisted and PII-free | – | done (PROOF approved Dec 10: suite 0 failed / 1789 passed, 12 skipped; every proof 0 FAIL, proof_16 63; H-16-004-1, H-16-006-1/2, H-16-007-1 pass; merged into `full-app`; H-16-009-1 open until the freeze and deploy) |
| 10 | 17 | **First-look UX**: clearer nav labels and page hints; pipeline status + next action on Pool and Candidate; "Start here" landing page and actionable empty states; "Not given by the board" for blank seniority/availability; contact details (with copy) after shortlisting for authorised internal recruiters; "Disagree with this score" (fixed reasons, PII-free event); plain screening failure wording; shorter "Share with client" link flow. No visual restyle | feature (personal data + events + UX) | Session 7 live test, Class 1 test | 01, 09, 15, 16 | Every nav/page hint, status/next-action, Start here, empty state, and plain failure message works with all existing `data-*` hooks intact; internal shortlist shows contacts under RLS with 0 leaks to guests/URLs/logs/events; screening disagreement records fixed reason codes only with allowlisted PII-free event and pod/role enforcement; full suite, all proofs, and HOW-TO pass | – | done (PROOF approved Dec 12: suite 0 failed / 1858 passed, 12 skipped; all 14 proofs 0 FAIL, proof_17 30; H-17-003-1, H-17-005-1, H-17-006-1 pass, Dec 12, on `full-app` @ `4ed1586`; merged into `full-app` before the checks; backlog B-58 from it) |
| 11 | 18 | **Cross-pod soft lock (double-pitch warning)**: a pod that logs contact or shortlists an engineer another pod has an active submittal for must acknowledge a warning with a reason (≥ 20 chars, kept in its own pod); "Submitted in another pod" status; a PII-free `submittal_collision_acknowledged` event; `/impact` warnings vs blocked. The other pod stays anonymous (client confidentiality). Placement hard lock unchanged | feature (access + stored free text + events) | SI-F6 (soft part) · ROADMAP-02 Parked "soft locks" | 01, 03, 09, 17 | No acknowledged-less action on a collided engineer (server 409); other pod's name/id in no page, fragment or event; placed still 409; reason pod-private (FORCE RLS), never in events, erased with the candidate; pool/shortlist/placement proofs pass; HOW-TO updated | – | done (PROOF approved Dec 12: suite 0 failed / 2156 passed, 12 skipped; proof_18 30 PASS; all 18 proofs 0 FAIL before review commit `789e818`, rerun after it deferred by Hoang; H-18-004-1/2 pass; `feat/18-soft-lock`; backlog B-62 from it) |
| 12 | 19 | **Design system + Silico white-label**: `--prg-*` tokens, rail + 48 px top bar + RLS chip, AI-paused & payroll-lock banners, `AI-EvidenceCard` + locked band labels, Band C/D HITL advance guardrail, guest compliance strip + sticky bar, Silico white-label theme + terminology + FinOps cost rule (zero template branching) | feature (events + permissions + UX) | demo readiness, CL-5, white-label | 08, 09, 15, 16, 17, 18 | Tokens mapped; zero template tenant branching; Band C/D advance requires ≥ 20-char reason (pod-private, PII-free event); Silico recruiters see 0 cost pills; all `data-*` hooks, full suite, all proofs, and HOW-TO pass | – | building |
| 13 | 20 | **Data Room reseed** (placeholder, Hoang Dec 12: no INTENT yet) | – | – | – | – | – | todo |

<!-- Row status: todo → building → done (done = its PROOF approved and docs/guide/HOW-TO.md updated for the row; the guide covers rows 00–10 and 15 as of Dec 9) -->

## Notes
- **Order** is as Hoang set it (Dec 7). Each row's Needs are built before it in this order.
- 08 comes first because 09 (guests see only masked CVs) and 15 (only masked text leaves the system) depend on it.
- 10 replaces the `AutoApprove` stub; 12 reuses its `ApprovalPort` for dual sign-off.
- 12 must not add a second hire path: an accepted offer goes through the same hires core, outbox and `HiringEventsPort` as rows 02 and 03.
- **Row 14, from row 15 (SPEC-15):** erasure deletes screening_results and scoring_cache rows for the candidate (both hold
  quotes from the CV; the cache key includes `candidate_id`, so it is a plain DELETE).
- Backlog pulls (Dec 7, Hoang): **B-02 → row 10** (first card), **B-11 → row 14** (first card).
- Out-of-scope API paths now placed: `POST /v1/shortlists/{id}/approve` → 09; `DELETE /v1/candidates/{id}` → 14.
  `POST /v1/applications` (the guest portal's apply path) stays out of scope.
- **Row 14, current event types (checked Dec 7 against the `ALLOWED` map in `app/core/events.py`): none carries personal
  data.** Every property is a UUID id, a count, a duration or latency, a code from a fixed list, a pod id, or `erp_id`
  (pattern `ERP-ENG-111`, which can't match an email, a phone, a name or a 12-digit ID); `tenant_context` holds only
  tenant, pod and role. `tests/pii_scan.py` already scans `events` and the outbox payloads for every seeded value. What
  stays are ids. `candidate_id` and `hire_id` are pseudonymous: only our own rows link them to a person. **`erp_id` is
  not pseudonymous from the outside: the Bench ERP maps it to a person.** Row 14's SPEC must decide what happens to
  `erp_id` in events after erasure, along with `candidate_id` and `hire_id`, since the events themselves can no longer
  be changed.
- **Row 14, from row 09 (Hoang, Dec 7):** guest reviewers' comments (`shortlist_decisions.comment`, ≤ 500 characters of
  free text, owning pod only) can hold personal data about the candidate: erasure must clear them on the erased
  candidate's items and remove those `shortlist_items`; the PII scan must cover the column.

## Build order and cuts (Hoang, Dec 8)
- **Order: 15 → 14 → 11.** Rows 12 and 13 are **cut if not started by end of Dec 12** (ICT). **Dec 14 is a buffer day**
  (no new row starts on it).
- **Dec 10 (Hoang): rows 11–13 cut; row 16 (demo controls) added**, Opus, full workflow, target end of Dec 11.
- **Dec 11 (Hoang): row 17 (First-look UX) added**, full workflow (Opus for personal data, events, permissions or DB changes; Sonnet for pages and copy), no visual restyle (design system arrives Dec 12).
- **Dec 11 (Hoang): row 11 restored on `feat/11-interviews`** (independent branch off `docs/readme-refresh`, to be renumbered & merged in order once confirmed).
- **Dec 11 (Hoang): row 12 restored on `feat/12-offers`** (independent branch off `docs/readme-refresh`; offers attach directly to candidates/requisitions without requiring Row 11's interview tables; migrations & lock ranks to be renumbered when merged in order).
- **Dec 12 (Hoang): row 18 (cross-pod soft lock) added**, fast lane, Opus; the planned design system + Silico theme becomes row 19 and the Data Room reseed row 20 (both placeholders until their INTENT).
- **Dec 11 (Hoang): row 13 restored on `feat/13-job-posting`** (independent branch off `docs/readme-refresh`, to be renumbered & merged in order once confirmed).

## Timebox and cut order for rows 18–20 (Hoang, Dec 12)
- **Timebox:** row 18 is done today (Dec 12). Row 19 starts on Dec 13 in the morning at the latest.
- **If late, cut in this order:**
  1. Row 20 shrinks to a seed chore with only 3 demo cases: a Carbon Bank 4-page CV; a Silico 6-page CV with a footer phone and a GitHub URL; a Go/K8s engineer submitted in two pods.
  2. Row 18's `/impact` tile (FR-18-10, AC-18-09).
  3. Row 19 items, per row 19's own cut list.
- **Never cut** row 19's tokens, evidence card and band labels.

## Cut list (if behind, in order)
1. Row 13 (job posting).
2. Row 14's dashboards (keep retention and B-11). **Cut Dec 9 (Hoang): → row 14b, [B-43](../backlog/B-43.md).**
3. Row 11's time-zone handling (keep Carbon Bank's single-zone scheduling and blind scorecards).

## Parked
- **Still out of scope, on `full-app` too (ADR-2026-002), until this roadmap has a row for them:** real PDF parsing
  (also needs a new dependency, so ask first), real auth (would replace the JWT stub), hosting, the guest apply portal
  (`POST /v1/applications`).
- **Carried from ROADMAP-02 *Parked*, unchanged:** CL-7 "Possibly the same person", CL-4 internal transfers, soft locks
  and interview holds (the full SI-F6 state machine; the soft part, the double-pitch warning, is row 18), and the items waiting on a decision-maker (CL-10, CL-12, CL-9,
  restoring other pods' submittals after a Cancel). Now covered by rows: CL-14 → 08, CL-1 and CL-2 → 11, CL-3 → 12,
  CL-5 (trust part) → 15.
- **Backlog not pulled:** B-01, B-03 to B-10, B-12 stay queued in `docs/backlog/BACKLOG.md`.
