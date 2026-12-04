-- 004 (FIX-01): an empty tenant setting is treated as no tenant, and the database refuses rows without a valid tenant.
--
-- After a transaction that set app.tenant_id with set_config(..., true), the setting reads back as '' (not NULL) on
-- that connection, and the old policies accepted '' = ''. Two guards, so neither code nor a policy has to be perfect:
--   1. every tenant_id column is a foreign key to `tenants`: '' or an unknown tenant can't be stored, for any role
--      (the foreign-key check runs even for the superuser and the table owner, who skip RLS);
--   2. every policy compares against nullif(current_setting('app.tenant_id', true), ''), so '' behaves exactly like unset.
--
-- A new client needs a row here (a new migration) as well as its entry in app/config/tenants.py;
-- tests/test_tenant_guard.py fails if the two disagree. App roles get no grant on `tenants`: foreign-key checks
-- run with the owner's rights, and nothing in the app needs to read it.

create table tenants (
    id text primary key check (id <> '')
);
insert into tenants (id) values ('carbon_bank'), ('silico');

alter table branches          add constraint branches_tenant_fk          foreign key (tenant_id) references tenants (id);
alter table candidates        add constraint candidates_tenant_fk        foreign key (tenant_id) references tenants (id);
alter table candidate_sources add constraint candidate_sources_tenant_fk foreign key (tenant_id) references tenants (id);
alter table pod_notes         add constraint pod_notes_tenant_fk         foreign key (tenant_id) references tenants (id);
alter table submittals        add constraint submittals_tenant_fk        foreign key (tenant_id) references tenants (id);
alter table hires             add constraint hires_tenant_fk             foreign key (tenant_id) references tenants (id);
alter table events            add constraint events_tenant_fk            foreign key (tenant_id) references tenants (id);
alter table import_jobs       add constraint import_jobs_tenant_fk       foreign key (tenant_id) references tenants (id);
alter table import_rows       add constraint import_rows_tenant_fk       foreign key (tenant_id) references tenants (id);
alter table outbox            add constraint outbox_tenant_fk            foreign key (tenant_id) references tenants (id);

-- Policies: same rules as 002 and 003, with the tenant compared as nullif(setting, '').
alter policy tenant_only on branches   using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
alter policy tenant_only on submittals using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
alter policy tenant_only on hires      using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
alter policy tenant_only on events     using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
alter policy tenant_only on import_jobs using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
alter policy tenant_only on outbox     using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

alter policy tenant_and_pod on pod_notes
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and pod_id = current_setting('app.pod_id', true)
    );

alter policy tenant_and_tier on candidates
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and (
            confidentiality_tier = 'standard'
            or current_setting('app.role', true) = 'hr_exec'
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
    )
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

alter policy tenant_and_candidate_visible on candidate_sources
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and exists (select 1 from candidates c where c.id = candidate_id)
    );

alter policy tenant_and_restricted on import_rows
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and (
            reason is distinct from 'restricted_match'
            or current_setting('app.role', true) = 'hr_exec'
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
    );
