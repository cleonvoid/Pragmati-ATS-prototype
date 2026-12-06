# ROADMAP-02: Clinic-driven changes

**Status:** Done  <!-- Draft → Active → Done -->
**Window:** Sat Dec 5, 17:40 → Sun Dec 6, 23:59 ICT (final code due) ·
**Sources:** Artifact 11 clinic change log, [`docs/clinic/2026-12-05-clinic-change-log.md`](../clinic/2026-12-05-clinic-change-log.md) (CL-NN below = its row NN), ROADMAP-01's *Parked* list, `CLAUDE.md` (Rules win)
**Mode:** fast lane is on (INTENT + SPEC in one STOP; PLAN and PROOF keep their own).

The feature number = the row ID (`INTENT-05` is row 05). Rows carry on from ROADMAP-01 (00–04).

## Rows, in build order
| Order | Row | What | Size | Serves | Needs | Done when | Slot | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 05 | **Edit and import a needs-review row**: the uploading pod fixes a `needs_review` row on the import job page and imports it through the same dedupe as import | feature (personal data + data model) | CB-F3 · clinic task 1 · CL-8 (01:17: the Carbon Bank recruiter calls the candidate and fills the missing details in by hand, or copies them from the CV) | 01 | A fixed row creates or merges exactly one candidate, through the worker; a match with a hidden candidate is only "held for HR review"; `restricted_match` rows and other pods get `404`; a double submit gives one `409`; the PII scan stays at 0 | Sat Dec 5 evening | done (PROOF approved Dec 5; FIX-03 during PROOF; backlog B-07, B-08 from it) |
| 2 | 06 | **Show a pod its withdrawn submittals** | feature (details at INTENT-06) | SI-F6 · CL-15 (00:54–00:57: a pod lead finds out a finalist was placed elsewhere only when they look; show "N of your submittals were withdrawn" where they look first) | 03 | Pod B opens Pool and sees "N of your pod's submittals were withdrawn in the last 14 days → view" after Pod A places their engineer; a restored submittal drops out; no other pod sees it or is named (SPEC-06 AC-06-01…10) | Sun Dec 6 | done (PROOF approved Dec 6, H-06-005-1 pass; merged into main, tag `revision-2`; backlog B-09, B-10, B-11, B-12 from it) |
| 3 | 07 | **Impact panel** (`/impact`): read-only tiles per tenant from `events` (import merge rate, held hand-offs, roll-off and webhook p95, PII-in-events = 0) | feature, fast lane (reads personal data for the PII scan) | Artifact 12 (Impact Statement) · flows #1–#3 | 01, 02, 03 | `proof_07.sh` matches every tile to a direct SQL count, the PII tile is 0, and `proof_01`, `02`, `03`, `05`, `06` still pass (SPEC-07 AC-07-01…12) | Sun Dec 6, cut 12:00 ICT (through PROOF and merged) | done (PROOF approved Dec 6, H-07-003-1 and 2 pass; merged into main, tag `impact-panel`; backlog B-13 from it) · **taken despite the triage rule by Hoang's decision: read-only, no migration, serves Artifact 12 (Impact)** |

<!-- Row status: todo → building → done (done = its PROOF approved) -->

## Notes
- 05 came off ROADMAP-01's *Parked* list ("Edit and import a needs-review row inline", decided Dec 3); the clinic
  confirmed the need.
- Both rows must keep `scripts/proof_02.sh` and `scripts/proof_03.sh` passing.

## Cut list (if behind, in order)
1. Row 06.
2. Row 07: if it isn't merged by 12:00 ICT Dec 6, log "designed, not shipped" and stop.

## Parked
From the clinic change log, in this order:
- **CL-14 Blind CV** (Silico; first in line). Spec inputs from the clinic: the fields to remove (name, phone, GitHub,
  contact details), the daily volume (only CVs going to clients, about 10–20 a day) and when it happens.
  **`CLAUDE.md` lists CV anonymization (SI-F5) as out of scope**, so it needs its own SPEC and a `CLAUDE.md` change
  before anyone builds it.
- **HR imports or merges a held fix** ([CL-8](../clinic/2026-12-05-clinic-change-log.md), from row 05; SPEC-05 KL-05-01,
  accepted Dec 5): a fixed row that matches the hidden exec candidate is held for HR, and the HR exec can only discard it.
  Give the HR exec an Import action for held fixes. **→ Backlog [B-01](../backlog/B-01.md)** (Dec 5).
- **CL-7 "Possibly the same person"** (Carbon Bank, task 1; stretch): dedupe matches only email or phone, so it misses
  candidates who use a different contact per board. Flag likely duplicates for the recruiter; never auto-merge on name.
  Checked for the backlog on Dec 5: **larger than M**, so it stays a roadmap row. The board exports carry no employer
  history, and it needs a flag store, a decision UI and a change to the "never match on names" rule.
- **CL-4 Internal transfers** (Carbon Bank): our hand-off rejects existing-employee IDs. Confidential internal hiring
  plus a worker-ID transfer event.
- **CL-5 Offline access and trust in review** (Carbon Bank, task 1; partly covered: the import finishes after logout).
  The trust part needs AI work, which is out of scope.
- **CL-3 Offer revisions** (Carbon Bank, CB-F8): hypothesis that in-band revisions are pre-approved. Approval workflows
  are out of scope.
- **CL-1 Auto-scheduling without confirmation** (Carbon Bank, CB-F6): out of slice.
- **CL-2 Scorecards on mobile** (Carbon Bank, CB-F7): interview branch managers before designing anything.
- **Waiting on a decision-maker, not on us:** CL-10 whether a contact holds a candidate (Silico leadership; the database
  can enforce whichever rule they choose) · CL-12 stage visibility vs client confidentiality (Silico leadership; keep
  "another pod" with no stage) · CL-9 the 4-hour shortlist target (a leadership KPI) · restoring other pods' submittals
  after a placement is cancelled (SPEC-03 edge case, *later*; it depends on CL-10's rule).
- **Logged, not pursued:** CL-16 shared feedback on rejected candidates (low business impact).
- **No change needed (validations):** CL-6 (flow #2), CL-11 (flow #3; open: who enters roll-offs into the Bench ERP),
  CL-13 (show a contact straight away).

From the SPECs (checked Dec 5; larger than a backlog item):
- **Soft locks and interview holds** (SPEC-03 edge case, *later*): the full SI-F6 state machine.

Carried from ROADMAP-01:
- **`--reset-hires` for Silico.** **→ Backlog [B-06](../backlog/B-06.md)** (Dec 5).
- Out of scope per `CLAUDE.md`: AI scoring and citations, guest review links and portal, approval workflows, the three
  out-of-scope API paths, real PDF parsing, real auth, pgvector, hosting.
