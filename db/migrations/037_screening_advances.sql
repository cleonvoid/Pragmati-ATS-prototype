-- 037: Band C/D HITL advance justifications (row 19, SPEC-19 Data).
--
--   * screening_advances: append-only, pod-private store of >= 20-char HITL justifications when advancing a
--     Band C, Band D, or insufficient_evidence candidate to a shortlist.
--   * FORCE RLS: pod-scoped (tenant_id + pod_id, nullif settings; empty setting = zero rows).
--   * pragmati_app gets SELECT, INSERT only (append-only; no UPDATE, no DELETE).
--   * pragmati_eraser gets SELECT, DELETE with tenant-wide eraser_tenant policy.
--   * All other caller roles (worker, integration, guest, masker, approvers, panelists) get nothing.

create table screening_advances (
    id           uuid primary key default gen_random_uuid(),
    tenant_id    text not null references tenants (id),
    pod_id       text not null,
    run_id       uuid not null,
    candidate_id uuid not null references candidates (id),
    shortlist_id uuid not null references shortlists (id),
    band         text not null check (band in ('C', 'D', 'insufficient_evidence')),
    reason       text not null check (char_length(btrim(reason)) between 20 and 500),
    actor_role   text not null,
    created_at   timestamptz not null default clock_timestamp(),
    constraint screening_advances_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint screening_advances_run_fk foreign key (run_id, tenant_id, pod_id) references screening_runs (id, tenant_id, pod_id)
);

create index screening_advances_candidate on screening_advances (candidate_id);
create index screening_advances_run_candidate on screening_advances (run_id, candidate_id);

alter table screening_advances enable row level security;
alter table screening_advances force row level security;

create policy tenant_and_pod on screening_advances
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and pod_id = nullif(current_setting('app.pod_id', true), '')
    )
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and pod_id = nullif(current_setting('app.pod_id', true), '')
    );

create policy eraser_tenant on screening_advances to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

grant select, insert on screening_advances to pragmati_app;
grant select, delete on screening_advances to pragmati_eraser;
