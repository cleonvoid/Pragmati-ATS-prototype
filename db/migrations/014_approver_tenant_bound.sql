-- 014: the approver roles are bound to their tenant for reads and writes too (Hoang, Dec 8, after PROOF-10's note).
--
-- 013 bound an approver's decisions to its login role (approval_steps on current_user), but its reads followed
-- app.tenant_id like every role's, so a session that set app.tenant_id to another tenant could read that tenant's
-- requisitions, decisions and requisition events. These restrictive policies (ANDed with the tenant policies already
-- there) allow a row only if approval_steps gives current_user a step in the row's own tenant. They never read
-- app.tenant_id to grant anything: the login role decides. Each also repeats the permissive tenant clause (ANDed, it can
-- only narrow), as 013's step policy does, so the tenant-guard test finds the nullif form in every policy.

create policy approver_own_tenant_only on requisitions
    as restrictive
    for all
    to pragmati_approver
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from approval_steps s where s.tenant_id = requisitions.tenant_id and s.db_role = current_user))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from approval_steps s where s.tenant_id = requisitions.tenant_id and s.db_role = current_user));

create policy approver_own_tenant_only on requisition_decisions
    as restrictive
    for all
    to pragmati_approver
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from approval_steps s where s.tenant_id = requisition_decisions.tenant_id and s.db_role = current_user))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from approval_steps s where s.tenant_id = requisition_decisions.tenant_id and s.db_role = current_user));

create policy approver_own_tenant_only on events
    as restrictive
    for all
    to pragmati_approver
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from approval_steps s where s.tenant_id = events.tenant_id and s.db_role = current_user))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and exists (select 1 from approval_steps s where s.tenant_id = events.tenant_id and s.db_role = current_user));
