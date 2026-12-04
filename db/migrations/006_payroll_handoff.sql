-- 006 (row 02, payroll-safe hand-off, C-02-003).
--
--   * hires: the HCM keys become nullable (ADR-2026-001 supersedes ADR-2022-014, "NOT NULL HCM keys removed": the
--     tenant's HcmDirectoryPort adapter decides what it requires); a status check; reason / round / timestamps;
--     two partial unique indexes; the policy now also requires the candidate to be visible.
--   * sim_peoplecore_workers: the simulator records each hand-off it receives (one per hire_ref).
--   * sim_settings.peoplecore_branches: PeopleCore's own branch list (sim_role can't read `branches`).

alter table hires alter column national_id drop not null;
alter table hires alter column branch_code drop not null;

alter table hires add constraint hires_status_check
    check (status in ('accepted', 'rejected', 'queued', 'held', 'sent', 'failed', 'cancelled'));
alter table hires add column reason       text;                          -- a reason code from MESSAGES, never a value
alter table hires add column round        int not null default 0;        -- +1 on each Confirm that queues
alter table hires add column validated_at timestamptz;
alter table hires add column sent_at      timestamptz;
alter table hires add column updated_at   timestamptz not null default now();

-- Two hires waiting for payroll with the same national ID would both pass PeopleCore's check. NULL IDs are skipped.
create unique index hires_national_id_waiting on hires (tenant_id, national_id) where status in ('queued', 'held');

-- One in-progress hire per candidate. `sent` and `cancelled` don't block (re-placement).
-- This list is HIRE_IN_PROGRESS in app/core/hires.py; a test compares the two.
create unique index hires_one_open_per_candidate on hires (tenant_id, candidate_id)
    where status in ('accepted', 'rejected', 'queued', 'held', 'failed');

-- A hire holds a national ID, so it is only visible if its candidate is (an exec_band_L9 candidate's hire is hidden
-- from a recruiter). Same pattern as candidate_sources: the EXISTS subquery is itself filtered by the candidates policy.
drop policy tenant_only on hires;
create policy tenant_and_candidate_visible on hires
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and exists (select 1 from candidates c where c.id = candidate_id)
    )
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and exists (select 1 from candidates c where c.id = candidate_id)
    );

-- Simulator tables: no RLS. sim_role already has table-level grants from 002, which cover the new columns.
alter table sim_peoplecore_workers add column hire_ref        uuid;       -- null for the seeded workers
alter table sim_peoplecore_workers add column idempotency_key text;
alter table sim_peoplecore_workers add column received_at     timestamptz;
create unique index sim_peoplecore_workers_hire_ref on sim_peoplecore_workers (hire_ref) where hire_ref is not null;

-- A DB that was seeded before this migration has branches but no PeopleCore list yet. (An empty DB gets it from the seed.)
-- `branches` is under forced RLS, so the owner must name the tenant first (local to this migration's transaction).
select set_config('app.tenant_id', 'carbon_bank', true);
insert into sim_settings (key, value)
select 'peoplecore_branches', to_jsonb(array_agg(code order by code))
from branches
where tenant_id = 'carbon_bank'
having count(*) > 0
on conflict (key) do nothing;
select set_config('app.tenant_id', '', true);
