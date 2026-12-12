-- 036: cross-pod soft lock acknowledgements (row 18, SPEC-18 Data).
--
--   * submittal_acknowledgements: append-only, pod-private store of double-pitch acknowledgement reasons.
--   * FORCE RLS: pod-scoped (tenant_id + pod_id, nullif settings; empty setting = zero rows).
--   * pragmati_app gets SELECT, INSERT only (append-only; no UPDATE, no DELETE).
--   * pragmati_eraser gets SELECT, DELETE with tenant-wide eraser_tenant policy.
--   * All other caller roles (worker, integration, guest, masker, approvers, panelists) get nothing.

create table submittal_acknowledgements (
    id           uuid primary key default gen_random_uuid(),
    tenant_id    text not null references tenants (id),
    pod_id       text not null,
    candidate_id uuid not null references candidates (id),
    action       text not null check (action in ('log_contact', 'shortlist_add')),
    reason       text not null check (char_length(btrim(reason)) between 20 and 500),
    other_pods   integer not null check (other_pods >= 1),
    created_at   timestamptz not null default now(),
    constraint submittal_acknowledgements_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id)
);

create index submittal_acknowledgements_candidate on submittal_acknowledgements (candidate_id);

alter table submittal_acknowledgements enable row level security;
alter table submittal_acknowledgements force row level security;

create policy tenant_and_pod on submittal_acknowledgements
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and pod_id = nullif(current_setting('app.pod_id', true), '')
    )
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and pod_id = nullif(current_setting('app.pod_id', true), '')
    );

create policy eraser_tenant on submittal_acknowledgements to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

grant select, insert on submittal_acknowledgements to pragmati_app;
grant select, delete on submittal_acknowledgements to pragmati_eraser;
