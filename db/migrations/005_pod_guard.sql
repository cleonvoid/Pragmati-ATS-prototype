-- 005 (FIX-01, pods): the same guard as 004, for the pod.
--
-- app.pod_id also reads back as '' on a reused connection, and the pod_notes policy compared the raw setting, so a note
-- could be filed under a blank pod (and be visible to other blank-pod sessions). Two guards:
--   1. a `pods` table, and a composite foreign key (tenant_id, pod) on every pod column: a blank pod, an unknown pod, or
--      a pod that belongs to the other tenant can't be stored, for any role (the superuser included);
--   2. the pod policy compares against nullif(current_setting('app.pod_id', true), ''), so '' behaves like unset.
--
-- A new pod needs a row here (a new migration) as well as its entry in app/config/tenants.py;
-- tests/test_pod_guard.py fails if the two disagree. App roles get no grant on `pods` (foreign-key checks run with the
-- owner's rights).

create table pods (
    tenant_id text not null references tenants (id),
    pod_id    text not null check (pod_id <> ''),
    primary key (tenant_id, pod_id)
);
insert into pods (tenant_id, pod_id) values
    ('carbon_bank', 'cb-ta'),
    ('silico', 'pod-a'),
    ('silico', 'pod-b'),
    ('silico', 'pod-c');

alter table pod_notes   add constraint pod_notes_pod_fk   foreign key (tenant_id, pod_id)          references pods (tenant_id, pod_id);
alter table submittals  add constraint submittals_pod_fk  foreign key (tenant_id, pod_id)          references pods (tenant_id, pod_id);
alter table import_jobs add constraint import_jobs_pod_fk foreign key (tenant_id, uploaded_by_pod) references pods (tenant_id, pod_id);

-- The only policy that reads the pod.
alter policy tenant_and_pod on pod_notes
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and pod_id = nullif(current_setting('app.pod_id', true), '')
    );
