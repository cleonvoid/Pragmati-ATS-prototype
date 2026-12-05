-- 011: row 05, edit and import a needs-review row (SPEC-05 Data). Runs as pragmati_owner.
--
-- No backfill: every new column is nullable or has a default, and the new table starts empty. So the rule about lifting
-- FORCE row level security around a backfill (CLAUDE.md Rules) doesn't apply here.
--
-- "worker-system" in a policy means:  app.role = 'system' AND current_user = 'pragmati_worker' (as in 003).

-- import_rows: two new statuses and the fix columns -------------------------------------------------------------------

-- fix_queued:          the recruiter submitted a fix; the worker hasn't run it yet
-- imported_after_edit: the worker imported the fixed row (created or merged; see fix_outcome)
alter table import_rows drop constraint import_rows_status_check;
alter table import_rows add constraint import_rows_status_check
    check (status in ('imported', 'merged', 'needs_review', 'discarded', 'fix_queued', 'imported_after_edit'));

alter table import_rows add column edited        jsonb;            -- the board-shaped row after the edit (PII, like raw)
alter table import_rows add column edited_at     timestamptz;
alter table import_rows add column fix_round     int not null default 0;  -- +1 per submit; part of the outbox key
alter table import_rows add column fixed_by_role text;             -- decides what counts as a restricted match
alter table import_rows add column fix_outcome   text check (fix_outcome in ('created', 'merged'));

-- Only the pod that uploaded a job may change its rows (FR-05-03, FR-05-13: fix and Discard). RESTRICTIVE: it is ANDed
-- with tenant_and_restricted, and only for the web app's role and only for UPDATE. Postgres also applies UPDATE policies
-- to `select … for update`, so another pod's lock finds no row. The worker (pragmati_worker) isn't under it, and reading
-- is unchanged. The tenant clause is repeated so the policy stands on its own (the tenant-guard test looks for it).
create policy uploading_pod_updates on import_rows
    as restrictive
    for update
    to pragmati_app
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and exists (
            select 1 from import_jobs j
             where j.id = job_id
               and j.uploaded_by_pod = nullif(current_setting('app.pod_id', true), '')
        )
    );

-- import_row_status: what a fixed row's poll reads (FR-05-08) ---------------------------------------------------------
-- Pod-private. No personal data, no reason detail and no candidate id: just where the fix is.
create table import_row_status (
    row_id     uuid primary key references import_rows (id) on delete cascade,
    tenant_id  text not null references tenants (id),
    pod_id     text not null,
    job_id     uuid not null references import_jobs (id) on delete cascade,
    status     text not null check (status in ('fix_queued', 'imported_after_edit', 'still_needs_review', 'held_for_hr')),
    updated_at timestamptz not null default now(),
    constraint import_row_status_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id)
);
create index import_row_status_job on import_row_status (job_id);  -- "Fixed later: N (M held for HR review)"

alter table import_row_status enable row level security;
alter table import_row_status force  row level security;
create policy tenant_and_pod on import_row_status
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and (
            pod_id = nullif(current_setting('app.pod_id', true), '')
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
    )
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and (
            pod_id = nullif(current_setting('app.pod_id', true), '')
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
    );

-- The web app and the worker only. Nothing for pragmati_integration or sim_role.
grant select, insert, update on import_row_status to pragmati_app, pragmati_worker;
