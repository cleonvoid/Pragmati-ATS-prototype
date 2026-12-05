# Clinic change log — Saturday 2026-12-05 (Artifact 11)

Source: the FDE course check-in transcript of 2026-12-05 (Ken played the recruiter power users). Times are transcript offsets.

| # | Time | Who | Task | What they said or did | Our decision | Change made | Shipped by Sunday? |
|---|---|---|---|---|---|---|---|
| 1 | 00:03–00:09 | Ken, as Carbon Bank recruiter | Scheduling (CB-F6) | Auto-scheduling reads directors' Outlook and books slots without asking them; about 20% of senior interviews get cancelled | The hidden problem: the system skipped the confirmation step recruiters do by hand. Out of slice; logged for the roadmap | — | No |
| 2 | 00:11–00:18 | Ken, as Carbon Bank recruiter | Scorecards (CB-F7) | Managers reply on Outlook from their phones; the scorecard needs a desktop and Citrix. Ken: the 5 PM deadline comes from the recruiter wanting same-day results, not from managers | The recruiter's reason isn't the managers' reason. Interview branch managers before designing anything | — | No |
| 3 | 00:19–00:28 | Carbon Bank recruiter | Offers (CB-F8) | Every salary revision means edit, manager logs in to approve, export, send: 4 steps. In Word only a verbal OK from the direct manager is needed; in-range offers need only the direct manager | Root cause: approval per revision, not editing. Hypothesis: in-band revisions pre-approved. Out of slice | — | No |
| 4 | 00:29–00:35 | Carbon Bank recruiter | Internal transfers | Employees tell their current manager only after the new role is confirmed; transfers run on email, Teams and Zalo. Ken: "we can't support it" is the wrong answer; it's doable with confidential internal hiring plus a worker-ID transfer | Gap in our hand-off (it rejects existing-employee IDs). Parked: confidential tier plus a transfer event | — | No |
| 5 | 01:07 | Carbon Bank recruiter | Task 1 | Uses Excel because it works offline with no Citrix login or session limit, and because AI CV review isn't reliable, so manual review notes live in Excel | The Excel habit is about access and trust, not missing columns. Our import finishes after logout; trust needs AI work (out of slice) | — | Partly covered |
| 6 | 01:09 | Carbon Bank recruiter | Task 2 | A missed payroll cut-off is very common: escalate to the HR manager, tell the candidate, accounting pays it as an allowance or bonus, then fix the data for audit, which carries legal risk | Strong validation of flow #2. The mentor also cited a large real underpayment case; verify it before quoting | — | n/a |
| 7 | 01:13 | Carbon Bank recruiter | Task 1, duplicates | Spots duplicates by same name and same employment history; some candidates use a different phone or email per job site; calls the candidate to verify; no SOP for two different CVs | Our dedupe matches only email or phone, so it misses these. Don't auto-merge on name; flag "possibly the same person" for the recruiter to decide | — | Stretch |
| 8 | 01:17 | Carbon Bank recruiter | Task 1, review rows | For a row missing details, calls the candidate and fills it in by hand, or copies it from the CV | Validates the parked inline edit of needs-review rows | Edit a needs-review row and import it through the same dedupe | shipped as row 05 (revision 1) |
| 9 | 01:17 | Silico recruiter | 4-hour shortlist | The 4-hour target comes from leadership; recruiters think it's unrealistic, worse since the ChatGPT ban; the team is unhappy | A leadership KPI, not a user need. Check with leadership what it's based on | — | No |
| 10 | 00:36–00:46 | Silico recruiter, and Ken | Shared pool | Feels candidates get "stolen"; candidates are confused; a double acceptance means one client is rejected; today "first offer wins". Ken: the recruiter's interest isn't Silico's; ask the HR manager for the rule | Whether a contact holds a candidate is Silico leadership's decision. The database can enforce whichever rule they choose | — | No (escalate) |
| 11 | 01:19 | Silico recruiter | Roll-off (SI-F2) | Learns of roll-offs 1–2 days ahead at best; clients tell sales or accounting, not recruiters; sometimes the engineer says | Validates flow #3: the ERP side knows first. Open: who enters roll-offs into the Bench ERP | — | n/a |
| 12 | 01:22 | Silico recruiter | Contacted flag | Needs the candidate's stage (interviewed? offer?); other recruiters refuse, saying it's confidential until the client confirms | Stage visibility versus client confidentiality is for Silico leadership. Keep "another pod" with no stage for now | — | No |
| 13 | 01:23 | Silico recruiter | Contact vs submittal | Used to tell the other recruiter before messaging, as a courtesy via #talent-sos; now can't tell when others reach out | Supports showing a contact straight away (current design). Keep it | — | n/a |
| 14 | 00:47–00:53 | Silico recruiter | Blind CV | Converts PDF to Doc and back by hand; removes name, phone, GitHub and contact details; Silico decides, so clients can't contact candidates directly; a leak triggers a client process and discipline. Ken: also ask volume and timing (only CVs going to clients, about 10–20 a day) | Top roadmap candidate. Spec inputs: fields to remove, daily volume, when it happens | — | No (ROADMAP-02 parked, first) |
| 15 | 00:54–00:57 | Silico pod lead | Finalist lost | Wants to see whether the candidate interviewed elsewhere or accepted, or to be blocked from booking | The placement lock covers acceptance. Gap: a pod finds out only when it looks | Show the affected pod "N of your submittals were withdrawn" where it looks first | shipped as row 06 (revision 2) |
| 16 | 00:58–01:02 | Silico recruiter, and Ken | Shared feedback | Strong feedback on rejected candidates dies in Slack. Ken: a personal request with low business impact; out of scope, acknowledge and move on | Not pursued; logged | — | No |

**Sunday changes (ship by 23:59):** row 8 (edit and import a needs-review row) and row 15 (show a pod its withdrawn submittals). Both have direct evidence, are small, and contradict no stakeholder. Everything else is logged for ROADMAP-02 or escalated to a decision-maker.

**Mentor rules from the session**

- Never commit to power users. At most: "we'll investigate and get back to you." Commitments are for decision-makers.
- Never say "we can't support this". It's too strong; say you'll note it and investigate.
- Power users are unreliable narrators. They describe their own steps, not the system behind them, so dig for the hidden cause.
- When a user's interest differs from the organisation's (who owns a candidate), take the question to the person who decides.
- Ask for non-functional numbers: "how fast is acceptable: 5 minutes, 10?"
- Ask What and How first; avoid Why until there's trust; avoid yes/no.
- Not every problem needs solving. Estimate the impact, and if it's small, acknowledge it and move on politely.
- In a validation session, give goals ("upload today's candidates"), not clicks, then watch.
