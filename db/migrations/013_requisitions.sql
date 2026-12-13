-- 013: requisitions and their approval (row 10, SPEC-10). Runs as pragmati_owner.
--
--   * requisitions: Carbon Bank's (created in the app, two approval steps) and Silico's (from a Bench ERP seat event,
--     opened at once). Tenant + pod RLS; the worker (worker-system) inserts a seat's requisition in its pod.
--   * requisition_decisions: append-only for every role (grants + a trigger that refuses UPDATE, DELETE and TRUNCATE
--     unless triggers are deliberately disabled: KL-10-02). The database sets the actor and the time.
--   * approval_steps: which login role may decide which step for which tenant. A reference table like pods (no tenant
--     data, no RLS): the decision check compares the requisition's tenant (through the composite foreign key) with this
--     table's row for current_user, never with app.tenant_id (Hoang, Dec 7, before C-10-003).
--   * pragmati_approver (group role, NOLOGIN; created by ensure_roles with its login members pragmati_branch_approver
--     and pragmati_risk_approver): requisitions, their decisions, approval_steps and requisition events only.
--   * pragmati_integration may now also queue seat events (kind requisition.seat_opened); still never a hand-off.
--   * sim_bench_seats: the Bench ERP simulator's seats (sim_role only).

create table requisitions (
    id            uuid primary key default gen_random_uuid(),
    tenant_id     text not null references tenants (id),
    pod_id        text not null,
    title         text not null check (char_length(title) between 1 and 120),
    headcount     int  not null check (headcount between 1 and 50),
    branch_code   text,
    source        text not null check (source in ('app', 'erp')),
    external_ref  text,  -- the ERP seat id
    status        text not null check (status in ('pending_approval', 'open', 'rejected')),
    requested_by  text not null default '',  -- set by the insert trigger: login role ':' app.role
    created_at    timestamptz not null default now(),
    opened_at     timestamptz,
    closed_at     timestamptz,
    constraint requisitions_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint requisitions_ref_iff_erp check ((source = 'erp') = (external_ref is not null)),
    constraint requisitions_id_tenant_pod unique (id, tenant_id, pod_id)  -- target of the decisions' composite FK
);
create unique index requisitions_one_per_seat on requisitions (tenant_id, source, external_ref) where external_ref is not null;

create table approval_steps (
    tenant_id  text not null references tenants (id),
    step       text not null check (step ~ '^[a-z_]{1,32}$'),
    db_role    text not null,
    primary key (tenant_id, step, db_role)
);
insert into approval_steps (tenant_id, step, db_role) values
    ('carbon_bank', 'branch',  'pragmati_branch_approver'),
    ('carbon_bank', 'hq_risk', 'pragmati_risk_approver');

create table requisition_decisions (
    id              uuid primary key default gen_random_uuid(),
    tenant_id       text not null references tenants (id),
    pod_id          text not null,
    requisition_id  uuid not null,
    step            text not null check (step ~ '^[a-z_]{1,32}$'),
    decision        text not null check (decision in ('approve', 'reject')),
    reason          text,
    decided_by      text not null default '',  -- set by the insert trigger: current_user
    decided_at      timestamptz not null default clock_timestamp(),  -- set again by the trigger, whatever was sent
    constraint requisition_decisions_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    -- the decision's tenant and pod are its requisition's: a decision can't point across tenants
    constraint requisition_decisions_requisition_fk foreign key (requisition_id, tenant_id, pod_id)
        references requisitions (id, tenant_id, pod_id),
    constraint requisition_decisions_reason check (
        (decision = 'approve' and reason is null)
        or (decision = 'reject' and reason in ('budget_not_available', 'headcount_freeze', 'duplicate_request',
                                               'role_not_justified', 'other'))),
    constraint requisition_decisions_one_per_step unique (requisition_id, step)
);

-- Triggers --------------------------------------------------------------------------------------------------------------

create function requisitions_set_requester() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    new.requested_by := current_user || ':' || coalesce(nullif(current_setting('app.role', true), ''), '-');
    return new;
end $$;
create trigger requisitions_set_requester before insert on requisitions
    for each row execute function requisitions_set_requester();

-- The actor and the time come from the database. Separation of duties: an actor may not approve two steps of one
-- requisition, and the requester may not decide on it at all. Today the role mapping already ensures both (one step per
-- approver role; requesters are pragmati_app): these checks matter once real user ids exist (KL-10-03).
create function requisition_decisions_check_actor() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    new.decided_by := current_user;
    new.decided_at := clock_timestamp();
    if exists (select 1 from public.requisitions r
                where r.id = new.requisition_id and split_part(r.requested_by, ':', 1) = new.decided_by) then
        raise exception 'the requester cannot decide on their own requisition' using errcode = 'check_violation';
    end if;
    if new.decision = 'approve' and exists (
        select 1 from public.requisition_decisions d
         where d.requisition_id = new.requisition_id and d.decided_by = new.decided_by and d.decision = 'approve') then
        raise exception 'one actor cannot approve two steps of a requisition' using errcode = 'check_violation';
    end if;
    return new;
end $$;
create trigger requisition_decisions_check_actor before insert on requisition_decisions
    for each row execute function requisition_decisions_check_actor();

-- Append-only, for every role. Only disabling or dropping the trigger (the owner or a superuser) gets past it: KL-10-02.
create function requisition_decisions_append_only() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    raise exception 'requisition decisions are append-only (% refused)', tg_op using errcode = 'insufficient_privilege';
end $$;
create trigger requisition_decisions_no_update_or_delete before update or delete on requisition_decisions
    for each row execute function requisition_decisions_append_only();
create trigger requisition_decisions_no_truncate before truncate on requisition_decisions
    for each statement execute function requisition_decisions_append_only();

-- RLS -------------------------------------------------------------------------------------------------------------------

alter table requisitions          enable row level security;
alter table requisitions          force row level security;
alter table requisition_decisions enable row level security;
alter table requisition_decisions force row level security;

-- Your tenant and pod; the worker (worker-system) inserts a seat's requisition into the seat's pod.
create policy tenant_and_pod on requisitions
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

create policy tenant_and_pod on requisition_decisions
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and pod_id = nullif(current_setting('app.pod_id', true), '')
    )
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and pod_id = nullif(current_setting('app.pod_id', true), '')
    );

-- The step is the login role's: approval_steps' row for (the decision's tenant, which the composite FK makes the
-- requisition's tenant; the step; current_user). Never app.role or app.tenant_id: the tenant clause below only repeats
-- the permissive policy so this one stands on its own (and the tenant-guard test finds it in every policy).
create policy approver_step_is_the_login_roles on requisition_decisions
    as restrictive
    for insert
    to pragmati_approver
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and exists (select 1 from approval_steps s
                     where s.tenant_id = requisition_decisions.tenant_id
                       and s.step = requisition_decisions.step
                       and s.db_role = current_user)
    );

-- Approvers read only requisition events (their console). The permissive tenant policy on events still applies.
create policy approver_requisition_events_only on events
    as restrictive
    for select
    to pragmati_approver
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and event_name like 'requisition\_%'
    );

-- The integration role: roll-offs (010) and now seat events; still never a hire hand-off.
drop policy integration_rolloffs_only on outbox;
create policy integration_own_kinds_only on outbox
    as restrictive
    for all
    to pragmati_integration
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and kind in ('availability.released', 'requisition.seat_opened')
    )
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and kind in ('availability.released', 'requisition.seat_opened')
    );

-- Grants ----------------------------------------------------------------------------------------------------------------

-- The web app (recruiters create; everyone in the pod reads). No update, no delete: status moves only by a decision.
grant select, insert on requisitions to pragmati_app;
grant select on requisition_decisions to pragmati_app;
-- The worker: a seat's requisition.
grant select, insert on requisitions to pragmati_worker;
-- The approvers (the group role; its two login members inherit). FOR UPDATE on a requisition needs an UPDATE grant on
-- some column, and the status columns are the ones a decision changes.
grant select on requisitions, requisition_decisions, approval_steps to pragmati_approver;
grant update (status, opened_at, closed_at) on requisitions to pragmati_approver;
grant insert on requisition_decisions to pragmati_approver;
grant select, insert on events to pragmati_approver;

-- The Bench ERP simulator's seats (no RLS; sim_role only) ---------------------------------------------------------------

create table sim_bench_seats (
    seat_id     text primary key,
    pod_id      text not null,
    title       text not null,
    headcount   int  not null,
    event_id    uuid not null,  -- Resend reuses it
    answer      text,           -- what the ATS answered, e.g. "202 in 37 ms"
    created_at  timestamptz not null default now()
);
grant select, insert, update on sim_bench_seats to sim_role;
