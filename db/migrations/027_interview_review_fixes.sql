-- 025: Row 11 review hardening: serialize guest slot picks with per-panelist advisory locks
-- without granting pragmati_guest SELECT on interview_panelists.

create function lock_interview_panelists(p_tenant_id text, p_interview_id uuid) returns void
    language plpgsql security definer set search_path = public, pg_temp as $$
declare
    pk text;
begin
    for pk in
        select ip.panelist_key
          from public.interview_panelists ip
         where ip.tenant_id = p_tenant_id
           and ip.interview_id = p_interview_id
         order by ip.panelist_key
    loop
        perform pg_advisory_xact_lock(hashtext(p_tenant_id), hashtext(pk));
    end loop;
end $$;

revoke all on function lock_interview_panelists(text, uuid) from public;
grant execute on function lock_interview_panelists(text, uuid) to pragmati_app, pragmati_guest;
