-- 035: FIX-09 (docs/fix/FIX-09.md, item 3). Runs as pragmati_owner.
--
-- An erasure that goes ahead past an import still `running` 15 minutes after it started (a worker that died) cancels that
-- job in the same transaction: a worker coming back would otherwise read the file and create the erased person again.
-- The job ends `cancelled` (error_code cancelled_by_erasure, file dropped); the worker runs only queued or running jobs.
alter table import_jobs drop constraint import_jobs_status_check;
alter table import_jobs add constraint import_jobs_status_check
    check (status in ('queued', 'running', 'done', 'failed', 'cancelled'));
-- The eraser locks those jobs (FOR UPDATE needs an update grant) and writes the four columns of the cancel.
-- import_jobs' tenant_only policy already covers every role.
grant update (status, error_code, file_bytes, finished_at) on import_jobs to pragmati_eraser;
