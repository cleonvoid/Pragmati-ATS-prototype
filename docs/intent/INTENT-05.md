# INTENT-05: Edit and import a needs-review row

**Status:** Approved  <!-- Draft → Approved → Building (C-05-00X) → Proof → Done -->
**Roadmap row:** 05 (ROADMAP-02) · **Serves:** CB-F3 · build-plan Flow #1 · clinic task 1 · clinic change log CL-8
**Mode:** fast lane (INTENT + SPEC in one STOP)

## Problem
- PRB-05-01 (Carbon Bank, CB-F3, CL-8 at 01:17): when an export row is missing details, the recruiter calls the
  candidate, or copies the details from the CV, and fills the row in by hand. In row 01 the only ways forward are
  Discard, or correcting the board file and uploading the whole thing again. Neither fits what the recruiter does: the
  fix lives in a phone call, not in the file, and a re-upload re-reads every row to recover a single one. So the row
  is discarded or kept in Excel. Excel is the habit the import is meant to replace (CL-5).

## Who it's for
- **Carbon Bank recruiter** in clinic task 1 ("get these in and tell me how many are new"). After the TopDev upload the
  job page shows one row with no name and no contact. They call the candidate and want to finish the row on that page.
- The same applies to any pod that uploads a board export, Silico's pods included. Only the uploading pod can fix its
  own rows.

## Outcome
- OUT-05-01 (← PRB-05-01): the uploading pod fixes a needs-review row on the job page. The fixed row goes through
  exactly the same dedupe as the import, so a fixed row never creates a duplicate person. The original row stays
  as the audit record.
- OUT-05-02 (← PRB-05-01): fixing a row never opens a way around the access rules row 01 closed:
  - A match with a candidate the recruiter can't see (`exec_band_L9`) still goes only to HR.
  - Other pods learn nothing about the row.
  - The typed details stay out of URLs, logs and events.

## What "better" looks like
- TopDev's review row is fixed in under a minute, on the job page, with no re-upload. The page shows that row as
  imported, with a link to the candidate, and "Fixed later: 1".
- When a fixed row's phone belongs to someone already in the pool, it merges into that person. The candidate count does
  not go up.
- When a fixed row carries the L9 candidate's phone, the recruiter sees only "Held for HR review". No candidate is
  created and nothing changes on the L9 record.
- The job's original counts (new, merged, to review) never change. They are the record of what the board file held.

## Out
- Fixing a `restricted_match` row. It stays HR-only, and nobody gets an Edit action on it, not even the HR exec.
- Fixing rows in a job another pod uploaded.
- Editing an imported candidate's profile. That is a different feature, and not on the roadmap.
- Name matching or "possibly the same person" (CL-7, parked). Dedupe stays email or phone only.
- Recording consent from the phone call. Consent is never invented: `consent_source` stays `board_export_unverified`.
- Editing the CV text, the board's id or the years of experience. They are shown and carried over from the raw row unchanged.
