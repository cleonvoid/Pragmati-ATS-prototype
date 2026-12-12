-- 034: FIX-08 follow-up (docs/fix/FIX-08.md). Runs as pragmati_owner.
--
-- Erasure's import_in_progress check ignores a job still `running` IMPORT_STALE_MINUTES (15) after it started
-- (app/core/erasure.py): the eraser reads started_at too (032 gave it status).
grant select (started_at) on import_jobs to pragmati_eraser;
