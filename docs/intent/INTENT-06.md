# INTENT-06: Show a pod its withdrawn submittals

**Status:** Approved  <!-- Draft → Approved → Building (C-06-00X) → Proof → Done -->
**Roadmap row:** 06 (ROADMAP-02) · **Serves:** SI-F6 · build-plan Flow #3 (multi-pod lock) · clinic change log CL-15
**Mode:** fast lane (INTENT + SPEC in one STOP)

## Problem
- PRB-06-01 (Silico, SI-F6, CL-15 at 00:54–00:57): when another pod places an engineer, row 03 withdraws every other
  pod's active submittal for them in the same transaction. That stops the double placement. But the pod whose
  submittal was withdrawn hears about it only if it opens that engineer's profile. A pod lead said they find out a
  finalist was lost only when they look. Meanwhile they keep the client loop going (interviews, a VP final round) for
  someone who is gone. The handout puts that at 2–5 days of wasted client loops (SI-F6).

## Who it's for
- **A Silico pod lead or recruiter** opening the Pool, where they start their working day and clinic task 3 begins.
  This is the pod whose submittal another pod's placement withdrew.
- Carbon Bank's hires never place a candidate (`placement_locks_candidate` is `False`), so it never has a withdrawn
  submittal. The same page shows it nothing.

## Outcome
- OUT-06-01 (← PRB-06-01): when a pod opens the Pool, it sees how many of its submittals were withdrawn recently. One
  click shows every withdrawn submittal with the time it was withdrawn, so it can stop that client loop.
- OUT-06-02 (← PRB-06-01): the notice never names the pod that placed the engineer. It uses "another pod", following
  the rule decided Dec 4. A pod sees only its own withdrawals.

## What "better" looks like
- Pod A places the collision engineer. Pod B opens the Pool and sees "1 of your pod's submittals were withdrawn in the
  last 14 days → view" without opening any profile. "view" lists the engineer, newest first, with the date and time.
- Pod A and Pod C, and Carbon Bank, see no banner for that placement.

## Out (decided by Hoang, Dec 6)
- Live updates: no polling and no side panel. The banner is rendered when the Pool page loads. → backlog B-09.
- Seen or dismiss state: no write route and no new column. The banner counts the last 14 days, and the list keeps
  everything. → backlog B-10.
- A role or job column. Submittals store no role, and showing one would need a migration.
- Any new migration. If the query had needed one, the build would have stopped first.
- Restoring a withdrawn submittal after the placement is cancelled (ROADMAP-02 *Parked*; waits on CL-10).
- Showing the other pod's stage (interviewed, offer). That waits on CL-12, Silico leadership's decision.
