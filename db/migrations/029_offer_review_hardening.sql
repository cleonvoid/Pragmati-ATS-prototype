-- 025: Row 12 review hardening:
--   1. Allow pragmati_eraser to withdraw open offers when erasing an unhired candidate (so no 0-salary offer stays open).
--   2. Restrict pragmati_approver status transitions on `offers` to pending_approval -> approved | rejected only
--      (preventing approvers from setting withdrawn/declined directly in SQL).

grant update (status, closed_at) on offers to pragmati_eraser;

create function offers_check_status_transition() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    if new.status is distinct from old.status then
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

create trigger offers_check_status_transition before update of status on offers
    for each row execute function offers_check_status_transition();
