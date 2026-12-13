-- 015: AI screening with cited evidence (row 15, SPEC-15 Data; change log at C-15-001's STOP: A11, A14).
--
--   * requisitions.criteria: 0–8 lines of 3–120 characters, no line break (the DB backs the form's check).
--   * screening_runs, screening_results: pod-private like notes (tenant + pod RLS, FORCE). A result row is also only
--     visible if its candidate is (the candidates policy: L9 only for hr_exec and worker-system).
--   * scoring_cache: tenant RLS, FORCE, worker only (two pods may share a hit; no pod reads the cache).
--   * scoring_ledger: one row for every tenant (one key, one cap), worker only; the app reads it through scoring_budget().
--   * scoring_reservations: each carries the tenant whose worker reserved it (A11), so its events land in that tenant;
--     tenant RLS, FORCE, worker only.
--   * sim_openrouter_requests, sim_openrouter_mode: the fake OpenRouter endpoint's (sim_role only).
-- "worker-system" in a policy means: app.role = 'system' AND current_user = 'pragmati_worker' (as in 003).

-- Criteria ------------------------------------------------------------------------------------------------------------
create function criteria_ok(lines text[]) returns boolean
    language sql immutable
    as $$
        select coalesce(cardinality(lines), 0) <= 8
           and not exists (select 1 from unnest(lines) line
                            where line is null or char_length(line) not between 3 and 120 or line ~ '[\r\n]')
    $$;

alter table requisitions add column criteria text[] not null default '{}';
alter table requisitions add constraint requisitions_criteria_ok check (criteria_ok(criteria));

-- Runs and results ----------------------------------------------------------------------------------------------------
create table screening_runs (
    id               uuid primary key default gen_random_uuid(),
    tenant_id        text not null references tenants (id),
    pod_id           text not null,
    requisition_id   uuid not null,
    candidate_ids    uuid[] not null,  -- selected at Start under the requester's RLS; the worker scores exactly these (A14)
    criteria         text[] not null check (criteria_ok(criteria) and cardinality(criteria) >= 1),  -- the snapshot
    criteria_sha256  text not null,
    model_code       text not null,
    prompt_version   text not null,
    candidates       int  not null check (candidates between 1 and 150),
    est_max_usd      numeric(10, 6) not null default 0 check (est_max_usd >= 0),
    started_by_role  text not null,
    created_at       timestamptz not null default now(),
    finished_at      timestamptz,
    constraint screening_runs_list_matches check (cardinality(candidate_ids) = candidates),
    constraint screening_runs_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint screening_runs_requisition_fk foreign key (requisition_id, tenant_id, pod_id)
        references requisitions (id, tenant_id, pod_id),
    constraint screening_runs_id_tenant_pod unique (id, tenant_id, pod_id)  -- target of the results' composite FK
);

create table screening_results (
    id                 uuid primary key default gen_random_uuid(),
    run_id             uuid not null,
    tenant_id          text not null references tenants (id),
    pod_id             text not null,
    candidate_id       uuid not null references candidates (id),
    status             text not null default 'pending' check (status in ('pending', 'running', 'scored',
                           'insufficient_evidence', 'not_screened', 'failed', 'cap_reached')),
    reason_code        text check (reason_code ~ '^[a-z0-9_]{1,40}$'),
    band               text check (band in ('A', 'B', 'C', 'D')),
    score              int  check (score between 0 and 100),
    per_criterion      jsonb,
    model_code         text,
    cache_hit          boolean not null default false,
    cost_usd           numeric(10, 6) not null default 0 check (cost_usd >= 0),
    chunks             int not null default 0 check (chunks >= 0),
    citations_dropped  int not null default 0 check (citations_dropped >= 0),
    citations_flagged  int not null default 0 check (citations_flagged >= 0),
    flagged_lines      int not null default 0 check (flagged_lines >= 0),
    claimed_at         timestamptz,
    updated_at         timestamptz not null default now(),
    constraint screening_results_one_per_candidate unique (run_id, candidate_id),
    constraint screening_results_band_only_when_scored check ((status = 'scored') = (band is not null and score is not null)),
    constraint screening_results_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint screening_results_run_fk foreign key (run_id, tenant_id, pod_id)
        references screening_runs (id, tenant_id, pod_id)
);

alter table screening_runs    enable row level security;
alter table screening_runs    force row level security;
alter table screening_results enable row level security;
alter table screening_results force row level security;

-- Your tenant and pod; the worker (worker-system) scores every pod's runs.
create policy tenant_and_pod on screening_runs
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and (
            pod_id = nullif(current_setting('app.pod_id', true), '')
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
    )
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and (
            pod_id = nullif(current_setting('app.pod_id', true), '')
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
    );

-- The same, and the candidate must be visible to the caller: the candidates policy hides exec_band_L9 from all but
-- hr_exec (and worker-system), so even a planted L9 result row stays invisible to a recruiter.
create policy tenant_pod_and_candidate on screening_results
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and (
            pod_id = nullif(current_setting('app.pod_id', true), '')
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
        and exists (select 1 from candidates c where c.id = screening_results.candidate_id)
    )
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and (
            pod_id = nullif(current_setting('app.pod_id', true), '')
            or (current_setting('app.role', true) = 'system' and current_user = 'pragmati_worker')
        )
        and exists (select 1 from candidates c where c.id = screening_results.candidate_id)
    );

-- The app only ever writes a result row as pending; everything after that is the worker's.
create policy app_inserts_pending_only on screening_results
    as restrictive
    for insert
    to pragmati_app
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and status = 'pending' and band is null and score is null and per_criterion is null and claimed_at is null
    );

-- Cache and spend -----------------------------------------------------------------------------------------------------
create table scoring_cache (
    tenant_id       text not null references tenants (id),
    cache_key       text not null,  -- sha256(masked_sha256 ‖ criteria_sha256 ‖ model_code ‖ prompt_version)
    result          jsonb not null,
    model_code      text not null,
    prompt_version  text not null,
    cost_usd        numeric(10, 6) not null default 0 check (cost_usd >= 0),
    created_at      timestamptz not null default now(),
    primary key (tenant_id, cache_key)
);

create table scoring_ledger (
    id            int primary key check (id = 1),
    spent_usd     numeric(10, 6) not null default 0 check (spent_usd >= 0),
    reserved_usd  numeric(10, 6) not null default 0 check (reserved_usd >= 0),
    constraint scoring_ledger_absolute_ceiling check (spent_usd + reserved_usd <= 9.99)
);
insert into scoring_ledger (id) values (1);

create table scoring_reservations (
    id          uuid primary key default gen_random_uuid(),
    tenant_id   text not null references tenants (id),  -- the worker's tenant when it reserved (A11); the cap is global
    worst_usd   numeric(10, 6) not null check (worst_usd >= 0),
    status      text not null default 'open' check (status in ('open', 'settled', 'released', 'swept')),
    actual_usd  numeric(10, 6) check (actual_usd >= 0),
    created_at  timestamptz not null default clock_timestamp(),
    closed_at   timestamptz,
    constraint scoring_reservations_closed check ((status = 'open') = (closed_at is null))
);

alter table scoring_cache        enable row level security;
alter table scoring_cache        force row level security;
alter table scoring_reservations enable row level security;
alter table scoring_reservations force row level security;

create policy tenant_only on scoring_cache
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

create policy tenant_only on scoring_reservations
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

-- The confirm panel's "remaining budget": the app reads the one ledger row through this, never the table. Definer, so
-- a fixed search_path with pg_temp last and every table schema-qualified (as guest_link_candidates(), 012).
create function scoring_budget() returns table (spent_usd numeric, reserved_usd numeric)
    language sql stable security definer
    set search_path = public, pg_temp
    as $$ select l.spent_usd, l.reserved_usd from public.scoring_ledger l where l.id = 1 $$;
revoke execute on function scoring_budget() from public;

-- The fake OpenRouter endpoint (no RLS; sim_role only) ----------------------------------------------------------------
create table sim_openrouter_requests (
    id           bigserial primary key,
    body         text not null,  -- the raw body as received, so tests compare bytes and the PII scan reads every one
    received_at  timestamptz not null default now()
);
create table sim_openrouter_mode (
    id    int primary key check (id = 1),
    mode  text not null
);
insert into sim_openrouter_mode (id, mode) values (1, 'ok');

-- Grants ----------------------------------------------------------------------------------------------------------------

-- The web app: criteria on its pod's requisitions; starts runs (run, pending results); reads runs, results and the budget.
grant update (criteria) on requisitions to pragmati_app;
grant select, insert on screening_runs, screening_results to pragmati_app;
grant execute on function scoring_budget() to pragmati_app;
-- The worker: scores (results), finishes runs, owns the cache and the spend.
grant select, update (finished_at) on screening_runs to pragmati_worker;
grant select, update on screening_results to pragmati_worker;
grant select, insert on scoring_cache to pragmati_worker;
grant select, update on scoring_ledger to pragmati_worker;
grant select, insert, update on scoring_reservations to pragmati_worker;
grant execute on function scoring_budget() to pragmati_worker;
-- The simulator.
grant select, insert on sim_openrouter_requests to sim_role;
grant usage, select on sequence sim_openrouter_requests_id_seq to sim_role;
grant select, update on sim_openrouter_mode to sim_role;
