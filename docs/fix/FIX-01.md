# FIX-01: an empty tenant setting is accepted as a tenant

**Status:** done  <!-- todo → doing → done -->
**Found:** Dec 4, by C-01-004's `enqueue` test. **Breaks:** CLAUDE.md Rules, "Fail closed" (no tenant context = no rows, never a default).
(`docs/templates/FIX.md` does not exist yet, so this follows the CARD layout.)

## Steps to reproduce
1. On one connection, run a transaction that calls `set_config('app.tenant_id', 'silico', true)` and commit.
2. In the next transaction, set nothing. `current_setting('app.tenant_id', true)` now returns `''`, not NULL
   (the local setting is gone but the name stays known to the session).
3. `insert into events/outbox/candidates (tenant_id, ...) values (current_setting('app.tenant_id', true), ...)`.
   The RLS check is `tenant_id = current_setting(...)`, i.e. `'' = ''`: it passes, and a row with `tenant_id = ''` is written.

## Cause
The policies and `emit()` compared against the raw setting. Nothing in the schema said what a valid tenant is.
The worker reuses one connection across transactions (and so would any pool), so step 2 is normal, not exotic.

## Fix (Hoang's decision, Dec 4)
- Migration `004_tenant_guard.sql`: a `tenants` table; every `tenant_id` column gets a foreign key to it, so an empty or
  unknown tenant can never be written, whatever the code or the role (the superuser seed included).
- Every RLS policy compares against `nullif(current_setting('app.tenant_id', true), '')`: an empty setting behaves
  exactly like an unset one.
- `emit()` uses the same `nullif` as `enqueue`.
- CLAUDE.md Rules: "An empty tenant setting is treated as no tenant; the database refuses rows without a valid tenant."
- A new client now needs a row in `tenants` (a migration) as well as its entry in `app/config/tenants.py`; a test
  fails if the two disagree.

## Tests (`tests/test_tenant_guard.py`), failing before the fix
- every table with a `tenant_id` column has a foreign key to `tenants`; `tenants` matches `TENANTS`;
- every tenant policy uses `nullif(...)`;
- inserting `''`, an unknown tenant or NULL is refused for all ten tables, even as the superuser;
- on a connection where an earlier transaction set the tenant, a new transaction without `SET LOCAL` can't insert into
  `events`, `outbox` or `candidates` (through `emit()`, `enqueue()` or plain SQL), and an unknown tenant can't either.

## Result (Dec 4)
- Before the fix: `tests/test_tenant_guard.py` 20 failed (every `''` and unknown-tenant insert, the FK, the config match and
  the policy checks) and the reuse test showed `emit()` and plain SQL into `events`, `outbox` and `candidates` writing
  rows with no tenant (`enqueue()` was already refused). After: 36 passed.
- Whole suite: 69 failed, 185 passed. The 69 are the same not-yet-built row 01 tests as before; all 144 older tests plus
  the 36 new ones pass.
- `docker compose up` applied 004 to the demo DB (existing data satisfied every foreign key): `tenants` = carbon_bank,
  silico; 10 foreign keys; all 10 policies use `nullif`. `smoke_00.sh` passes.
- Not changed: `pod_id` has the same '' behaviour, but no policy lets it stand in for a tenant; `pod_notes` and the pod
  checks still compare to the raw `app.pod_id`.
