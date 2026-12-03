-- 001: tables row 00 seeds. Runs as pragmati_owner (see app/db/migrate.py).
-- import_jobs, import_rows and outbox arrive in row 01; sim_webhook_log in row 03.

-- ATS tables (tenant-owned; RLS in 002) ------------------------------------------

create table branches (
    tenant_id text not null,
    code      text not null,
    name      text not null,
    primary key (tenant_id, code)
);

create table candidates (
    id                   uuid primary key default gen_random_uuid(),
    tenant_id            text not null,
    full_name            text not null,
    email                text,          -- as entered (PII: readable only under this tenant's RLS)
    phone                text,          -- as entered (PII)
    email_norm           text,          -- trimmed + lower-cased: a dedupe key
    phone_norm           text,          -- E.164 (+84...): a dedupe key
    skills               text[] not null default '{}',
    seniority            text,
    cv_text              text not null default '',
    availability         text check (availability in ('assigned', 'available')),  -- null for Carbon Bank
    available_from       date,
    confidentiality_tier text not null default 'standard'
                         check (confidentiality_tier in ('standard', 'exec_band_L9')),
    consent_at           timestamptz,
    created_at           timestamptz not null default now(),
    updated_at           timestamptz not null default now()
);
-- Dedupe keys (row 01): same email OR same phone within a tenant = same person.
create unique index candidates_email_norm_uq on candidates (tenant_id, email_norm) where email_norm is not null;
create unique index candidates_phone_norm_uq on candidates (tenant_id, phone_norm) where phone_norm is not null;

create table candidate_sources (
    id           uuid primary key default gen_random_uuid(),
    tenant_id    text not null,
    candidate_id uuid not null references candidates (id) on delete cascade,
    board        text not null check (board in ('itviec', 'topdev', 'linkedin', 'seed', 'bench_erp')),
    external_ref text,
    seen_at      timestamptz not null default now()
);

create table pod_notes (
    id           uuid primary key default gen_random_uuid(),
    tenant_id    text not null,
    pod_id       text not null,
    candidate_id uuid references candidates (id) on delete cascade,  -- null = a pod-level note
    body         text not null,
    created_at   timestamptz not null default now()
);

create table submittals (
    id           uuid primary key default gen_random_uuid(),
    tenant_id    text not null,
    candidate_id uuid not null references candidates (id) on delete cascade,
    pod_id       text not null,
    status       text not null default 'active' check (status in ('active', 'withdrawn', 'placed')),
    contacted_at timestamptz,
    created_at   timestamptz not null default now()
);
create unique index submittals_one_active_per_pod on submittals (candidate_id, pod_id) where status = 'active';

create table hires (
    id           uuid primary key default gen_random_uuid(),
    tenant_id    text not null,
    candidate_id uuid not null references candidates (id),
    national_id  text not null,   -- PII: never logged, never in events
    branch_code  text not null,   -- checked against branches by the HCM directory (row 02), so no FK
    start_date   date not null,
    status       text not null default 'accepted',  -- row 02 adds its states
    created_at   timestamptz not null default now()
);

create table events (
    id             bigint generated always as identity primary key,
    tenant_id      text not null,
    event_name     text not null,
    ui_trigger     text not null,
    tenant_context jsonb not null,
    properties     jsonb not null default '{}',
    ts             timestamptz not null default now()
);
create index events_recent on events (tenant_id, id desc);

-- Simulator tables (outside systems; no RLS; only sim_role may touch them) --------

create table sim_peoplecore_workers (
    national_id text primary key,
    full_name   text not null,
    branch_code text not null
);

create table sim_bench_engineers (
    erp_id         text primary key,
    full_name      text not null,
    skills         text[] not null default '{}',
    seniority      text not null,
    current_client text,
    rolloff_date   date,
    rolled_off     boolean not null default false
);

create table sim_settings (
    key   text primary key,
    value jsonb not null
);
