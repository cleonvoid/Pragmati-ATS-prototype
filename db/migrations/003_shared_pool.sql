-- 003: row 01 (shared pool). Runs as pragmati_owner (see app/db/migrate.py).
--
-- Adds import_jobs, import_rows and outbox; candidates.consent_source; the contacts on
-- candidate_sources (dedupe matches every email/phone ever seen); and what the worker's
-- own DB role (pragmati_worker) is allowed to do.
--
-- "worker-system" in a policy means:  app.role = 'system' AND current_user = 'pragmati_worker'.
-- The web app (pragmati_app) setting app.role = 'system' gains nothing, and every policy still
-- has its tenant clause, so even the worker sees one tenant at a time.

-- New tables ---------------------------------------------------------------------------

create table import_jobs (
    id               uuid primary key default gen_random_uuid(),
    tenant_id        text not null,
    uploaded_by_pod  text not null,
    uploaded_by_role text not null,   -- decides what counts as a restricted match
    idempotency_key  text not null,
    board            text not null check (board in ('itviec', 'topdev', 'linkedin')),
    file_name        text not null,
    file_sha256      text not null,
    file_bytes       bytea,           -- nulled when the job ends; the raw rows stay in import_rows
    status           text not null default 'queued' check (status in ('queued', 'running', 'done', 'failed')),
    rows             int not null default 0,
    created          int not null default 0,
    merged           int not null default 0,
    needs_review     int not null default 0,
    held_for_hr      int not null default 0,
    error_code       text,
    created_at       timestamptz not null default now(),
    started_at       timestamptz,
    finished_at      timestamptz,
    unique (tenant_id, idempotency_key)
);

create table import_rows (
    id           uuid primary key default gen_random_uuid(),
    tenant_id    text not null,
    job_id       uuid not null references import_jobs (id) on delete cascade,
    row_no       int not null,
    raw          jsonb not null,      -- the source row as the board gave it (PII: stays in this table)
    status       text not null check (status in ('imported', 'merged', 'needs_review', 'discarded')),
    reason       text,                -- NULL for imported and merged rows
    candidate_id uuid references candidates (id) on delete set null,
    created_at   timestamptz not null default now(),
    discarded_at timestamptz
);
create index import_rows_job on import_rows (job_id, row_no);

create table outbox (
    id              uuid primary key default gen_random_uuid(),
    tenant_id       text not null,
    kind            text not null,    -- import.parse; rows 02 and 03 add theirs
    idempotency_key text not null unique,
    payload         jsonb not null default '{}',  -- IDs only, never personal data
    status          text not null default 'pending' check (status in ('pending', 'done', 'held', 'dead')),
    attempts        int not null default 0,
    next_try_at     timestamptz not null default now(),
    last_error      text,             -- the exception's class name, never its message
    created_at      timestamptz not null default now(),
    updated_at      timestamptz not null default now()
);
create index outbox_due on outbox (status, next_try_at);

-- Existing tables ----------------------------------------------------------------------

alter table candidates add column consent_source text;   -- 'seed' or 'board_export_unverified'

alter table candidate_sources add column email      text;  -- as that board gave it (PII)
alter table candidate_sources add column phone      text;
alter table candidate_sources add column email_norm text;
alter table candidate_sources add column phone_norm text;
create index candidate_sources_email_norm on candidate_sources (tenant_id, email_norm) where email_norm is not null;
create index candidate_sources_phone_norm on candidate_sources (tenant_id, phone_norm) where phone_norm is not null;

-- Backfill for a database seeded before this migration. We run as the table owner, and FORCE
-- row level security applies to the owner too, so with no tenant set the UPDATEs below would
-- silently touch zero rows. Lift FORCE for the backfill and put it back right after.
alter table candidates        no force row level security;
alter table candidate_sources no force row level security;

update candidates set consent_source = 'seed' where consent_at is not null and consent_source is null;
update candidate_sources s
   set email = c.email, phone = c.phone, email_norm = c.email_norm, phone_norm = c.phone_norm
  from candidates c
 where c.id = s.candidate_id
   and s.email is null and s.phone is null and s.email_norm is null and s.phone_norm is null;

alter table candidates        force row level security;
alter table candidate_sources force row level security;

-- Row level security -------------------------------------------------------------------

alter table import_jobs enable row level security;
alter table import_jobs force  row level security;
create policy tenant_only on import_jobs
    using (tenant_id = current_setting('app.tenant_id', true));

alter table outbox enable row level security;
alter table outbox force  row level security;
create policy tenant_only on outbox
    using (tenant_id = current_setting('app.tenant_id', true));

-- A needs-review row held back from a recruiter ('restricted_match') is visible to the HR exec and
-- the worker only. IS DISTINCT FROM: an imported row has a NULL reason, and NULL <> 'x' is not true.
alter table import_rows enable row level security;
alter table import_rows force  row level security;
create policy tenant_and_restricted on import_rows
    using (
        tenant_id = current_setting('app.tenant_id', true)
        and (
            reason is distinct from 'restricted_match'
            or current_setting('app.role', true) = 'hr_exec'
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
    );

-- candidates: same rule as 002 plus worker-system. WITH CHECK is kept.
drop policy tenant_and_tier on candidates;
create policy tenant_and_tier on candidates
    using (
        tenant_id = current_setting('app.tenant_id', true)
        and (
            confidentiality_tier = 'standard'
            or current_setting('app.role', true) = 'hr_exec'
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
    )
    with check (tenant_id = current_setting('app.tenant_id', true));

-- candidate_sources: a source holds contacts, so it is only visible if its candidate is. The EXISTS
-- subquery is itself filtered by the candidates policy above, which is what we want.
drop policy tenant_only on candidate_sources;
create policy tenant_and_candidate_visible on candidate_sources
    using (
        tenant_id = current_setting('app.tenant_id', true)
        and exists (select 1 from candidates c where c.id = candidate_id)
    );

-- Grants. The worker gets what the app has on ATS tables; neither role gets sim_*, and sim_role gets nothing here.
grant select, insert, update, delete on import_jobs, import_rows, outbox to pragmati_app, pragmati_worker;
grant select, insert, update, delete
    on branches, candidates, candidate_sources, pod_notes, submittals, hires, events
    to pragmati_worker;
grant usage, select on sequence events_id_seq to pragmati_worker;
