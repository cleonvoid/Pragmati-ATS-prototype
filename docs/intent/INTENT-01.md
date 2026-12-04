# INTENT-01: Shared pool (import, dedupe, cross-pod search, pod-private notes)

**Status:** Approved  <!-- Draft → Approved → Building (C-01-00X) → Proof → Done -->
**Roadmap row:** 01 · **Serves:** CB-F3 + SI-F3 · build-plan Flow #1 · clinic tasks 1 and 3 (the search half)

## Problem
- PRB-01-01 (Carbon Bank, CB-F3): recruiters unzip board exports into local VDI folders and retype candidates into
  Excel. Uploading more than 25 CVs gives HTTP 504, so they upload in chunks of 10–15, and intake lags 2–4 days.
  Duplicates across ITviec, TopDev and LinkedIn are removed by eye.
- PRB-01-02 (Silico, SI-F3): a recruiter with an urgent client JD searches only their own pod's sheet (under 10% of the
  pool) and then broadcasts on Slack, waiting 4–16 h. The same engineer gets messaged by three recruiters in one week.
- PRB-01-03 (both): sharing the pool must not share confidential notes. Today notes and client budgets travel through
  Slack threads.

## Who it's for
- **Carbon Bank recruiter** with this morning's board exports (clinic task 1: "get these in and tell me how many are new").
- **Silico pod recruiter** with an urgent JD who needs an available engineer from any pod (clinic task 3, search half).

## Outcome
- OUT-01-01 (← PRB-01-01): one upload of a whole board export (ZIP or file) returns at once with a job ID. The rows
  land in one deduplicated pool the same day, with no Excel, and the recruiter sees how many were new, merged, or
  need review.
- OUT-01-02 (← PRB-01-02): one search covers every pod's candidates by skill, seniority and availability, and shows
  whether anyone was already contacted this week (your pod or another pod, never which one).
- OUT-01-03 (← PRB-01-03): the profile is shared, but each pod's notes stay visible only to that pod.

## What "better" looks like
- A 150-row export uploads in one request; the reply comes back in under 1.2 s with `202` and a `job_id`. No 504.
- The three fixture exports import into Carbon Bank as **42 new, 21 merged, 2 need review**, with no duplicate people,
  even for someone whose email changed between exports. Afterwards the **CB recruiter sees 57 candidates and the HR exec
  sees 58** (the extra one is the `exec_band_L9` candidate).
- Uploading the same file again creates nothing new.
- As Silico Pod B, one search for "Go · senior · available" answers in milliseconds across all 3 pods. (Before row 03's
  roll-off it finds no one. After it, it finds exactly the Senior Go engineer.)
- A recruiter about to message someone sees "contacted 2 days ago by Pod A".

## Out
- AI scoring, CV anonymization, real PDF parsing (parsers read our mock export shapes and their text CV field).
- Editing and importing a needs-review row inline: parked (ROADMAP-01). Row 01 shows the row and offers Discard.
- Roll-off events, placements, submittal withdrawal and collision blocking: row 03.
- Matching on names: never (CLAUDE.md Rules win over CB-F3's "email, phone and name matches").
- Merging into a record the uploader can't see: never. Such rows are held for HR review (`restricted_match`).
- Inventing consent: imports have no consent field, so consent is shown as not verified, not backfilled.
