-- 032: FIX-06 (docs/fix/FIX-06.md). Runs as pragmati_owner.
--
-- 3. Last activity (SPEC-14 FR-14-11) also counts offers and interviews (rows 11, 12 came after 020): the retention
--    sweep erased a candidate idle for 400 days whose offer or interview had changed last week. Same function, two more
--    sources; security invoker as before (the sweep calls it as pragmati_eraser, which reads both tables tenant-wide).
create or replace function candidates_last_activity()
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
                    (select max(h.updated_at) from public.hires h where h.candidate_id = c.id),
                    (select max(o.updated_at) from public.offers o where o.candidate_id = c.id),
                    (select max(v.updated_at) from public.interviews v where v.candidate_id = c.id))
      from public.candidates c
     where c.tenant_id = nullif(current_setting('app.tenant_id', true), '')
       and c.erased_at is null
$$;

-- 11. Erasure refuses while an import of the tenant is queued or running (import_in_progress): the eraser reads the job's
--     status (019 gave it id and board only). import_jobs' tenant_only policy already covers every role.
grant select (status) on import_jobs to pragmati_eraser;

-- 17. The two panelist helpers of 026 run as the owner and were executable by every role (never revoked from public,
--     unlike every other definer function). Only the panelist policies call them, as the panelist.
revoke execute on function panelist_assigned_interviews(text, text) from public;
revoke execute on function panelist_has_submitted(uuid, text, text) from public;
grant execute on function panelist_assigned_interviews(text, text) to pragmati_panelist;
grant execute on function panelist_has_submitted(uuid, text, text) to pragmati_panelist;
