-- 020: row 14, part 1 (C-14-007): each candidate's last activity (SPEC-14 FR-14-11), for the retention sweep. Runs as
-- pragmati_owner. Part 2 (C-14-008) adds dashboard_counts().
--
-- Security invoker: it sees what the caller's RLS shows. The sweep calls it as pragmati_eraser, the one role that sees
-- every pod's notes, shortlist items, screening results and hires of the tenant (018). The worker can't: it would miss a
-- note or a shortlist and erase a candidate who is still being worked on. Ids and timestamps only, never a value.
create function candidates_last_activity()
    returns table (candidate_id uuid, consent_at timestamptz, last_activity timestamptz)
    language sql stable security invoker
    set search_path = public, pg_temp
as $$
    select c.id, c.consent_at,
           greatest(c.created_at, c.updated_at,
                    (select max(s.seen_at) from public.candidate_sources s where s.candidate_id = c.id),
                    (select max(n.created_at) from public.pod_notes n where n.candidate_id = c.id),
                    (select max(greatest(m.created_at, m.contacted_at, m.updated_at))
                       from public.submittals m where m.candidate_id = c.id),
                    (select max(i.added_at) from public.shortlist_items i where i.candidate_id = c.id),
                    (select max(r.updated_at) from public.screening_results r where r.candidate_id = c.id),
                    (select max(h.updated_at) from public.hires h where h.candidate_id = c.id))
      from public.candidates c
     where c.tenant_id = nullif(current_setting('app.tenant_id', true), '')
       and c.erased_at is null
$$;
revoke execute on function candidates_last_activity() from public;
grant execute on function candidates_last_activity() to pragmati_eraser;

-- The sweep covers every tenant (FR-14-10) but app/core never reads app/config: it reads the tenant ids here, as the
-- eraser. `tenants` has no RLS (reference table); ids only.
grant select (id) on tenants to pragmati_eraser;
