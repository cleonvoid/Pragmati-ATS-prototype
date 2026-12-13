-- 041: FIX-15 (docs/fix/FIX-15.md). Runs as pragmati_owner.
--
-- Last activity (SPEC-14 FR-14-11) also counts the rows a decision, a scorecard, feedback, a slot, an offer sign-off, a
-- disagreement, an acknowledgement or an advance writes: none of them touches its parent's timestamps, so the retention
-- sweep erased a candidate a client had approved last week. Same function, eight more sources; security invoker as before.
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
                    (select max(d.decided_at) from public.shortlist_decisions d
                       join public.shortlist_items i on i.id = d.item_id where i.candidate_id = c.id),
                    (select max(r.updated_at) from public.screening_results r where r.candidate_id = c.id),
                    (select max(x.created_at) from public.screening_disagreements x where x.candidate_id = c.id),
                    (select max(a.created_at) from public.screening_advances a where a.candidate_id = c.id),
                    (select max(k.created_at) from public.submittal_acknowledgements k where k.candidate_id = c.id),
                    (select max(h.updated_at) from public.hires h where h.candidate_id = c.id),
                    (select max(o.updated_at) from public.offers o where o.candidate_id = c.id),
                    (select max(od.decided_at) from public.offer_decisions od
                       join public.offers o on o.id = od.offer_id where o.candidate_id = c.id),
                    (select max(v.updated_at) from public.interviews v where v.candidate_id = c.id),
                    (select max(greatest(sc.submitted_at, f.submitted_at, sl.created_at, sl.decided_at))
                       from public.interviews v
                       left join public.interview_scorecards sc on sc.interview_id = v.id
                       left join public.interview_client_feedback f on f.interview_id = v.id
                       left join public.interview_slots sl on sl.interview_id = v.id
                      where v.candidate_id = c.id))
      from public.candidates c
     where c.tenant_id = nullif(current_setting('app.tenant_id', true), '')
       and c.erased_at is null
$$;

-- The sweep reads offer sign-offs as the eraser, tenant-wide (it sets no pod). Read only: the eraser never writes them.
grant select (tenant_id, offer_id, decided_at) on offer_decisions to pragmati_eraser;
create policy eraser_tenant on offer_decisions for select to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
