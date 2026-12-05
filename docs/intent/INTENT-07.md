# INTENT-07: Impact panel, the figures read from stored events

**Status:** Approved  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 07 (ROADMAP-02, added Dec 6 by Hoang; fast lane; **time-box: cut at 12:00 ICT Sun Dec 6**, through PROOF and merged (moved
from 08:00 by Hoang). If not merged by then, log "designed, not shipped" and stop) · **Serves:** Artifact 12 (telemetry → Impact Statement), flows #1–#3

## Problem
- PRB-07-01: The Impact Statement's numbers (merge rate, held hand-offs, roll-off and webhook latency, PII leaks) live
  only in proof logs and terminal output. A reviewer can't see them come from the product's own `events`, and nothing
  shows the figures for the tenant they are signed in as.

## Who it's for
Hoang and the course reviewers, at submission, signed in as any persona. Also a recruiter or HR exec who wants to see
what the tool has done for their tenant so far.

## Outcome
- OUT-07-01 (← PRB-07-01): One read-only page, `/impact`, shows each Impact Statement figure for the viewer's tenant,
  computed when the page is read from `events` only (or labelled as a figure measured in a named proof script), and
  says "no events yet" instead of showing a 0 that means nothing.

## What "better" looks like
Every figure on the page equals a direct SQL count over `events` (checked by `proof_07.sh`). The PII tile reads 0.
A figure that isn't computed from `events` is labelled with the proof script that measured it.

## Out
- No new table, migration, event, write route or background job. The page stores nothing.
- No per-pod breakdown and no pod names. Figures are tenant totals (events are tenant-scoped in the DB).
- No charts, no export, no date filter. No scan of logs or the outbox: the proof scripts already do that, and the page says so.
- No change to `base.html` beyond one nav link.
