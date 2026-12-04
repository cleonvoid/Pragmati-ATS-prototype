-- 008: row 03, the Bench ERP both ways (SPEC-03). Runs as pragmati_owner. 001-007 are not edited.
--
--   * candidates.availability gains 'placed': the placement lock follows availability (CLAUDE.md, decided Dec 4).
--   * hires gain pod_id, and become pod-private: Pod B can't see, retry or cancel Pod A's placement. Carbon Bank's two
--     personas share the pod cb-ta, so what they see is unchanged.
--   * submittals gain 'ended' (a roll-off ends a placement), the hire that placed them, and the availability the
--     candidate had before the placement (Cancel puts it back). At most one 'placed' submittal per candidate.
--   * the Bench ERP simulator's own tables (sim_role only).

-- candidates ----------------------------------------------------------------------------------------------------
alter table candidates drop constraint candidates_availability_check;
alter table candidates add constraint candidates_availability_check
    check (availability in ('assigned', 'available', 'placed'));  -- null for a tenant that doesn't track the bench

-- hires: the pod that recorded it --------------------------------------------------------------------------------
-- The default takes the pod from the session settings, as emit() and enqueue() take the tenant; '' counts as none.
alter table hires add column pod_id text default nullif(current_setting('app.pod_id', true), '');
-- The backfill runs as the table owner, and FORCE ROW LEVEL SECURITY applies RLS to the owner too: with no tenant set it
-- would see no rows and update nothing. So FORCE is lifted for this one statement, inside this migration's transaction.
alter table hires no force row level security;
update hires set pod_id = 'cb-ta' where tenant_id = 'carbon_bank' and pod_id is null;  -- only Carbon Bank has hires so far
alter table hires force row level security;
alter table hires alter column pod_id set not null;
alter table hires add constraint hires_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id);

-- Tenant AND candidate visible (as 006) AND your pod. The worker (worker-system) sends every pod's hires.
drop policy tenant_and_candidate_visible on hires;
create policy tenant_candidate_and_pod on hires
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and exists (select 1 from candidates c where c.id = candidate_id)
        and (
            pod_id = nullif(current_setting('app.pod_id', true), '')
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
    )
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and exists (select 1 from candidates c where c.id = candidate_id)
        and (
            pod_id = nullif(current_setting('app.pod_id', true), '')
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
    );

-- submittals ----------------------------------------------------------------------------------------------------
alter table submittals drop constraint submittals_status_check;
alter table submittals add constraint submittals_status_check
    check (status in ('active', 'withdrawn', 'placed', 'ended'));
alter table submittals add column hire_id uuid references hires (id) on delete set null;  -- the placement (a 'placed' / 'ended' one)
alter table submittals add column availability_before text;      -- the candidate's availability before the placement
alter table submittals add column available_from_before date;    -- ... and its date; Cancel puts both back
alter table submittals add column updated_at timestamptz not null default now();
create unique index submittals_one_placed_per_candidate on submittals (candidate_id) where status = 'placed';

-- The Bench ERP simulator (no RLS; sim_role only; the ATS reaches it over HTTP) -----------------------------------
alter table sim_bench_engineers add column rolloff_event_id uuid;        -- the roll-off's event id; Resend reuses it
alter table sim_bench_engineers add column rolled_off_at    timestamptz;
alter table sim_bench_engineers add column rolloff_answer   text;        -- what the ATS answered, e.g. "202 in 37 ms"

create table sim_webhook_log (
    id              bigint generated always as identity primary key,
    received_at     timestamptz not null default now(),
    idempotency_key text,
    body_sha256     text,
    payload         jsonb,          -- the placement as received: ids and a date only (the PII scan reads it)
    hire_ref        uuid,
    erp_id          text,
    pod_id          text,           -- stored, never shown on the page
    start_date      date,
    signature_ok    boolean not null default false,
    status_code     int not null,
    error           text,           -- a code, never a value
    result          jsonb           -- the 201 answer, replayed for a repeat of the same key and body
);
create unique index sim_webhook_log_accepted_key on sim_webhook_log (idempotency_key) where status_code = 201;

grant select, insert, update, delete on sim_webhook_log to sim_role;
grant usage, select on sequence sim_webhook_log_id_seq to sim_role;  -- as 002 does for events_id_seq

insert into sim_settings (key, value) values ('bench_fail_next', '0') on conflict (key) do nothing;
