# INTENT-02: Payroll-safe hand-off (accepted hire → PeopleCore, held during the payroll lock)

**Status:** Approved  <!-- Draft → Approved → Building (C-02-00X) → Proof → Done -->
**Roadmap row:** 02 · **Serves:** CB-F9 (as-is + Hoang's to-be) · build-plan Flow #2 · clinic task 2

## Problem
- PRB-02-01 (Carbon Bank, CB-F9): accepted hires sit in recruiter Excels all week. On Friday RecOps merges them into
  `Carbon_Matrix_Hire_Tracker_v14.xlsm` and bulk-uploads one CSV in the **14:00–17:30 ICT** window before the
  **VN-PaySync 48-hour payroll lock**. The burst times out (6,840 ms P99, 18.7% 504s), and a Pragmati AM spends ~90
  unbilled hours a month on Zoom scrubbing and force-pushing rows. Total lag: 4 days of wait, ~19 days end to end.
- PRB-02-02 (Carbon Bank, CB-F9): bad rows (a malformed or duplicate national ID, an unknown branch code) are found only
  at upload time, by PeopleCore's foreign-key rejections, when the recruiter has moved on and the cut-off is close.
- PRB-02-03 (Carbon Bank, CB-F9): nothing holds a hire while payroll is locked. A write that lands in the lock window
  disrupts it, which costs **2.0× SLA credits**, so people rush hires in before the lock or drop them.

## Who it's for
- **Carbon Bank recruiter** whose candidate has just accepted, any weekday, not only Friday.
- **Carbon Bank RecOps** (clinic task 2: "this candidate just accepted; show me where the hire is, and what happens if
  payroll is locked right now").

## Outcome
- OUT-02-01 (← PRB-02-01): an accepted hire goes to PeopleCore on its own, seconds after the recruiter confirms it, on any
  day. No Excel, no CSV, no Friday batch. The recruiter can see where the hire is at every step.
- OUT-02-02 (← PRB-02-02): national ID and branch code are checked the moment the recruiter confirms, while they can still
  fix them. A rejected hire comes back with a plain reason and never leaves the ATS.
- OUT-02-03 (← PRB-02-03): during the payroll lock, hires are **held**, not failed and not lost. They go out by
  themselves when the lock lifts, each exactly once.

## What "better" looks like
- The seeded valid hire: Confirm → `sent`, and visible in the PeopleCore simulator within ~5 s.
- The seeded hire with the 11-digit CCCD: Confirm → "rejected: national ID must be 12 digits". Nothing reaches the outbox
  or PeopleCore. The recruiter fixes it on the same screen, and it goes through.
- Lock on in the simulator → confirm the lock-demo hire → it shows **held (payroll lock)**. PeopleCore gets nothing and the
  retry count stays 0. Lock off → it goes out by itself within ~10 s, once.
- A new hire using the national ID of a held hire is rejected at once ("duplicate of a hire already waiting").
- Five clinic participants each run task 2 from their own row of `fixtures/clinic_task2_ids.md` (typo rejected → lock on →
  fixed and held → lock off → released). `--reset-hires` between them keeps task 1's imports.
- Rows in a Friday bulk CSV: zero. Lock breaches: zero.

## Out
- Approval workflows (CB-F1, CB-F8): `ApprovalPort` is the `AutoApprove` stub, so the core step "send only after approval"
  exists and always says yes.
- Bank and tax fields (named in the to-be n2): the seed has none. National ID and branch code only.
- A real VN-PaySync SFTP feed: the simulator shows the lock window and has a toggle. That is all of VN-PaySync here.
- Silico placements and the Bench ERP: row 03. In row 02 the Hires page is Carbon Bank only, chosen by config.
- Editing or cancelling a hire after it is `sent`: PeopleCore owns it then.
- Showing names in the PeopleCore simulator page: it shows hire refs and masked IDs only (see SPEC-02, Security).
