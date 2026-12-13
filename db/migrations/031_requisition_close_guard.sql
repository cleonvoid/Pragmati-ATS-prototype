-- 025: Row 13 review hardening: prevent pragmati_approver from closing a requisition directly in SQL
-- (only pragmati_app may move open -> closed; approvers may only move pending_approval -> open | rejected).

create or replace function requisitions_check_transition() returns trigger
    language plpgsql set search_path = public, pg_temp as $$
begin
    if new.status is distinct from old.status then
        if current_user = 'pragmati_app' then
            if not (old.status = 'open' and new.status = 'closed') then
                raise exception 'pragmati_app may only close an open requisition' using errcode = 'insufficient_privilege';
            end if;
        elsif not (select rolsuper from pg_roles where rolname = current_user)
              and pg_has_role(current_user, 'pragmati_approver', 'MEMBER') then
            if not (old.status = 'pending_approval' and new.status in ('open', 'rejected')) then
                raise exception 'pragmati_approver may only approve or reject a pending requisition' using errcode = 'insufficient_privilege';
            end if;
        end if;
    end if;
    return new;
end $$;
