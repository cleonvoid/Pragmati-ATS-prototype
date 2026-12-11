-- 024: interview scheduling, double-booking prevention, DB-enforced blind scorecards, and guest-link
-- slot picking + pod-private client feedback (row 11, SPEC-11). Runs as pragmati_owner; btree_gist is
-- installed in prepare_schema() before migrations run.

alter table shortlist_items
    add constraint shortlist_items_id_tenant_pod unique (id, tenant_id, pod_id);

-- Reference table: panelist DB logins per tenant (no tenant PII, no RLS; mirrors approval_steps) ---------------------

create table panelists (
    tenant_id     text not null references tenants (id),
    panelist_key  text not null check (panelist_key ~ '^[a-z0-9_]{1,32}$'),
    db_role       text not null unique,
    display_label text not null check (char_length(display_label) between 1 and 60),
    primary key (tenant_id, panelist_key)
);

insert into panelists (tenant_id, panelist_key, db_role, display_label) values
    ('carbon_bank', 'panelist_1', 'pragmati_panelist_1', 'Branch interviewer'),
    ('carbon_bank', 'panelist_2', 'pragmati_panelist_2', 'Technical interviewer');

-- Core tables (pod-private, FORCE RLS) --------------------------------------------------------------------------------

create table interviews (
    id                uuid primary key default gen_random_uuid(),
    tenant_id         text not null references tenants (id),
    pod_id            text not null,
    candidate_id      uuid not null references candidates (id),
    shortlist_item_id uuid,
    requisition_id    uuid,
    title             text not null check (char_length(title) between 1 and 120),
    status            text not null default 'offered'
                      check (status in ('offered', 'scheduled', 'reschedule_requested', 'completed', 'no_show', 'cancelled')),
    scheduled_slot_id uuid,
    default_timezone  text not null default 'Asia/Ho_Chi_Minh' check (char_length(default_timezone) between 1 and 64),
    created_at        timestamptz not null default now(),
    updated_at        timestamptz not null default now(),
    constraint interviews_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint interviews_shortlist_item_fk foreign key (shortlist_item_id, tenant_id, pod_id)
        references shortlist_items (id, tenant_id, pod_id),
    constraint interviews_requisition_fk foreign key (requisition_id, tenant_id, pod_id)
        references requisitions (id, tenant_id, pod_id),
    constraint interviews_scheduled_slot_state check ((status = 'scheduled') = (scheduled_slot_id is not null)),
    constraint interviews_id_tenant_pod unique (id, tenant_id, pod_id)
);

create index interviews_candidate_idx on interviews (tenant_id, candidate_id);
create index interviews_shortlist_item_idx on interviews (shortlist_item_id) where shortlist_item_id is not null;

create table interview_panelists (
    id           uuid primary key default gen_random_uuid(),
    tenant_id    text not null references tenants (id),
    pod_id       text not null,
    interview_id uuid not null,
    panelist_key text not null,
    assigned_at  timestamptz not null default now(),
    constraint interview_panelists_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint interview_panelists_interview_fk foreign key (interview_id, tenant_id, pod_id)
        references interviews (id, tenant_id, pod_id),
    constraint interview_panelists_panelist_fk foreign key (tenant_id, panelist_key)
        references panelists (tenant_id, panelist_key),
    constraint interview_panelists_unique unique (interview_id, panelist_key)
);

create table interview_slots (
    id              uuid primary key default gen_random_uuid(),
    tenant_id       text not null references tenants (id),
    pod_id          text not null,
    interview_id    uuid not null,
    starts_at       timestamptz not null,
    ends_at         timestamptz not null,
    status          text not null default 'offered'
                    check (status in ('offered', 'scheduled', 'superseded', 'rescheduled', 'no_show', 'cancelled', 'completed')),
    reason_code     text check (reason_code is null or reason_code in (
                        'candidate_no_show', 'panelist_no_show', 'panelist_cancelled',
                        'client_rescheduled', 'candidate_rescheduled', 'recruiter_rescheduled', 'other')),
    offered_by_role text not null default '',
    decided_by_role text,
    decided_at      timestamptz,
    created_at      timestamptz not null default now(),
    constraint interview_slots_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint interview_slots_interview_fk foreign key (interview_id, tenant_id, pod_id)
        references interviews (id, tenant_id, pod_id),
    constraint interview_slots_range check (ends_at > starts_at and ends_at - starts_at <= interval '8 hours'),
    constraint interview_slots_id_interview unique (id, interview_id)
);

create unique index interview_slots_one_scheduled on interview_slots (interview_id) where status = 'scheduled';
create index interview_slots_interview_idx on interview_slots (interview_id, starts_at);

alter table interviews
    add constraint interviews_scheduled_slot_fk
    foreign key (scheduled_slot_id, id) references interview_slots (id, interview_id);

create table panelist_bookings (
    id           uuid primary key default gen_random_uuid(),
    tenant_id    text not null references tenants (id),
    pod_id       text not null,
    interview_id uuid not null,
    slot_id      uuid not null,
    panelist_key text not null,
    during       tstzrange not null,
    active       boolean not null default true,
    created_at   timestamptz not null default now(),
    released_at  timestamptz,
    constraint panelist_bookings_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint panelist_bookings_interview_fk foreign key (interview_id, tenant_id, pod_id)
        references interviews (id, tenant_id, pod_id),
    constraint panelist_bookings_slot_fk foreign key (slot_id, interview_id)
        references interview_slots (id, interview_id),
    constraint panelist_bookings_panelist_fk foreign key (tenant_id, panelist_key)
        references panelists (tenant_id, panelist_key),
    constraint panelist_bookings_no_overlap
        exclude using gist (tenant_id with =, panelist_key with =, during with &&) where (active)
);

create table interview_scorecards (
    id              uuid primary key default gen_random_uuid(),
    tenant_id       text not null references tenants (id),
    pod_id          text not null,
    interview_id    uuid not null,
    panelist_key    text not null,
    role_fit        smallint not null check (role_fit between 1 and 5),
    problem_solving smallint not null check (problem_solving between 1 and 5),
    communication   smallint not null check (communication between 1 and 5),
    recommendation  text not null check (recommendation in ('strong_yes', 'yes', 'no', 'strong_no')),
    comment         text check (char_length(comment) <= 500),
    submitted_by    text not null default '',
    submitted_at    timestamptz not null default clock_timestamp(),
    constraint interview_scorecards_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint interview_scorecards_interview_fk foreign key (interview_id, tenant_id, pod_id)
        references interviews (id, tenant_id, pod_id),
    constraint interview_scorecards_assigned_fk foreign key (interview_id, panelist_key)
        references interview_panelists (interview_id, panelist_key),
    constraint interview_scorecards_one_per_panelist unique (interview_id, panelist_key)
);

create table interview_client_feedback (
    id              uuid primary key default gen_random_uuid(),
    tenant_id       text not null references tenants (id),
    pod_id          text not null,
    interview_id    uuid not null,
    link_id         uuid not null references guest_links (id),
    role_fit        smallint not null check (role_fit between 1 and 5),
    problem_solving smallint not null check (problem_solving between 1 and 5),
    communication   smallint not null check (communication between 1 and 5),
    recommendation  text not null check (recommendation in ('strong_yes', 'yes', 'no', 'strong_no')),
    comment         text check (char_length(comment) <= 500),
    submitted_at    timestamptz not null default clock_timestamp(),
    constraint interview_client_feedback_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id),
    constraint interview_client_feedback_interview_fk foreign key (interview_id, tenant_id, pod_id)
        references interviews (id, tenant_id, pod_id)
);

create index interview_client_feedback_latest on interview_client_feedback (interview_id, link_id, submitted_at);

-- Triggers ------------------------------------------------------------------------------------------------------------

-- Preserve immutable slot timestamps and terminal history rows.
create function interview_slots_protect_history() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    if new.starts_at <> old.starts_at or new.ends_at <> old.ends_at then
        raise exception 'interview slot times cannot be overwritten' using errcode = 'check_violation';
    end if;
    if old.status in ('superseded', 'rescheduled', 'no_show', 'cancelled', 'completed') then
        raise exception 'terminal interview slot status % cannot be changed', old.status using errcode = 'check_violation';
    end if;
    return new;
end $$;

create trigger interview_slots_protect_history
    before update on interview_slots
    for each row execute function interview_slots_protect_history();

-- Maintain active panelist bookings on slot schedule/release; panelist_bookings_no_overlap raises 23P01 on overlap.
create function sync_panelist_bookings() returns trigger
    language plpgsql security definer set search_path = public, pg_temp as $$
begin
    if new.status = 'scheduled' and (tg_op = 'INSERT' or old.status <> 'scheduled') then
        insert into public.panelist_bookings (tenant_id, pod_id, interview_id, slot_id, panelist_key, during, active)
        select ip.tenant_id, ip.pod_id, ip.interview_id, new.id, ip.panelist_key,
               tstzrange(new.starts_at, new.ends_at, '[)'), true
          from public.interview_panelists ip
         where ip.interview_id = new.interview_id
           and ip.tenant_id = new.tenant_id
           and ip.pod_id = new.pod_id;
    elsif tg_op = 'UPDATE' and old.status = 'scheduled' and new.status <> 'scheduled' then
        update public.panelist_bookings
           set active = false, released_at = now()
         where slot_id = new.id and active;
    end if;
    return new;
end $$;

create trigger sync_panelist_bookings
    after insert or update of status on interview_slots
    for each row execute function sync_panelist_bookings();

-- Stamp actor & clock on scorecards from the database.
create function interview_scorecards_stamp_actor() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    new.submitted_by := current_user;
    new.submitted_at := clock_timestamp();
    return new;
end $$;

create trigger interview_scorecards_stamp_actor
    before insert on interview_scorecards
    for each row execute function interview_scorecards_stamp_actor();

-- SECURITY DEFINER helpers (owned by pragmati_owner; prevent RLS recursion on panelist checks) ------------------------

create function panelist_assigned_interviews(p_tenant_id text, p_db_role text) returns setof uuid
    language sql stable security definer
    set search_path = public, pg_temp
as $$
    select ip.interview_id
      from public.interview_panelists ip
      join public.panelists p
        on p.tenant_id = ip.tenant_id and p.panelist_key = ip.panelist_key
     where ip.tenant_id = p_tenant_id
       and p.db_role = p_db_role;
$$;

create function panelist_has_submitted(p_interview_id uuid, p_tenant_id text, p_db_role text) returns boolean
    language sql stable security definer
    set search_path = public, pg_temp
as $$
    select exists (
        select 1
          from public.interview_scorecards s
          join public.panelists p
            on p.tenant_id = s.tenant_id and p.panelist_key = s.panelist_key
         where s.interview_id = p_interview_id
           and s.tenant_id = p_tenant_id
           and p.db_role = p_db_role
    );
$$;

-- RLS -----------------------------------------------------------------------------------------------------------------

alter table interviews                enable row level security;
alter table interviews                force  row level security;
alter table interview_panelists       enable row level security;
alter table interview_panelists       force  row level security;
alter table interview_slots           enable row level security;
alter table interview_slots           force  row level security;
alter table panelist_bookings         enable row level security;
alter table panelist_bookings         force  row level security;
alter table interview_scorecards      enable row level security;
alter table interview_scorecards      force  row level security;
alter table interview_client_feedback enable row level security;
alter table interview_client_feedback force  row level security;

create policy tenant_and_pod on interviews
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and pod_id = nullif(current_setting('app.pod_id', true), ''));

create policy tenant_and_pod on interview_panelists
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and pod_id = nullif(current_setting('app.pod_id', true), ''));

create policy tenant_and_pod on interview_slots
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and pod_id = nullif(current_setting('app.pod_id', true), ''));

create policy tenant_and_pod on panelist_bookings
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and pod_id = nullif(current_setting('app.pod_id', true), ''));

create policy tenant_and_pod on interview_scorecards
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and pod_id = nullif(current_setting('app.pod_id', true), ''));

create policy tenant_and_pod on interview_client_feedback
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and pod_id = nullif(current_setting('app.pod_id', true), ''));

-- pragmati_panelist restrictive policies (tenant-bound via current_user, assigned interviews only, blind scorecards) --

create policy panelist_own_interviews on interviews
    as restrictive for all to pragmati_panelist
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from panelists p where p.tenant_id = interviews.tenant_id and p.db_role = current_user)
           and id in (select panelist_assigned_interviews(interviews.tenant_id, current_user)));

create policy panelist_own_assignments on interview_panelists
    as restrictive for all to pragmati_panelist
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from panelists p where p.tenant_id = interview_panelists.tenant_id and p.db_role = current_user)
           and interview_id in (select panelist_assigned_interviews(interview_panelists.tenant_id, current_user)));

create policy panelist_own_slots on interview_slots
    as restrictive for all to pragmati_panelist
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from panelists p where p.tenant_id = interview_slots.tenant_id and p.db_role = current_user)
           and interview_id in (select panelist_assigned_interviews(interview_slots.tenant_id, current_user)));

create policy panelist_blind_scorecards_select on interview_scorecards
    as restrictive for select to pragmati_panelist
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from panelists p where p.tenant_id = interview_scorecards.tenant_id and p.db_role = current_user)
           and interview_id in (select panelist_assigned_interviews(interview_scorecards.tenant_id, current_user))
           and (
               exists (select 1 from panelists p
                        where p.tenant_id = interview_scorecards.tenant_id
                          and p.panelist_key = interview_scorecards.panelist_key
                          and p.db_role = current_user)
               or panelist_has_submitted(interview_scorecards.interview_id, interview_scorecards.tenant_id, current_user)
           ));

create policy panelist_own_scorecards_insert on interview_scorecards
    as restrictive for insert to pragmati_panelist
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and exists (select 1 from panelists p
                             where p.tenant_id = interview_scorecards.tenant_id
                               and p.panelist_key = interview_scorecards.panelist_key
                               and p.db_role = current_user)
                and interview_id in (select panelist_assigned_interviews(interview_scorecards.tenant_id, current_user)));

create policy panelist_assigned_candidates on candidates
    as restrictive for select to pragmati_panelist
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and id in (select i.candidate_id from interviews i));

create policy panelist_interview_events_only on events
    as restrictive for all to pragmati_panelist
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from panelists p where p.tenant_id = events.tenant_id and p.db_role = current_user)
           and event_name like 'interview\_%')
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and exists (select 1 from panelists p where p.tenant_id = events.tenant_id and p.db_role = current_user)
                and event_name like 'interview\_%');

-- pragmati_guest restrictive policies (only interviews of this link's active shortlist items) -------------------------

create policy guest_interviews_of_link on interviews
    as restrictive for all to pragmati_guest
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and shortlist_item_id is not null
           and shortlist_item_id in (select si.id from shortlist_items si))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and shortlist_item_id is not null
                and shortlist_item_id in (select si.id from shortlist_items si));

create policy guest_slots_of_link on interview_slots
    as restrictive for all to pragmati_guest
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and interview_id in (select i.id from interviews i))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and interview_id in (select i.id from interviews i));

create policy guest_feedback_of_link on interview_client_feedback
    as restrictive for all to pragmati_guest
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and link_id = nullif(current_setting('app.guest_link_id', true), '')::uuid
           and interview_id in (select i.id from interviews i))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and link_id = nullif(current_setting('app.guest_link_id', true), '')::uuid
                and interview_id in (select i.id from interviews i));

-- pragmati_eraser permissive policies (tenant-wide erasure across all pods) -------------------------------------------

create policy eraser_tenant on interviews to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on interview_panelists to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on interview_slots to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on panelist_bookings to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on interview_scorecards to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on interview_client_feedback to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));

-- Grants --------------------------------------------------------------------------------------------------------------

-- pragmati_app: scheduling & reading (no DELETE; scorecards read-only)
grant select on panelists, panelist_bookings, interview_scorecards, interview_client_feedback to pragmati_app;
grant select, insert on interview_panelists to pragmati_app;
grant select, insert on interviews, interview_slots to pragmati_app;
grant update (status, scheduled_slot_id, updated_at) on interviews to pragmati_app;
grant update (status, reason_code, decided_by_role, decided_at) on interview_slots to pragmati_app;

-- pragmati_panelist: assigned interviews, blind scorecards, non-PII candidate fields only
grant select on panelists, interviews, interview_panelists, interview_slots, interview_scorecards to pragmati_panelist;
grant select (id, seniority, skills) on candidates to pragmati_panelist;
grant insert on interview_scorecards to pragmati_panelist;
grant select, insert on events to pragmati_panelist;

-- pragmati_guest: link-scoped interview slots & client feedback (never reads comment back)
grant select on interviews, interview_slots to pragmati_guest;
grant update (status, scheduled_slot_id, updated_at) on interviews to pragmati_guest;
grant update (status, reason_code, decided_by_role, decided_at) on interview_slots to pragmati_guest;
grant insert on interview_client_feedback to pragmati_guest;
grant select (id, tenant_id, pod_id, interview_id, link_id, role_fit, problem_solving, communication, recommendation, submitted_at)
    on interview_client_feedback to pragmati_guest;

-- pragmati_eraser: deletes all 6 interview tables on candidate erasure
grant select, delete on interviews, interview_panelists, interview_slots, panelist_bookings,
                        interview_scorecards, interview_client_feedback to pragmati_eraser;
grant update (status, scheduled_slot_id, updated_at) on interviews to pragmati_eraser;
