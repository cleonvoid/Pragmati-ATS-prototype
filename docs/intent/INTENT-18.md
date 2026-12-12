# INTENT-18: Cross-pod soft lock (double-pitch warning)

**Status:** Approved (Dec 12, Hoang; fast lane, with SPEC-18)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 18 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** SI-F6 (multi-pod collisions; the soft part of "soft locks" parked since ROADMAP-02) · builds on rows 01 (shared pool, Log contact), 03 (placement hard lock), 06 (withdrawn submittals), 09 (shortlists), 17 (pipeline status)
**Size & mode:** Feature, **fast lane** (Hoang, Dec 12: INTENT + SPEC in one STOP; PLAN and PROOF keep their own). It touches access (a server-side refusal), stored free text (a reason) and an event, so **Opus** for every card except pages/copy. **Branch:** `feat/18-soft-lock` from `full-app`.

## Problem
- **PRB-18-01 (silent double-pitch):** At Silico (18 client pods; 3 seeded), a pod can Log contact or shortlist an engineer another pod has already submitted to its client. Today the only sign is a passive amber note ("contacted this week by another pod") or "active in N other pods". Nothing stops or slows the second pitch, so the same engineer can be pitched to two clients at once, and both clients find out when one of them places. The hard lock (row 03) only acts once someone is **placed**, which is too late.
- **PRB-18-02 (status hides it):** Row 17's pipeline status shows "In pool" for an engineer who is submitted in another pod, so the pod that is about to pitch sees nothing unusual in the list.
- **PRB-18-03 (no measure):** `/impact` can't say how often pods were warned or blocked, so the value of the lock isn't visible.

## Who it's for
A Silico pod recruiter, at the moment they press **Log contact** or **Add to shortlist** on an engineer whose active submittal belongs to another pod. Secondarily the delivery lead and the client: fewer double pitches.

## Outcome
- **OUT-18-01 (← PRB-18-01):** A second pod can still pitch, but only on purpose: the server refuses the action until the recruiter acknowledges the warning and gives a reason (≥ 20 characters). The reason stays in the recruiter's own pod.
- **OUT-18-02 (← PRB-18-02):** Pool and candidate pages read "Submitted in another pod" instead of "In pool" when that is true.
- **OUT-18-03 (← PRB-18-03):** `/impact` shows double-pitch warnings next to double-pitches blocked (the placement 409s).

## What "better" looks like
- No Log contact or shortlist add on a collided engineer happens without an acknowledgement and a reason: 0, enforced by the server, not just the page.
- The other pod stays anonymous everywhere: its name or id is in no page, fragment, event or console line a pod sees (0 hits in the tests).
- The placement hard lock is unchanged (a placed engineer: 409 as today, acknowledgement or not).

## Out
- **Showing which pod or client.** The other pod stays anonymous (**client confidentiality:** a pod must not learn which client another pod is pitching to). Recorded as a known limit in SPEC-18, by design.
- Blocking the second pitch outright, approval by a delivery lead, or notifying the other pod (later; needs Silico's process owner).
- The full SI-F6 state machine (interview holds, expiry of a submittal): still parked.
- Carbon Bank: one pod (`cb-ta`), so it never meets another pod's submittal; nothing changes there.
- Visual restyle (row 19).
