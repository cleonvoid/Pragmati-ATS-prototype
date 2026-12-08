---
paths:
  - "db/**"
  - "app/db/**"
  - "app/seed.py"
  - "tests/conftest.py"
  - "docker-compose.yml"
---

# Database: roles, RLS, migrations

## Roles and RLS
- The app connects as a non-superuser role that does not own the tables, and every tenant table has `FORCE ROW LEVEL SECURITY` (owners and superusers bypass RLS silently otherwise). `tests/test_tenant_guard.py` checks `relforcerowsecurity = true` after all migrations.
- Tenant context is set per transaction with `set_config('app.tenant_id' | 'app.pod_id' | 'app.role', …, true)` (parameterised, like SET LOCAL). Every policy compares against `nullif(current_setting('app.tenant_id', true), '')` (same for `app.pod_id`): an empty setting is no tenant, and no tenant returns zero rows. `emit()` and `enqueue()` do the same.
- Every `tenant_id` column is a foreign key to `tenants`; every pod column is a composite foreign key `(tenant_id, pod)` to `pods`. A new client needs a `tenants` row (a migration) plus its entry in `app/config/tenants.py`; a new pod needs a `pods` row.
- **Scoped by pod in the DB:** `requisitions`, `requisition_decisions`, `shortlists`, `shortlist_items`, `guest_links`, `shortlist_decisions`, `pod_notes`, `hires` (worker-system excepted), `import_row_status` (worker-system excepted), and updates to `import_rows` by the app role (uploading pod only). **Tenant-only by design:** `candidates` (plus the `confidentiality_tier` rule: `exec_band_L9` only for role `hr_exec`), `candidate_sources`, `submittals` (row 03's "active in N other pods" reads other pods' rows), `events`, `import_jobs`, `import_rows` reads, `outbox`, `branches`. Anything "only your pod" on these is a query filter on the session's `app.pod_id`, never a pod id from the request.
- **Worker:** DB role `pragmati_worker`, sets `app.role = 'system'`, which RLS honours only for that DB role (the web app setting it gains nothing) and always within one tenant.
- **Integration:** `POST /v1/erp/events` connects as `pragmati_integration` (`integration_tx`, used by nothing else): only `select`, `insert` on `outbox`, `update` on the columns `outbox.reset` writes, `insert` and `select (id)` on `events`; a restrictive policy limits it to outbox rows of kind `availability.released`. `tests/test_integration_role.py` checks the grants exactly.
- **Guest:** `pragmati_guest`, restrictive RLS to the link's shortlist, no raw CV text or contact column. Raw values for the guest view are read only by `pragmati_masker` (its own short connection), on a valid link's candidates only, via the security-definer `guest_link_candidates()` that only the masker may execute.
- **Approvers:** login roles `pragmati_branch_approver` and `pragmati_risk_approver` (`approver_tx`), members of NOLOGIN `pragmati_approver`, which holds the only grants: requisitions, their decisions, `approval_steps` and `requisition_*` events (restrictive policy, own tenant). Nothing on candidates, CV text, contacts, submittals or hires. The step check compares `approval_steps` (reference table, no RLS) with `current_user` and the requisition's tenant (composite FK), never `app.role` or `app.tenant_id`.
- **Simulators:** `sim_role` touches only `sim_*` tables; the app role has no grants on `sim_*`.
- **Requisition decisions are append-only for every role:** no `update`/`delete`/`truncate` grant, and a trigger refuses UPDATE, DELETE and TRUNCATE for every role including owner and superuser unless triggers are deliberately disabled (KL-10-02). The DB sets `decided_by` (`current_user`), `decided_at` (`clock_timestamp()`) and `requested_by`. Only `seed --reset` (`reset_schema`, drops the schema as superuser) empties it.

## Schema rules
- `hires.national_id` and `branch_code` are nullable (ADR-2026-001); the tenant's `HcmDirectoryPort` adapter decides what it requires.
- One in-progress hire per candidate: partial unique index on `hires (tenant_id, candidate_id)` where status is in `HIRE_IN_PROGRESS` (`app/core/hires.py`; a test compares the constant with the index).
- Contacts: `candidates` keeps email and phone as entered plus `email_norm` / `phone_norm` (unique index on each); `candidate_sources` keeps every board row's contacts as given plus normalized copies (indexed). No hashes.

## Migrations
- **Never edit a migration after it has run on any database; add a new one.** The runner stores each file's SHA-256 in `schema_migrations.checksum` and refuses to start (`MigrationChanged`) if an applied file changed or is gone (`tests/test_migration_checksums.py`). A hook blocks Edit/Write on a migration that exists on local `full-app` or `origin/full-app`. Known limit: a shell edit (`sed -i`, a redirect) isn't blocked; the startup checksum check catches it (`MigrationChanged`).
- **A data backfill lifts FORCE RLS around that statement:** migrations run as the owner, and FORCE RLS makes an update with no tenant set silently change nothing. Wrap it in `alter table … no force row level security;` … `alter table … force row level security;` in the same migration, end with a check that raises if any row is still unfilled (e.g. `do $$ begin if exists (select 1 from hires where pod_id is null) then raise exception 'backfill left hires.pod_id empty'; end if; end $$;`), and test the migration against a DB that already has rows.
- **Migration ceiling:** the runner reads `MIGRATIONS_MAX` (e.g. `010`) and skips any higher-numbered migration. While a feature has unproven migrations, `docker-compose.yml` sets it in the shared environment (every service). `tests/conftest.py` removes it so the test DB has every migration; `tests/test_migration_ceiling.py` fails if it leaks in. The app and the worker log `migrations: ceiling NNN, applied up to NNN` at startup. The feature's PROOF deletes the line (not raises it); `main` never carries a ceiling. A later feature's ceiling is never below a migration the demo DB already runs (now `016`): code from a proven row reads its tables with no guard, so a lower ceiling breaks the demo after a `--reset`. An abandoned feature: `docker compose -p ats-fullapp down -v` and reseed (the one deliberate `-v`).
