-- 024: job posting to boards (row 13, SPEC-13). Runs as pragmati_owner.
--
--   * requisitions: allow status = 'closed'; grant pragmati_app UPDATE (status, closed_at) guarded by trigger
--     requisitions_check_transition so pragmati_app may only move open -> closed (never bypassing Row 10 approvals).
--   * job_postings: pod-private, FORCE RLS, unique (requisition_id, channel), unique (tenant_id, source_tag).
--     Trigger job_postings_require_open_requisition refuses inserts unless the requisition is 'open'.
--   * import_jobs.source_tag and candidate_sources.(source_tag, posting_id): optional attribution from postings.
--   * sim_board_postings & sim_board_faults: job board simulators (sim_role only, no RLS; uses employer account_id).

-- 1. Requisitions: 'closed' status + transition guard ------------------------------------------------------------------

alter table requisitions drop constraint requisitions_status_check;
alter table requisitions add constraint requisitions_status_check
    check (status in ('pending_approval', 'open', 'rejected', 'closed'));

create function requisitions_check_transition() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    if new.status is distinct from old.status then
        if current_user = 'pragmati_app' then
            if not (old.status = 'open' and new.status = 'closed') then
                raise exception 'pragmati_app may only close an open requisition' using errcode = 'insufficient_privilege';
            end if;
        end if;
    end if;
    return new;
end $$;
create trigger requisitions_check_transition before update of status on requisitions
    for each row execute function requisitions_check_transition();

grant update (status, closed_at) on requisitions to pragmati_app;

-- 2. Job postings ------------------------------------------------------------------------------------------------------

create table job_postings (
    id              uuid primary key default gen_random_uuid(),
    tenant_id       text not null references tenants (id),
    pod_id          text not null,
    requisition_id  uuid not null,
    channel         text not null check (channel in ('itviec', 'topdev', 'linkedin', 'careers')),
    source_tag      text not null check (source_tag ~ '^[a-z0-9][a-z0-9_-]{2,47}$' and source_tag !~ '[0-9]{8,}'),
    status          text not null default 'queued' check (status in ('queued', 'live', 'removing', 'removed', 'failed')),
    external_id     text,
    round           int  not null default 1 check (round >= 1),
    last_error      text,
    published_at    timestamptz,
    removed_at      timestamptz,
    created_at      timestamptz not null default now(),
    updated_at      timestamptz not null default now(),
    constraint job_postings_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint job_postings_requisition_fk foreign key (requisition_id, tenant_id, pod_id)
        references requisitions (id, tenant_id, pod_id),
    constraint job_postings_one_per_channel unique (requisition_id, channel),
    constraint job_postings_unique_tag unique (tenant_id, source_tag),
    constraint job_postings_id_tenant unique (id, tenant_id)
);
create index job_postings_req on job_postings (requisition_id);

create function job_postings_require_open_requisition() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    if not exists (
        select 1 from public.requisitions r
         where r.id = new.requisition_id
           and r.tenant_id = new.tenant_id
           and r.pod_id = new.pod_id
           and r.status = 'open'
    ) then
        raise exception 'only an open requisition can be posted' using errcode = 'check_violation';
    end if;
    return new;
end $$;
create trigger job_postings_require_open_requisition before insert on job_postings
    for each row execute function job_postings_require_open_requisition();

alter table job_postings enable row level security;
alter table job_postings force  row level security;

create policy tenant_and_pod on job_postings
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

grant select, insert on job_postings to pragmati_app;
grant update (status, round, last_error, updated_at) on job_postings to pragmati_app;
grant select on job_postings to pragmati_worker;
grant update (status, external_id, last_error, published_at, removed_at, updated_at) on job_postings to pragmati_worker;

-- 3. Source-tag attribution on imports & candidate_sources (nullable, zero impact on existing rows) --------------------

alter table import_jobs
    add column source_tag text
    check (source_tag is null or (source_tag ~ '^[a-z0-9][a-z0-9_-]{2,47}$' and source_tag !~ '[0-9]{8,}'));

alter table candidate_sources
    add column source_tag text
    check (source_tag is null or (source_tag ~ '^[a-z0-9][a-z0-9_-]{2,47}$' and source_tag !~ '[0-9]{8,}')),
    add column posting_id uuid,
    add constraint candidate_sources_posting_fk foreign key (posting_id, tenant_id)
        references job_postings (id, tenant_id);

-- 4. Job board simulator tables (sim_role only, no RLS) ----------------------------------------------------------------

create table sim_board_postings (
    id               uuid primary key default gen_random_uuid(),
    channel          text not null check (channel in ('itviec', 'topdev', 'linkedin', 'careers')),
    account_id       text not null,
    requisition_ref  text not null,
    source_tag       text not null,
    title            text not null,
    headcount        int  not null,
    branch_code      text,
    idempotency_key  text not null unique,
    status           text not null default 'live' check (status in ('live', 'removed')),
    posted_at        timestamptz not null default now(),
    removed_at       timestamptz,
    constraint sim_board_postings_one_per_req unique (channel, account_id, requisition_ref)
);

create table sim_board_faults (
    channel      text primary key check (channel in ('itviec', 'topdev', 'linkedin', 'careers')),
    fail_next    int not null default 0 check (fail_next >= 0),
    status_code  int not null default 503 check (status_code in (400, 429, 500, 503))
);

grant select, insert, update, delete on sim_board_postings, sim_board_faults to sim_role;
