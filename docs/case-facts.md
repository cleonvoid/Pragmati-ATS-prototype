# Case facts and seed data

Moved from CLAUDE.md on Dec 8 (chore/claude-md). These are facts from the handout and the seed's contents. Read them at INTENT and SPEC time. Don't change them.

## Domain facts (from the handout; don't change them)
- **Carbon Bank**: bank, 3,400 staff, 42 branches, locked-down Citrix VDI with a 15-minute idle timeout. Core HR system is **PeopleCore**, and payroll is **VN-PaySync**. Recruiters import ITviec, TopDev and LinkedIn exports by hand, and ITviec ZIP exports expire in 48 hours. Today, uploading more than 25 CVs gives HTTP 504.
- **CB-F9 today**: accepted hires are batched into `Carbon_Matrix_Hire_Tracker_v14.xlsm` and bulk-uploaded as CSV in the **Friday 14:00–17:30 ICT** window before the **VN-PaySync 48-hour monthly payroll lock**. Rows are rejected for a duplicate national ID or a bad branch code. Disrupting the lock window costs **2.0× SLA credits**.
- **Silico**: offshore engineering firm, 1,900 engineers, **18 client pods**, 180+ placements a quarter. Its availability system is the **Bench ERP** (Bench-Allocation ERP). Today a roll-off is only DM'd to the original pod, so 17 of 18 pods never see it. Placements are re-keyed into the ERP by hand (0.5–2 days). The target is a **signed outbound webhook under 500 ms**.

## Seed data (`python -m app.seed`; brief: "bilingual 4–9p CVs, duplicate board entries, bench roll-offs, exec_band_L9 & multi-pod fixtures")
- **Carbon Bank:**
  - About 60 candidates across 3 board exports in `fixtures/`: ITviec JSON, TopDev CSV and LinkedIn CSV. Field names are our own mock shapes, documented in the README.
  - About 10 people appear on more than one board, and 2 rows are malformed.
  - CV text is a bilingual VN/EN text field, 4–9 "pages" of plausible content. No real PDFs.
  - 3 accepted offers: one valid, one with a bad CCCD, and one that collides with the payroll lock.
  - One candidate has `confidentiality_tier = 'exec_band_L9'` and is visible only to role `hr_exec`. This proves the case's salary-band leak is closed.
- **Silico:**
  - 3 pods (out of 18 in the case) and about 40 engineers.
  - 5 engineers can be rolled off from the Bench ERP simulator, including one **Senior Go engineer** who is the answer to clinic task 3.
  - 1 engineer has active submittals in two pods (the collision case).
- **Both:** one confidential note per pod, with text like "CONFIDENTIAL Pod A: client budget 9k/mo".
- All names, phones, emails and IDs are fake. Make them obviously fake (e.g. `@example.vn`).
