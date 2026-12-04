# INTENT-03: Bench ERP both ways (roll-off in, signed placement webhook out, multi-pod withdraw)

**Status:** Approved  <!-- Draft → Approved → Building (C-03-00X) → Proof → Done -->
**Roadmap row:** 03 · **Serves:** SI-F2, SI-F9, SI-F6 (as-is + Hoang's to-be for SI-F9) · build-plan Flow #3 · clinic task 3
**Mode:** fast lane (INTENT + SPEC in one STOP)

## Problem
- PRB-03-01 (Silico, SI-F2, "Gap #1"): when an engineer rolls off a client engagement in the Bench ERP, nothing reaches the
  ATS. The Bench Manager DMs the original pod only, so **17 of 18 pods never see the engineer**. Those pods pay LinkedIn and
  ITviec to source skills that are already on Silico's payroll, and the engineer idles on the bench for **1–3 weeks**.
- PRB-03-02 (Silico, SI-F9): a client's confirmation lives in Slack or email. The pod lead then re-keys engineer ID, client pod
  and billable start date into the Bench ERP by hand: **0.5–2 days × 180+ placements a quarter**, with billing-date drift. The
  CTO's integration gate is a **signed webhook under 500 ms**, and Pragmati has none.
- PRB-03-03 (Silico, SI-F6 + SI-F9 n5): when one pod places an engineer, the other pods pitching the same person keep going
  until someone notices on Slack. That means late cancellations, a VP interview booked for someone already placed, and the
  emergency Slack call leaks which client is competing.

## Who it's for
- **Silico pod recruiter** (clinic task 3, reworded Dec 4: "A client needs a senior Go engineer starting next week. Find someone across all pods."). The rolled-off engineer should be the answer.
- **Silico pod lead / Bench Ops**, who records the client's confirmation and today re-keys it into the Bench ERP.
- **The other pods' recruiters**, who must stop pitching an engineer the moment another pod places them.

## Outcome
- OUT-03-01 (← PRB-03-01): a roll-off in the Bench ERP makes the engineer **available in every pod's search within seconds**,
  with their release date. No DM, no spreadsheet.
- OUT-03-02 (← PRB-03-02): recording the client's confirmation in the ATS sends the placement to the Bench ERP **by itself**,
  as an HMAC-signed webhook under 500 ms, exactly once. If the ERP fails, the webhook retries, then raises an alert. It is
  never lost silently.
- OUT-03-03 (← PRB-03-03): the same confirmation **withdraws the engineer from every other pod at once**, and blocks any pod
  from submitting them afterwards. The other pods learn "placed by another pod" and never learn which pod placed them.

## What "better" looks like
- Clinic task 3: as Pod B, search Go + senior + available → nothing. Roll off `ERP-ENG-111` in the Bench ERP simulator → the
  same search finds exactly that engineer, "Available from <release date>" (3 days ahead in the seed: roll-offs come with
  14–30 days' notice, SI-F2), within ~2 s.
- The collision engineer (`ERP-ENG-136`, active in Pod A and Pod B): Pod A records the placement → Pod B's submittal shows
  "withdrawn: placed by another pod". Pod B's "Log contact" is refused, and the console shows `submittal_collision_blocked`.
- The Bench ERP simulator's log shows the placement, signature valid, `latency_ms` < 500, one record however many retries.
- "Fail the next 3 calls" on → the placement is tried 3 times (≈0 s, 1 s, 3 s) → `dead` + `webhook_alert`, hire `failed`. Retry
  after the toggle runs out → delivered once.
- Manual ERP re-entries: zero. Pods notified by Slack: zero.

## Out
- Approval flows (recruiter, then the client): `ApprovalPort` stays `AutoApprove`. "Record placement" is the moment the
  client's yes is captured.
- Telling the other pods by message or e-mail: they see the withdrawal on the profile and in the console only.
- Restoring other pods' withdrawn submittals when a placement is cancelled: they stay withdrawn (SPEC edge cases, *later*).
- `--reset-hires` for Silico's placements and roll-offs: parked (ROADMAP-01). A full `--reset` restores Silico's demo state.
- Updated skills from the roll-off event: only availability and the release date change (*later*).
- Soft locks while pods are still pitching ("held for interview"): only the hard lock at placement (SI-F6 full state machine is
  *later*).
- 18 pods: the seed has 3. Real Bench ERP API shapes: the simulator's shapes are our own, documented in the README.
