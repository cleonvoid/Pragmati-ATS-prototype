-- 010: pragmati_integration sees and writes only roll-off rows in the outbox (C-03-004b). Runs as pragmati_owner.
--
-- 009 granted it select, insert and a few update columns on outbox. RLS's tenant_only policy still let it see every
-- kind in its tenant, hire hand-offs included, so a key it could guess would let it read or requeue one.
-- This policy is RESTRICTIVE and only for that role: it is ANDed with tenant_only, so for pragmati_integration a row must
-- also be a roll-off. The web app and the worker are untouched (the policy doesn't apply to them).
--   USING      → select, the duplicate/dead check (`select … for update`), the requeue update's target rows
--   WITH CHECK → the roll-off insert (enqueue) and the requeue update's new row
-- The tenant clause is repeated so the policy stands on its own (and the tenant-guard test finds it in every policy).

create policy integration_rolloffs_only on outbox
    as restrictive
    for all
    to pragmati_integration
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and kind = 'availability.released'
    )
    with check (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and kind = 'availability.released'
    );
