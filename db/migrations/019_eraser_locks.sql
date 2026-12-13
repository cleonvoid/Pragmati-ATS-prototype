-- 019: what erase() needs beyond 018 (SPEC-14 Data, changed at C-14-004, Hoang).
-- 1. Lock the guest links of the shortlists holding the candidate (rank 2), so a guest decision and an erasure queue up
--    on the link row instead of failing the decision's foreign key. FOR UPDATE needs an UPDATE grant on some column:
--    last_used_at, which erase() never writes (the same pattern as shortlists.updated_at in 012 and 018).
-- 2. Read each import row's board (import_jobs.board), to keep only that board's non-personal keys (FR-14-04).
-- 3. A fix_queued row it clears becomes discarded, so the worker never imports it, and its poll status row goes.

grant select (id, shortlist_id), update (last_used_at) on guest_links to pragmati_eraser;
create policy eraser_tenant on guest_links to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

grant select (id, board) on import_jobs to pragmati_eraser;  -- import_jobs' tenant_only policy already covers every role

grant update (status, discarded_at) on import_rows to pragmati_eraser;
grant select (row_id), delete on import_row_status to pragmati_eraser;
create policy eraser_tenant on import_row_status to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
