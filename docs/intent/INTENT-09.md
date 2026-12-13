# INTENT-09: Guest review links

**Status:** Approved (Dec 7, Hoang; his answers to SPEC-09's Q1–Q4 are reflected below and in SPEC-09's change log)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 09 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** CB-F5 (Hiring Manager and Risk Committee
shortlist review), SI-F7 (external client shortlist review) · ADR-2026-002 (guest review links and
`POST /v1/shortlists/{id}/approve` move into scope on `full-app`) · needs row 08 (`mask()`, done Dec 7)
**Mode:** fast lane, Opus (guest auth: tokens, expiry, scope). INTENT and SPEC ([SPEC-09](../spec/SPEC-09.md)) in one STOP.
**Branch:** `feat/09-guest-links` off `full-app`.

## Problem
- **PRB-09-01 (Carbon Bank, CB-F5):** the recruiter's share link sits behind a paid `hcm_employees` seat (ADR-2022-014),
  so branch managers and the Operational Risk Committee hit HTTP 403 (71% of committee clicks fail). The workaround is an
  Excel shortlist plus 5–10 **unredacted PDFs (CCCD, phone, salary)** over Outlook: Decree 13 exposure across dozens of
  inboxes, no revocation, no version control. Review takes **7 days** (target 3).
- **PRB-09-02 (Silico, SI-F7):** a pod lead shares 5–8 anonymised CVs with a US/EU client who has no seat (HTTP 403), so the
  files go out by email, Slack Connect or Drive across 18 client channels: **4–8 h** of packet handling per shortlist, a real
  risk of dropping one pod's packet or a raw CV into another pod's channel (NDA/GDPR breach), and copies that can never be
  revoked.
- **PRB-09-03 (both):** reviewer decisions come back as scattered replies ("OK #1, #3") that a recruiter stitches into Excel;
  rejection reasons are never logged, and the ATS can't see the review stage.

## Who it's for
- **The sharer:** a Carbon Bank recruiter (or HR exec) with a vetted shortlist for branch and risk review; a Silico pod
  recruiter with finalists for one client.
- **The guest reviewer:** a branch manager or Risk Committee member at Carbon Bank, or a client hiring manager for a Silico
  pod. No account, no seat, often on a locked-down or foreign network. The moment: they get a link and need to read the
  candidates and say yes or no.

## Outcome
- **OUT-09-01 (← PRB-09-01, PRB-09-02):** a sharer creates a link for one reviewer (a committee gets one link per member)
  that opens **only** that shortlist's masked CVs (row 08's `mask(purpose="guest")`), with no account. The link expires on
  its own (24 h or 72 h; 72 h by default, as the case proposes) and can be revoked at once. A link can't reach any other shortlist, pod, tenant, the pool or a raw CV.
- **OUT-09-02 (← PRB-09-03):** the reviewer approves or rejects each candidate in the page, with a reason from a fixed
  list and an optional comment (≤ 500 characters); they may change their mind while the link is valid (the latest
  counts, every decision is kept). Only the sharer's pod sees the decisions and comments.
- **OUT-09-03 (← all):** every link created, opened, refused or revoked, every CV view and every decision is an event (ids,
  codes and counts only), so the review stage is visible and auditable.

## What "better" looks like
- A valid link opens for a guest with **0 HTTP 403** and no account; nothing leaves the ATS as a file.
- **0 raw CV text** reachable through any guest route: the route-classification test and a crawl with a guest cookie prove it.
- Revoking a link refuses its next request (no grace period); an expired link is refused by the database's clock.
- The link itself never appears in a log, an event or an error page, and guest pages are never cached or sent as a referrer.
- Decisions are recorded per candidate with a reason code; the "5.5 h → 15 min" claim of SI-F5/F7 ends here: proof_09 reports
  the time from shortlist created to link created in the scripted run (a machine figure; the human figure stays projected
  until a pilot).

## Out
- **Approval workflow and pipeline effects:** a guest decision is recorded and shown; it does not move a submittal, open a
  requisition or start an offer (rows 10–12). `ApprovalPort` stays `AutoApprove`.
- **Interview slot picking through the link** (row 11), **guest scorecards** beyond approve/reject with a reason (row 11).
- **The guest apply portal and `POST /v1/applications`** (still out of scope, ADR-2026-002).
- **Sending the link** (email, Slack): the sharer copies it. No mail service is added.
- **Real auth for guests** (accounts, SSO, MFA, one-time codes): out of scope; the link is the credential.
- **Per-IP rate limiting and hosting concerns** (proxies, TLS): no hosting in scope; the limit here is per link.
- **Real PDF export** of the masked CV.
