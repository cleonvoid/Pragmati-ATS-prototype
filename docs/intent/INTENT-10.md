# INTENT-10: Requisition approval (Carbon Bank matrix) and standalone seat requests (Silico)

**Status:** Approved (Dec 7, Hoang; answers in SPEC-10)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 10 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** CB-F1 (headcount request and dual matrix
requisition approval), SI-F1 (foreign client demand intake and standalone requisition creation) · ADR-2026-002 (approval
workflows move into scope on `full-app`) · backlog B-02 (first card) · needs row 03 (`POST /v1/erp/events`, the
integration role)
**Mode:** fast lane, Opus (inbound integration, a 500 ms path, access by role, an append-only audit table). INTENT and
SPEC ([SPEC-10](../spec/SPEC-10.md)) in one STOP. **Branch:** `feat/10-approvals` off `full-app`.

## Problem
- **PRB-10-01 (Carbon Bank, CB-F1):** a requisition needs the branch manager **and** HQ / the Risk Committee, but
  TalentFlow's single `reporting_manager_id` (ADR-2022-014) can only route one approver in a line. **61.8%** of
  multi-approver requisitions are abandoned mid-session; **64%** are tracked in `Carbon_Matrix_v14.xlsm` and Outlook
  instead, then sit in a Friday staging tab. Requisition approval takes **10 days** (target 2), the ATS shows "Draft" for
  weeks, and there is **no immutable timestamp** for SBV's 7-year audit.
- **PRB-10-02 (Silico, SI-F1):** a client opens a seat in the Bench ERP, but the standalone API call fails **100%** of the
  time (HTTP 422 on NOT NULL HCM keys Silico doesn't have). AMs injected **1,900 dummy HCM rows** (45 h/month) and pods
  copy job descriptions into Trello, Notion and Excel. Intake takes **3.5 h** (target 15 min).
- **PRB-10-03 (both, B-02):** `POST /v1/erp/events` has proved its < 500 ms reply only for events sent one after another.
  A second event kind is about to share it.

## Who it's for
- **Carbon Bank:** the recruiter (or HR exec) who raises a requisition for a branch; the **branch manager** and the
  **HQ / Risk approver**, who each decide on it in parallel. The moment: a branch needs a backfill or growth hire.
- **Silico:** the pod recruiter, who needs the client's new seat to appear as an open requisition in their pod without
  re-keying; the Bench ERP, which sends it. The moment: a client opens a seat in the ERP.

## Outcome
- **OUT-10-01 (← PRB-10-01):** a Carbon Bank requisition opens **only after both** the branch and the HQ/Risk approvals,
  given **in either order**. Either rejection closes it. Every decision is kept with the database's timestamp and can
  never be edited or deleted, not even by the table owner.
- **OUT-10-02 (← PRB-10-02):** one signed `seat.opened` event from the Bench ERP creates **exactly one** open requisition in
  that pod, with no HCM keys. The reply is `202` at once and the worker does the rest; a repeat of the event or of the seat
  creates nothing more.
- **OUT-10-03 (← PRB-10-03):** 50 signed events sent at the same moment all get `202` in under 500 ms (p95 reported), and
  each is processed exactly once.
- **OUT-10-04 (← all):** the approval step is an `ApprovalPort` adapter per tenant (Carbon Bank: parallel matrix; Silico: the
  client's own ERP is the approval), with no branching in `app/core/`.

## What "better" looks like
- CB-F1: the approval wait is the approvers' time only. The ATS shows each step's state live (no Friday buffer), and
  `proof_10` reports the time from created to open in the scripted run (machine time; the 10 d → 2 d figure stays
  projected until a pilot).
- SI-F1: 0 dummy HCM rows; seat → open requisition in under 1 s in the scripted run (`requisition_opened` latency), and
  the 422 is gone because requisitions need no HCM keys.
- Burst: p95 of the 202 for 50 concurrent events, reported by `proof_10`.

## Out
- **Offer approval and dual sign-off** (row 12; CLAUDE.md's ports table: "recruiter, then the client approves"). Hires keep
  today's flow: the hires core still calls `ApprovalPort.is_approved` and both adapters still answer yes for hires.
- **Linking hires or submittals to a requisition**, headcount consumption and requisition close-out (row 12 or later).
- **Posting a requisition to job boards** (row 13).
- **The PeopleCore budget-slot check** (CB-F1 n2): Carbon Bank's `HcmDirectoryPort` checks the branch code only, as for
  hires. A budget check is a later card if Hoang wants it.
- **Hash-chained audit records** (the handout's "SBV hash-chained" wording): append-only with the DB clock is built; a hash
  chain is backlog B-36 (SPEC-10 Q3).
- **Escalation, reminders, delegation, SLA timers, more than two steps, conditional routing by amount.**
- **Silico requisitions created in the UI**: SI-F1's seats come from the Bench ERP only.
- **Real approver accounts or SSO**: approvers are picker personas, like everyone else; their requests run as their own
  DB role, `pragmati_approver` (SPEC-10, Q1).
