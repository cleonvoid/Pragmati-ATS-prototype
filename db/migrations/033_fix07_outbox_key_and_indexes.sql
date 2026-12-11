-- 033: FIX-07 (docs/fix/FIX-07.md). Runs as pragmati_owner.
--
-- 12. An outbox key is unique per tenant, not across tenants: the same ERP event id (or any key) in a second tenant was
--     answered "duplicate" and dropped, and told that tenant the key existed elsewhere. outbox.enqueue's conflict target
--     changes with it.
alter table outbox drop constraint outbox_idempotency_key_key;
alter table outbox add constraint outbox_tenant_idempotency_key unique (tenant_id, idempotency_key);

-- 19. Lookups by candidate (the retention sweep's last activity, every erasure, their foreign-key checks) scanned whole
--     tables: these had no index led by candidate_id (submittals only partial ones, screening_results its key by run).
create index candidate_sources_candidate on candidate_sources (candidate_id);
create index pod_notes_candidate on pod_notes (candidate_id);
create index shortlist_items_candidate on shortlist_items (candidate_id);
create index submittals_candidate on submittals (candidate_id);
create index screening_results_candidate on screening_results (candidate_id);
