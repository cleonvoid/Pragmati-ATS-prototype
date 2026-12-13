-- 017: events are append-only for the app and the worker (B-11, SPEC-14 FR-14-01). Both held update and delete since 002
-- and nothing used them. `seed --reset` drops the schema as the owner, which this doesn't touch.

revoke update, delete on events from pragmati_app, pragmati_worker;
