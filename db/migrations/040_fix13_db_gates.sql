-- 040: FIX-13 (docs/fix/FIX-13.md). Runs as pragmati_owner. (039 is FIX-11's, on its own branch.)
--
-- 1. Only the eraser deletes personal rows (018 revoked DELETE on import_rows from the app and the worker). Deleting an
--    import job cascades to its import_rows (003), so DELETE on import_jobs was the same power by another door. No code
--    deletes an import job.
revoke delete on import_jobs from pragmati_app, pragmati_worker;

-- 2. The send gate also fires when a sent offer's current version changes while it stays 'sent': the new version needs
--    its own approvals (revise sets the status away from 'sent' in the same statement, so that path is unaffected).
create or replace function offers_check_send_approval() returns trigger
    language plpgsql security definer set search_path = public, pg_temp as $$
declare
    v_id uuid;
    v_in_band boolean;
    v_missing int;
begin
    if new.status <> 'sent' or (old.status = 'sent' and new.current_version_no = old.current_version_no) then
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

drop trigger offers_check_send_approval on offers;
create trigger offers_check_send_approval before update of status, current_version_no on offers
    for each row execute function offers_check_send_approval();

-- 3. An offer is accepted only from 'sent'.
create or replace function offers_check_status_transition() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    if new.status is distinct from old.status then
        if new.status = 'accepted' and old.status <> 'sent' then
            raise exception 'an offer is accepted only from sent' using errcode = 'check_violation';
        end if;
        if current_user = 'pragmati_eraser' then
            if not (old.status in ('pending_approval', 'approved', 'sent') and new.status = 'withdrawn') then
                raise exception 'pragmati_eraser may only withdraw open offers' using errcode = 'insufficient_privilege';
            end if;
        elsif not (select rolsuper from pg_roles where rolname = current_user)
              and pg_has_role(current_user, 'pragmati_approver', 'MEMBER') then
            if not (old.status = 'pending_approval' and new.status in ('approved', 'rejected')) then
                raise exception 'pragmati_approver may only approve or reject a pending offer' using errcode = 'insufficient_privilege';
            end if;
        end if;
    end if;
    return new;
end $$;
