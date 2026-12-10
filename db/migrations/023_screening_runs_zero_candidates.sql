-- FIX-05 (1): erasing the only candidate of a screening run leaves the run with 0 candidates and an empty list
-- (app/core/erasure.py); the old check (1–150) made that erasure fail. The list check (cardinality = candidates) still
-- holds at 0. A run is still never started with 0: plan_run refuses it (no_candidates, SPEC-15 FR-15-02).
alter table screening_runs drop constraint screening_runs_candidates_check;
alter table screening_runs add constraint screening_runs_candidates_check check (candidates between 0 and 150);
