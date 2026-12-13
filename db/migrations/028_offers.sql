-- 024: offers, immutable counter-offer versions, append-only offer decisions, and DB-enforced
-- out-of-band dual sign-off before sending (row 12, SPEC-12). Runs as pragmati_owner.

-- Reference table: offer templates & pay bands per tenant (no tenant PII, no RLS; mirrors approval_steps) ------------

create table offer_templates (
    tenant_id         text not null references tenants (id),
    code              text not null check (code ~ '^[a-z0-9_]{1,32}$'),
    grade             text not null check (char_length(grade) between 1 and 32),
    title             text not null check (char_length(title) between 1 and 80),
    currency          text not null default 'VND' check (currency in ('VND', 'USD')),
    min_salary        bigint not null check (min_salary > 0),
    max_salary        bigint not null check (max_salary >= min_salary),
    default_allowance bigint not null default 0 check (default_allowance >= 0),
    probation_days    int not null default 60 check (probation_days between 0 and 180),
    notice_days       int not null default 30 check (notice_days between 0 and 90),
    clauses           text not null check (char_length(clauses) between 1 and 1000),
    primary key (tenant_id, code)
);

insert into offer_templates (tenant_id, code, grade, title, currency, min_salary, max_salary, default_allowance, probation_days, notice_days, clauses) values
    ('carbon_bank', 'cb_g5_analyst',  'G5', 'Branch Operations Analyst',       'VND', 18000000, 28000000, 2000000, 60, 30, 'Standard Carbon Bank employment terms: 60-day probation, 30-day notice, statutory social insurance and confidentiality obligations.'),
    ('carbon_bank', 'cb_g6_engineer', 'G6', 'Senior Software Engineer',        'VND', 35000000, 55000000, 3000000, 60, 30, 'Standard Carbon Bank technology terms: 60-day probation, 30-day notice, IP assignment and banking data confidentiality.'),
    ('carbon_bank', 'cb_g7_lead',     'G7', 'Tech Lead / Risk Architect',      'VND', 55000000, 80000000, 5000000, 60, 45, 'Senior Carbon Bank leadership terms: 60-day probation, 45-day notice, conflict-of-interest and SBV compliance attestation.'),
    ('carbon_bank', 'cb_g8_branch',   'G8', 'Branch Relationship Specialist',  'VND', 25000000, 40000000, 2500000, 60, 30, 'Standard Carbon Bank branch terms: 60-day probation, 30-day notice, branch operations policy and confidentiality.'),
    ('silico',      'si_contractor',  'L2', 'Client Delivery Engineer',        'USD',     2500,     5500,       0, 30, 30, 'Standard Silico delivery engagement terms: 30-day notice, client NDA isolation and IP assignment.');

-- Core tables (pod-private, FORCE RLS) --------------------------------------------------------------------------------

create table offers (
    id                 uuid primary key default gen_random_uuid(),
    tenant_id          text not null references tenants (id),
    pod_id             text not null,
    candidate_id       uuid not null references candidates (id),
    requisition_id     uuid,
    template_code      text not null,
    current_version_no int not null default 1 check (current_version_no >= 1),
    status             text not null default 'pending_approval'
                       check (status in ('pending_approval', 'approved', 'rejected', 'sent', 'accepted', 'declined', 'withdrawn')),
    hire_id            uuid unique references hires (id),
    requested_by       text not null default '',
    sent_at            timestamptz,
    accepted_at        timestamptz,
    closed_at          timestamptz,
    created_at         timestamptz not null default now(),
    updated_at         timestamptz not null default now(),
    constraint offers_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint offers_requisition_fk foreign key (requisition_id, tenant_id, pod_id)
        references requisitions (id, tenant_id, pod_id),
    constraint offers_template_fk foreign key (tenant_id, template_code)
        references offer_templates (tenant_id, code),
    constraint offers_accepted_has_hire check ((status = 'accepted') = (hire_id is not null)),
    constraint offers_id_tenant_pod unique (id, tenant_id, pod_id)
);

create unique index offers_one_active_per_candidate
    on offers (tenant_id, pod_id, candidate_id)
    where status in ('pending_approval', 'approved', 'sent');
create index offers_candidate_idx on offers (tenant_id, candidate_id);

create table offer_versions (
    id             uuid primary key default gen_random_uuid(),
    tenant_id      text not null references tenants (id),
    pod_id         text not null,
    offer_id       uuid not null,
    version_no     int not null check (version_no >= 1),
    template_code  text not null,
    role_title     text not null check (char_length(role_title) between 1 and 120),
    grade          text not null check (char_length(grade) between 1 and 32),
    currency       text not null check (currency in ('VND', 'USD')),
    base_salary    bigint not null check (base_salary > 0 or erased_at is not null),
    allowance      bigint not null default 0 check (allowance >= 0),
    band_min       bigint not null check (band_min > 0),
    band_max       bigint not null check (band_max >= band_min),
    in_band        boolean not null,
    branch_code    text,
    start_date     date not null,
    probation_days int not null check (probation_days between 0 and 180),
    notice_days    int not null check (notice_days between 0 and 90),
    clauses        text not null check (char_length(clauses) between 0 and 1000),
    change_reason  text not null default 'initial'
                   check (change_reason in ('initial', 'candidate_counter', 'band_adjustment', 'start_date_change', 'branch_change', 'other')),
    created_by     text not null default '',
    created_at     timestamptz not null default clock_timestamp(),
    erased_at      timestamptz,
    constraint offer_versions_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint offer_versions_offer_fk foreign key (offer_id, tenant_id, pod_id)
        references offers (id, tenant_id, pod_id),
    constraint offer_versions_template_fk foreign key (tenant_id, template_code)
        references offer_templates (tenant_id, code),
    constraint offer_versions_in_band_check check (
        erased_at is not null or in_band = (base_salary >= band_min and base_salary <= band_max)
    ),
    constraint offer_versions_one_per_no unique (offer_id, version_no),
    constraint offer_versions_id_offer_tenant_pod unique (id, offer_id, tenant_id, pod_id)
);

create table offer_decisions (
    id         uuid primary key default gen_random_uuid(),
    tenant_id  text not null references tenants (id),
    pod_id     text not null,
    offer_id   uuid not null,
    version_id uuid not null,
    step       text not null check (step ~ '^[a-z_]{1,32}$'),
    decision   text not null check (decision in ('approve', 'reject')),
    reason     text,
    decided_by text not null default '',
    decided_at timestamptz not null default clock_timestamp(),
    constraint offer_decisions_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint offer_decisions_version_fk foreign key (version_id, offer_id, tenant_id, pod_id)
        references offer_versions (id, offer_id, tenant_id, pod_id),
    constraint offer_decisions_reason check (
        (decision = 'approve' and reason is null)
        or (decision = 'reject' and reason in ('above_pay_band', 'budget_not_available', 'terms_non_compliant', 'role_mismatch', 'other'))
    ),
    constraint offer_decisions_one_per_step unique (version_id, step)
);

-- Triggers ------------------------------------------------------------------------------------------------------------

create function offers_set_requester() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    new.requested_by := current_user || ':' || coalesce(nullif(current_setting('app.role', true), ''), '-');
    return new;
end $$;

create trigger offers_set_requester before insert on offers
    for each row execute function offers_set_requester();

create function offer_versions_set_creator() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    new.created_by := current_user || ':' || coalesce(nullif(current_setting('app.role', true), ''), '-');
    new.created_at := clock_timestamp();
    return new;
end $$;

create trigger offer_versions_set_creator before insert on offer_versions
    for each row execute function offer_versions_set_creator();

-- Immutable versions: no DELETE/TRUNCATE for anyone; UPDATE allowed ONLY for pragmati_eraser scrubbing unhired comp terms.
create function offer_versions_immutable() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    if tg_op = 'UPDATE' and current_user = 'pragmati_eraser'
       and new.erased_at is not null and new.base_salary = 0 and new.allowance = 0 and new.clauses = '' then
        return new;
    end if;
    raise exception 'offer versions are immutable (% refused)', tg_op using errcode = 'insufficient_privilege';
end $$;

create trigger offer_versions_no_update_or_delete before update or delete on offer_versions
    for each row execute function offer_versions_immutable();
create trigger offer_versions_no_truncate before truncate on offer_versions
    for each statement execute function offer_versions_immutable();

-- Actor & separation of duties on offer_decisions (mirrors requisition_decisions_check_actor in 013).
create function offer_decisions_check_actor() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    new.decided_by := current_user;
    new.decided_at := clock_timestamp();
    if exists (select 1 from public.offer_versions v
                where v.id = new.version_id and split_part(v.created_by, ':', 1) = new.decided_by) then
        raise exception 'the requester cannot decide on their own offer' using errcode = 'check_violation';
    end if;
    if new.decision = 'approve' and exists (
        select 1 from public.offer_decisions d
         where d.version_id = new.version_id and d.decided_by = new.decided_by and d.decision = 'approve') then
        raise exception 'one actor cannot approve two steps of an offer' using errcode = 'check_violation';
    end if;
    return new;
end $$;

create trigger offer_decisions_check_actor before insert on offer_decisions
    for each row execute function offer_decisions_check_actor();

create function offer_decisions_append_only() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    raise exception 'offer decisions are append-only (% refused)', tg_op using errcode = 'insufficient_privilege';
end $$;

create trigger offer_decisions_no_update_or_delete before update or delete on offer_decisions
    for each row execute function offer_decisions_append_only();
create trigger offer_decisions_no_truncate before truncate on offer_decisions
    for each statement execute function offer_decisions_append_only();

-- DB-enforced send gate: an offer cannot move to 'sent' unless the current version holds every required approval
-- (in-band: 'branch' if configured for tenant; out-of-band: ALL approval_steps configured for tenant).
create function offers_check_send_approval() returns trigger
    language plpgsql security definer set search_path = public, pg_temp as $$
declare
    v_id uuid;
    v_in_band boolean;
    v_missing int;
begin
    if new.status <> 'sent' or old.status = 'sent' then
        return new;
    end if;
    select v.id, v.in_band into v_id, v_in_band
      from public.offer_versions v
     where v.offer_id = new.id and v.version_no = new.current_version_no;
    if v_id is null then
        raise exception 'offer version missing before sending' using errcode = 'check_violation';
    end if;
    if exists (select 1 from public.offer_decisions d where d.version_id = v_id and d.decision = 'reject') then
        raise exception 'rejected offer version cannot be sent' using errcode = 'check_violation';
    end if;
    if v_in_band then
        select count(*) into v_missing
          from (select distinct step from public.approval_steps
                 where tenant_id = new.tenant_id and step = 'branch') req
         where not exists (
             select 1 from public.offer_decisions d
              where d.version_id = v_id and d.step = req.step and d.decision = 'approve'
         );
    else
        select count(*) into v_missing
          from (select distinct step from public.approval_steps
                 where tenant_id = new.tenant_id) req
         where not exists (
             select 1 from public.offer_decisions d
              where d.version_id = v_id and d.step = req.step and d.decision = 'approve'
         );
    end if;
    if v_missing > 0 then
        raise exception 'offer version lacks required approvals before sending' using errcode = 'check_violation';
    end if;
    return new;
end $$;

create trigger offers_check_send_approval before update of status on offers
    for each row execute function offers_check_send_approval();

-- RLS -----------------------------------------------------------------------------------------------------------------

alter table offers          enable row level security;
alter table offers          force  row level security;
alter table offer_versions  enable row level security;
alter table offer_versions  force  row level security;
alter table offer_decisions enable row level security;
alter table offer_decisions force  row level security;

create policy tenant_and_pod on offers
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and pod_id = nullif(current_setting('app.pod_id', true), ''));

create policy tenant_and_pod on offer_versions
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and pod_id = nullif(current_setting('app.pod_id', true), ''));

create policy tenant_and_pod on offer_decisions
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and pod_id = nullif(current_setting('app.pod_id', true), ''));

-- pragmati_approver restrictive policies (tenant-bound via approval_steps on current_user, mirrors 013/014) -----------

create policy approver_own_tenant_only on offers
    as restrictive for all to pragmati_approver
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from approval_steps s where s.tenant_id = offers.tenant_id and s.db_role = current_user))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and exists (select 1 from approval_steps s where s.tenant_id = offers.tenant_id and s.db_role = current_user));

create policy approver_own_tenant_only on offer_versions
    as restrictive for all to pragmati_approver
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from approval_steps s where s.tenant_id = offer_versions.tenant_id and s.db_role = current_user))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and exists (select 1 from approval_steps s where s.tenant_id = offer_versions.tenant_id and s.db_role = current_user));

create policy approver_own_tenant_only on offer_decisions
    as restrictive for all to pragmati_approver
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from approval_steps s where s.tenant_id = offer_decisions.tenant_id and s.db_role = current_user))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and exists (select 1 from approval_steps s where s.tenant_id = offer_decisions.tenant_id and s.db_role = current_user));

create policy approver_step_is_the_login_roles on offer_decisions
    as restrictive for insert to pragmati_approver
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and exists (select 1 from approval_steps s
                             where s.tenant_id = offer_decisions.tenant_id
                               and s.step = offer_decisions.step
                               and s.db_role = current_user));

drop policy approver_requisition_events_only on events;
create policy approver_decision_events_only on events
    as restrictive for select to pragmati_approver
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and (event_name like 'requisition\_%' or event_name like 'offer\_%'));

-- pragmati_eraser permissive policies (scrub unhired candidates' comp terms across all pods) --------------------------

create policy eraser_tenant on offers to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

create policy eraser_tenant on offer_versions to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

-- Grants --------------------------------------------------------------------------------------------------------------

grant select on offer_templates, offer_decisions to pragmati_app;
grant select, insert on offers, offer_versions to pragmati_app;
grant update (current_version_no, status, hire_id, sent_at, accepted_at, closed_at, updated_at) on offers to pragmati_app;

grant select on offer_templates, offers, offer_versions, offer_decisions to pragmati_approver;
grant update (status, closed_at, updated_at) on offers to pragmati_approver;
grant insert on offer_decisions to pragmati_approver;

grant select on offers, offer_versions to pragmati_eraser;
grant update (updated_at) on offers to pragmati_eraser;
grant update (base_salary, allowance, clauses, erased_at) on offer_versions to pragmati_eraser;
