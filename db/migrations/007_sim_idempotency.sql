-- 007 (C-02-005, Hoang, Dec 4): the PeopleCore simulator answers a repeated Idempotency-Key with the same body by
-- replaying the original result (200, no second worker), and a repeated key with a different body with 409.
-- To tell "same body" from "different body" the simulator keeps the start date too, and the key must be unique.
-- (A new migration, not an edit of 006: a migration is never changed after it has run anywhere.)

alter table sim_peoplecore_workers add column start_date date;   -- null for the seeded workers
create unique index sim_peoplecore_workers_idempotency_key on sim_peoplecore_workers (idempotency_key)
    where idempotency_key is not null;
