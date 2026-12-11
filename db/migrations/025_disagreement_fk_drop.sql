-- 025: drop the redundant candidate_id FK on screening_disagreements (row 17 deadlock fix).
--
-- PostgreSQL takes FOR KEY SHARE locks on referenced parent rows in constraint creation order during INSERT:
-- result_id -> screening_results (rank 8) before candidate_id -> candidates (rank 5), which reverses
-- erasure's candidates (rank 5) -> screening_results (rank 8) lock order and can deadlock.
--
-- result_id already binds the disagreement to screening_results (which carries candidate_id and cascades on delete),
-- and the tenant_pod_and_candidate RLS policy still checks candidates visibility on SELECT and INSERT.

alter table screening_disagreements drop constraint screening_disagreements_candidate_id_fkey;
