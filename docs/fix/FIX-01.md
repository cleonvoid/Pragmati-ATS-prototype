# FIX-01: an empty tenant (or pod) setting is accepted as a tenant (or pod)

**Status:** done  <!-- todo → doing → done -->
**Found:** Dec 4, by C-01-004's `enqueue` test. **Breaks:** CLAUDE.md Rules, "Fail closed" (no tenant context = no rows, never a default).
(Layout: `docs/templates/FIX.md`, added with the pod extension below.)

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

## Extension to pods (Hoang's decision, Dec 4)
`app.pod_id` reads back as `''` the same way, and the `pod_notes` policy compared `pod_id = current_setting('app.pod_id', true)`,
so on a reused connection that forgot the pod a note could be filed under a blank pod, visible only to other blank-pod
sessions (the worker). A blank pod is the same hole in the "notes don't leak" demo. (A side review spotted it.)
- Migration `005_pod_guard.sql`: a `pods` table (`tenant_id`, `pod_id`; `cb-ta`, `pod-a`, `pod-b`, `pod-c`) and a composite
  foreign key `(tenant_id, pod)` → `pods` on `pod_notes.pod_id`, `submittals.pod_id` and `import_jobs.uploaded_by_pod`: a
  blank, unknown or other-tenant pod can't be written, whatever the role.
- The only pod policy (`pod_notes`) compares against `nullif(current_setting('app.pod_id', true), '')`.
  `submittals` and `import_jobs` store a pod but their policies are tenant-only, so they only get the foreign key.
- A new pod needs a `pods` row (a migration) as well as its entry in `app/config/tenants.py`.
- Tests (`tests/test_pod_guard.py`): every pod column has a composite foreign key; `pods` matches the config; the pod
  policy uses `nullif`; a blank, unknown or other-tenant pod is refused for all three tables, even as the superuser; a
  reused connection that forgot the pod can't write a blank-pod note, submittal or import job; a note can't be filed
  under another pod, another tenant's pod, or a pod that belongs to the other tenant.

## Result (Dec 4, tenants)
- Before the fix: `tests/test_tenant_guard.py` 20 failed (every `''` and unknown-tenant insert, the FK, the config match and
  the policy checks) and the reuse test showed `emit()` and plain SQL into `events`, `outbox` and `candidates` writing
  rows with no tenant (`enqueue()` was already refused). After: 36 passed.
- Whole suite: 69 failed, 185 passed. The 69 are the same not-yet-built row 01 tests as before; all 144 older tests plus
  the 36 new ones pass.
- `docker compose up` applied 004 to the demo DB (existing data satisfied every foreign key): `tenants` = carbon_bank,
  silico; 10 foreign keys; all 10 policies use `nullif`. `smoke_00.sh` passes.
- Not changed: `pod_id` has the same '' behaviour, but no policy lets it stand in for a tenant; `pod_notes` and the pod
  checks still compare to the raw `app.pod_id`.

## Result (Dec 4, pods)
- Before: `tests/test_pod_guard.py` showed a reused connection that forgot the pod writing a blank-pod `pod_notes`,
  `submittals` and `import_jobs` row, and `silico` + `cb-ta` (a pod of the other tenant) accepted as one's own pod.
  12 of the 15 superuser cases failed (the 3 NULL ones were already refused by NOT NULL), plus the config, foreign-key
  and policy checks: 17 failed.
- After: 57 passed in `test_pod_guard.py` + `test_tenant_guard.py`. Whole suite 69 failed, 206 passed; the 69 are the
  same unbuilt row 01 tests, and all 165 older tests pass.
- `docker compose up` applied 005 to the demo DB: `pods` = cb-ta, pod-a, pod-b, pod-c; 3 composite foreign keys;
  the `pod_notes` policy uses `nullif`. `smoke_00.sh` passes.
- `pods`, like `tenants`, is a reference table: no grants for the app roles and no RLS, so the guard tests treat it
  separately from tenant data tables (its `tenant_id` is still a foreign key to `tenants`).
- Not changed: `events.tenant_context.pod_id` is JSON, not a column, so it has no foreign key (it is display telemetry,
  redacted per viewer by C-01-013).
