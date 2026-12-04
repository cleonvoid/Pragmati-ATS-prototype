-- 009: pragmati_integration, the DB role POST /v1/erp/events connects as (C-03-004b). Runs as pragmati_owner.
-- The role itself is created by app/db/migrate.py (ensure_roles), like the other login roles; here are its only grants.
--
-- The route does one short transaction: enqueue the roll-off (insert into outbox), or, for an event id it already has,
-- read that row (the duplicate and dead checks) and, if it is dead, reset it and emit rolloff_requeued.
-- No grant on candidates, candidate_sources, submittals, hires, pod_notes, import_*, branches or sim_*.
-- RLS still applies (FORCE; the policies are for all roles), so it sees one tenant's outbox rows only.

grant select, insert on outbox to pragmati_integration;
-- outbox.reset writes these. `select ... for update` also needs an UPDATE grant on at least one column.
grant update (status, attempts, last_error, next_try_at, updated_at) on outbox to pragmati_integration;

grant insert on events to pragmati_integration;
grant select (id) on events to pragmati_integration;  -- emit() does `insert ... returning id`
