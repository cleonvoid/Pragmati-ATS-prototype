-- 012: guest review links (row 09, SPEC-09 Data). Runs as pragmati_owner. New tables only, so no backfill.
--
-- Four pod-private tables, each with a tenant FK, a (tenant, pod) FK to pods, FORCE RLS and the app-side policy
-- "tenant and pod". Then two new DB roles (created by app/db/migrate.py ensure_roles; here are their only grants):
--   pragmati_guest   what a guest request connects as: its own link row, that link's shortlist, its active items, its
--                    own decisions and events, and the ids of the items' standard candidates. No raw CV text or contact
--                    column anywhere (Hoang, PLAN STOP).
--   pragmati_masker  what mask(purpose="guest") reads raw values through: only the columns it needs, only for the
--                    candidates guest_link_candidates() returns (a valid link's active items), and it writes nothing.
-- Restrictive policies are ANDed with the permissive ones, so each role-specific policy only narrows. Every policy keeps
-- the tenant clause with nullif(...), so it stands on its own (tests/test_tenant_guard.py looks for it in every policy).

-- Tables --------------------------------------------------------------------------------------------------------------

create table shortlists (
    id         uuid primary key default gen_random_uuid(),
    tenant_id  text not null references tenants (id),
    pod_id     text not null,
    title      text not null check (char_length(title) between 1 and 80),  -- internal: never shown to a guest
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),  -- set on every item or link change; its UPDATE grant is what lets the app lock the row
    constraint shortlists_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id)
);

create table shortlist_items (
    id           uuid primary key default gen_random_uuid(),  -- the id a guest sees, never the candidate id
    tenant_id    text not null references tenants (id),
    pod_id       text not null,
    shortlist_id uuid not null references shortlists (id),
    candidate_id uuid not null references candidates (id),
    position     int not null check (position > 0),
    added_at     timestamptz not null default now(),
    removed_at   timestamptz,
    constraint shortlist_items_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id)
);
create unique index shortlist_items_one_active on shortlist_items (shortlist_id, candidate_id) where removed_at is null;

create table guest_links (
    id             uuid primary key default gen_random_uuid(),
    tenant_id      text not null references tenants (id),
    pod_id         text not null,
    shortlist_id   uuid not null references shortlists (id),
    token_sha256   bytea not null unique check (octet_length(token_sha256) = 32),  -- never the token itself
    reviewer_label text not null check (char_length(reviewer_label) <= 60),        -- internal: never in events
    created_at     timestamptz not null default now(),
    expires_at     timestamptz not null,
    revoked_at     timestamptz,
    window_start   timestamptz not null default now(),  -- the rate limit: requests counted since window_start
    window_count   int not null default 0,
    last_used_at   timestamptz,  -- set by the guest's rate-limit update on each accepted request; the sharer sees "last opened"
    constraint guest_links_lifetime check (expires_at - created_at in (interval '24 hours', interval '72 hours')),
    constraint guest_links_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id)
);

-- Append-only: no role gets update or delete on it.
create table shortlist_decisions (
    id         uuid primary key default gen_random_uuid(),
    tenant_id  text not null references tenants (id),
    pod_id     text not null,
    link_id    uuid not null references guest_links (id),
    item_id    uuid not null references shortlist_items (id),
    decision   text not null check (decision in ('approve', 'reject')),
    reason     text not null,
    comment    text check (char_length(comment) <= 500),  -- free text from a guest: only the owning pod reads it
    decided_at timestamptz not null default now(),
    constraint shortlist_decisions_reason check (
        (decision = 'approve' and reason in ('strong_match', 'good_match', 'no_reason'))
        or (decision = 'reject' and reason in ('skills_gap', 'experience_level', 'availability', 'budget', 'location', 'other'))
    ),
    constraint shortlist_decisions_pod_fk foreign key (tenant_id, pod_id) references pods (tenant_id, pod_id)
);
create index shortlist_decisions_latest on shortlist_decisions (link_id, item_id, decided_at);

-- App-side policies: tenant and pod, for every role ---------------------------------------------------------------------

alter table shortlists          enable row level security;
alter table shortlists          force  row level security;
alter table shortlist_items     enable row level security;
alter table shortlist_items     force  row level security;
alter table guest_links         enable row level security;
alter table guest_links         force  row level security;
alter table shortlist_decisions enable row level security;
alter table shortlist_decisions force  row level security;

create policy tenant_and_pod on shortlists
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''));
create policy tenant_and_pod on shortlist_items
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''));
create policy tenant_and_pod on guest_links
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''));
create policy tenant_and_pod on shortlist_decisions
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and pod_id = nullif(current_setting('app.pod_id', true), ''));

-- The web app (the sharer). No delete anywhere: an item is removed and a link revoked by an update; decisions are read only.
-- Update only on the columns that change (Hoang, C-09-002 STOP): a link's expiry, hash or shortlist can't be rewritten.
grant select, insert on shortlists, shortlist_items, guest_links to pragmati_app;
grant update (revoked_at) on guest_links to pragmati_app;
grant update (removed_at) on shortlist_items to pragmati_app;
grant update (updated_at) on shortlists to pragmati_app;  -- FOR UPDATE needs an UPDATE grant on some column (C-09-002 STOP)
grant select on shortlist_decisions to pragmati_app;

-- pragmati_guest ------------------------------------------------------------------------------------------------------

grant select on guest_links, shortlists, shortlist_items to pragmati_guest;
-- The rate limit and "last opened", all set in the one rate-limit statement; this grant is also what lets the guest lock its
-- own link row (FOR UPDATE needs an UPDATE grant on some column). Never revoked_at, expires_at or token_sha256 (C-09-003).
grant update (window_start, window_count, last_used_at) on guest_links to pragmati_guest;
grant insert on shortlist_decisions to pragmati_guest;
grant select (id, tenant_id, pod_id, link_id, item_id, decision, reason, decided_at) on shortlist_decisions
    to pragmati_guest;  -- every column but comment (Q1: a guest never reads a comment back)
grant select (id) on candidates to pragmati_guest;  -- the list, and the policy subqueries; no raw column
grant insert on events to pragmati_guest;
grant select (id) on events to pragmati_guest;  -- emit() does `insert ... returning id`

-- Its own link row, before it knows the pod (the app-side policy needs the pod): permissive, for the guest only.
create policy guest_own_link on guest_links
    to pragmati_guest
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and id = nullif(current_setting('app.guest_link_id', true), '')::uuid);

create policy guest_links_own on guest_links as restrictive
    to pragmati_guest
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and id = nullif(current_setting('app.guest_link_id', true), '')::uuid)
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and id = nullif(current_setting('app.guest_link_id', true), '')::uuid);

create policy guest_shortlists_of_link on shortlists as restrictive
    to pragmati_guest
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and id = (select l.shortlist_id from guest_links l
                      where l.id = nullif(current_setting('app.guest_link_id', true), '')::uuid));

create policy guest_items_of_link on shortlist_items as restrictive
    to pragmati_guest
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and removed_at is null
           and shortlist_id = (select l.shortlist_id from guest_links l
                                where l.id = nullif(current_setting('app.guest_link_id', true), '')::uuid));

create policy guest_decisions_of_link on shortlist_decisions as restrictive
    to pragmati_guest
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and link_id = nullif(current_setting('app.guest_link_id', true), '')::uuid)
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and link_id = nullif(current_setting('app.guest_link_id', true), '')::uuid);

-- The items' candidates (ids only; tenant_and_tier still hides exec_band_L9). The subquery reads shortlist_items as the
-- guest, so its own policy above already limits it to the link's active items.
create policy guest_candidates_of_link on candidates as restrictive
    to pragmati_guest
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and id in (select i.candidate_id from shortlist_items i));

-- Its own events: emit() adds guest_link_id to tenant_context in a guest transaction.
create policy guest_events_of_link on events as restrictive
    to pragmati_guest
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and tenant_context ->> 'guest_link_id' = nullif(current_setting('app.guest_link_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and tenant_context ->> 'guest_link_id' = nullif(current_setting('app.guest_link_id', true), ''));

-- pragmati_masker -----------------------------------------------------------------------------------------------------

-- The candidate ids of the active items of the link named by app.guest_link_id, if that link is unrevoked and unexpired
-- by the database clock. Security definer: it runs as its owner (pragmati_owner, not a superuser), so the masker needs no
-- grant on guest_links or shortlist_items. FORCE RLS applies to the owner too, so their tenant-and-pod policies still
-- filter it: a wrong tenant or pod setting finds no link. Ids only, never raw text. A fixed search_path with pg_temp
-- last (left out, pg_temp is searched first) and schema-qualified tables, so a caller's temp table can't stand in for
-- these (Hoang, C-09-002 STOP); only pragmati_owner may create in public.
create function guest_link_candidates() returns setof uuid
    language sql stable security definer
    set search_path = public, pg_temp
as $$
    select i.candidate_id
      from public.guest_links l
      join public.shortlist_items i on i.shortlist_id = l.shortlist_id and i.removed_at is null
     where l.id = nullif(current_setting('app.guest_link_id', true), '')::uuid
       and l.revoked_at is null
       and l.expires_at > now()
$$;
revoke execute on function guest_link_candidates() from public;
grant execute on function guest_link_candidates() to pragmati_masker;

-- Exactly the raw columns masking._known_values reads (candidates.id also serves the other two tables' policy subqueries).
grant select (id, full_name, email, phone, email_norm, phone_norm, cv_text) on candidates to pragmati_masker;
grant select (candidate_id, email, phone, email_norm, phone_norm) on candidate_sources to pragmati_masker;
grant select (candidate_id, national_id) on hires to pragmati_masker;

-- ANDed with the existing permissive policies: tenant_and_tier hides exec_band_L9 (app.role is 'masker'), and hires keeps
-- its pod rule, so the masker sees what the sharer's preview sees, and only for the link's candidates.
create policy masker_candidates_of_link on candidates as restrictive
    for select to pragmati_masker
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and id in (select guest_link_candidates()));
create policy masker_sources_of_link on candidate_sources as restrictive
    for select to pragmati_masker
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and candidate_id in (select guest_link_candidates()));
create policy masker_hires_of_link on hires as restrictive
    for select to pragmati_masker
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and candidate_id in (select guest_link_candidates()));
