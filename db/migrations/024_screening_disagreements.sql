-- 024: screening disagreements (row 17, SPEC-17 FR-17-08, FR-17-09).
--
--   * screening_disagreements: one fixed-reason disagreement per (run_id, candidate_id).
--   * FORCE RLS: pod-private and candidate-visible (hides exec_band_L9 from recruiters via candidates RLS).
--   * pragmati_app gets SELECT, INSERT only (no UPDATE on screening_disagreements or screening_results).
--   * pragmati_eraser gets SELECT, DELETE with tenant-wide eraser_tenant policy.

create table screening_disagreements (
    id                 uuid primary key default gen_random_uuid(),
    result_id          uuid not null references screening_results (id) on delete cascade,
    run_id             uuid not null,
    tenant_id          text not null references tenants (id),
    pod_id             text not null,
    candidate_id       uuid not null references candidates (id),
    reason             text not null check (reason in ('missed_experience', 'wrong_quote', 'overrated', 'underrated', 'other')),
    disagreed_by_role  text not null,
    created_at         timestamptz not null default clock_timestamp(),
    constraint screening_disagreements_one_per_candidate unique (run_id, candidate_id),
    constraint screening_disagreements_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint screening_disagreements_run_fk foreign key (run_id, tenant_id, pod_id)
        references screening_runs (id, tenant_id, pod_id)
);

create index screening_disagreements_candidate on screening_disagreements (candidate_id);

alter table screening_disagreements enable row level security;
alter table screening_disagreements force row level security;

create policy tenant_pod_and_candidate on screening_disagreements
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and pod_id = nullif(current_setting('app.pod_id', true), '')
        and exists (select 1 from candidates c where c.id = screening_disagreements.candidate_id)
    )
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and pod_id = nullif(current_setting('app.pod_id', true), '')
        and exists (select 1 from candidates c where c.id = screening_disagreements.candidate_id)
    );

create policy eraser_tenant on screening_disagreements to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

grant select, insert on screening_disagreements to pragmati_app;
grant select, delete on screening_disagreements to pragmati_eraser;
