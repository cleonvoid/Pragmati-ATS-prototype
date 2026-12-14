# INTENT-23: The database refuses new rows on an erased candidate

**Status:** Parked (Phase 2 draft, not approved; Hoang Dec 14: freeze day, 12 triggers on every write path too risky today)
**Roadmap row:** 23 ([ROADMAP-03](../roadmap/ROADMAP-03.md)), pulled from backlog [B-81](../backlog/B-81.md) · **Serves:** SPEC-14 (erasure) · CLAUDE.md "isolation is enforced in the database, not in app code"
**Size & mode:** Feature (personal data + migration + locks), **fast lane** (INTENT + SPEC in one STOP; PLAN and PROOF keep their own). **Opus** throughout. **Branch:** `feat/23-erased-candidate-guard` from `full-app`. 

## Problem
- PRB-23-01: Erasure keeps the candidate row as a tombstone (`erased_at`) and deletes the child rows. A write that names the candidate and runs while the erasure commits waits only on the foreign-key check, and that check passes on the tombstone (FK checks ignore RLS). The row is then kept on an erased person. FIX-14 closed this in app code for notes and screening runs only; shortlist items, offers, interviews, submittal acknowledgements, screening advances and disagreements (and any future path) still have the window. A free-text child (an acknowledgement reason) can hold personal data.

## Who it's for
Hoang and the graders, who rely on "an erased person leaves nothing behind" (SPEC-14), and a person who asked to be erased. The moment: a recruiter acts on a candidate in the same instant an erasure or the retention sweep erases them.

## Outcome
- OUT-23-01 (← PRB-23-01): No row that names an erased candidate can be created or re-pointed at one, by any path, because the database refuses it, not because each path remembers to lock.

## What "better" looks like
One race test per child table that waits on a real erasure (`pg_blocking_pids`) and ends with zero rows on the erased candidate; the request that lost the race gets "not found", never a 500; lock order, erasure and the full suite unchanged.

## Out
- Removing FIX-14's app-level locks (they stay; the guard is a second layer).
- Child rows of child rows (`shortlist_decisions`, interview slots, scorecards): their parent row is deleted by the erasure, so their own FK already fails.
- `scoring_cache` (a cache with no FK to candidates; the worker's write is covered by `screening_results`) and `events` (ids only, append-only).
