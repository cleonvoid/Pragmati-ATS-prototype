-- 002: row-level security and grants.
--
-- Every ATS table: ENABLE + FORCE row level security. FORCE makes RLS apply even to the
-- table owner. pragmati_app is not superuser, has no BYPASSRLS and owns nothing, so these
-- policies always apply to it.
--
-- The policies read settings the app sets per transaction with set_config(..., true).
-- current_setting(name, true) returns NULL (or '') when unset, which matches no row:
-- no tenant context means zero rows (fail closed).

-- Tenant-only tables
alter table branches          enable row level security;
alter table branches          force  row level security;
create policy tenant_only on branches
    using (tenant_id = current_setting('app.tenant_id', true));

alter table candidate_sources enable row level security;
alter table candidate_sources force  row level security;
create policy tenant_only on candidate_sources
    using (tenant_id = current_setting('app.tenant_id', true));

alter table submittals        enable row level security;
alter table submittals        force  row level security;
create policy tenant_only on submittals
    using (tenant_id = current_setting('app.tenant_id', true));

alter table hires             enable row level security;
alter table hires             force  row level security;
create policy tenant_only on hires
    using (tenant_id = current_setting('app.tenant_id', true));

alter table events            enable row level security;
alter table events            force  row level security;
create policy tenant_only on events
    using (tenant_id = current_setting('app.tenant_id', true));

-- candidates: tenant, and exec_band_L9 rows only for role hr_exec
alter table candidates enable row level security;
alter table candidates force  row level security;
create policy tenant_and_tier on candidates
    using (
        tenant_id = current_setting('app.tenant_id', true)
        and (confidentiality_tier = 'standard' or current_setting('app.role', true) = 'hr_exec')
    )
    with check (tenant_id = current_setting('app.tenant_id', true));

-- pod_notes: tenant AND pod. Other pods' notes don't exist as far as the app can tell.
alter table pod_notes enable row level security;
alter table pod_notes force  row level security;
create policy tenant_and_pod on pod_notes
    using (
        tenant_id = current_setting('app.tenant_id', true)
        and pod_id = current_setting('app.pod_id', true)
    );

-- Grants. Listed table by table on purpose: no "all tables in schema", so the app role
-- never gets the sim_* tables and the sim role never gets the ATS tables.
grant select, insert, update, delete
    on branches, candidates, candidate_sources, pod_notes, submittals, hires, events
    to pragmati_app;
grant usage, select on sequence events_id_seq to pragmati_app;

grant select, insert, update, delete
    on sim_peoplecore_workers, sim_bench_engineers, sim_settings
    to sim_role;
