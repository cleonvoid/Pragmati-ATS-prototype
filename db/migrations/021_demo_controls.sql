-- 021: demo controls (row 16, SPEC-16 Data; FR-16-03, 06, 07).
--
--   * tenant_ai_settings: one row per tenant, the AI screening switch. FORCE RLS. Every caller reads only its own
--     tenant's row. Only a caller whose app.role equals the row's switch_role may update it, so the database refuses
--     everyone else with 0 rows (SPEC-16 edge case: app.role comes from the verified JWT, the same trust as the
--     exec_band_L9 rule). The app may change only screening_enabled and changed_at, never switch_role.
--   * sim_openrouter_faults: the fake model endpoint's fault plan (one row; sim_role only). The fault kinds are fixed here
--     and in app/core/events.py FAULT_KINDS (a test keeps the two equal).

-- The switch ----------------------------------------------------------------------------------------------------------
create table tenant_ai_settings (
    tenant_id          text primary key references tenants (id),
    screening_enabled  boolean not null default true,
    switch_role        text not null check (switch_role ~ '^[a-z_]{1,40}$'),  -- the persona role that may flip it
    changed_at         timestamptz
);

-- Both tenants start on (FR-16-06). The roles match app/config/tenants.py ai_switch_role (a test compares them).
-- Seeded before RLS is switched on: migrations run as the owner, and FORCE RLS would refuse an insert no policy allows.
insert into tenant_ai_settings (tenant_id, switch_role) values ('carbon_bank', 'hr_exec'), ('silico', 'delivery_lead');

alter table tenant_ai_settings enable row level security;
alter table tenant_ai_settings force row level security;

create policy own_tenant_reads on tenant_ai_settings
    for select
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

create policy switch_role_updates on tenant_ai_settings
    for update
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and current_setting('app.role', true) = switch_role)
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and current_setting('app.role', true) = switch_role);

-- The fake model endpoint's fault plan (no RLS; sim_role only) -----------------------------------------------------------
create table sim_openrouter_faults (
    id         int primary key check (id = 1),
    kind       text not null check (kind in ('none', 'timeout', 'http_500', 'malformed', 'low_confidence', 'slow')),
    remaining  int  not null check (remaining between 0 and 30)
);
insert into sim_openrouter_faults (id, kind, remaining) values (1, 'none', 0);

-- Grants ----------------------------------------------------------------------------------------------------------------
grant select, update (screening_enabled, changed_at) on tenant_ai_settings to pragmati_app;
grant select on tenant_ai_settings to pragmati_worker;  -- the claim reads it (FR-16-09); it never flips it
grant select, update on sim_openrouter_faults to sim_role;
