-- 018: erasure (SPEC-14 FR-14-03, 07, 08). The tombstone column and the policy that hides it, scoring_cache tied to its
-- candidate, and pragmati_eraser's grants and policies. The login itself is created by ensure_roles (app/db/migrate.py).

-- The tombstone: an erased row is hidden from every role but the eraser (owner included: FORCE RLS) -------------------
alter table candidates add column erased_at timestamptz;

create policy candidates_not_erased on candidates as restrictive
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')
           and (erased_at is null or current_user = 'pragmati_eraser'))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')
                and (erased_at is null or current_user = 'pragmati_eraser'));

-- Only the eraser deletes personal rows. App and worker held delete here since 002/003; nothing in app/ used it.
revoke delete on candidates, candidate_sources, pod_notes, import_rows from pragmati_app, pragmati_worker;

-- scoring_cache: one candidate per row, so erasure can delete it. Old rows are dropped (a cache: the next run recomputes
-- them; the stand-in costs 0). TRUNCATE, not DELETE: FORCE RLS would make a DELETE with no tenant set remove nothing.
truncate scoring_cache;
alter table scoring_cache add column candidate_id uuid not null;
create index scoring_cache_candidate on scoring_cache (candidate_id);

-- pragmati_eraser: exactly what erase() needs (SPEC-14 Data) -----------------------------------------------------------
grant select, update (full_name, email, phone, email_norm, phone_norm, seniority, available_from, availability, cv_text,
                      skills, erased_at) on candidates to pragmati_eraser;
grant select, delete on candidate_sources, pod_notes, shortlist_decisions, shortlist_items, screening_results,
                        scoring_cache to pragmati_eraser;
grant select, update (raw, edited) on import_rows to pragmati_eraser;
grant select, update (candidate_ids, candidates) on screening_runs to pragmati_eraser;
grant select, update (national_id) on hires to pragmati_eraser;
grant select on submittals to pragmati_eraser;
grant select, update (updated_at) on shortlists to pragmati_eraser;  -- FOR UPDATE needs an UPDATE grant (as 012 for the app)
grant update (updated_at) on screening_results to pragmati_eraser;   -- the same, for the running-screening refusal (rank 8)
grant insert, select (id) on events to pragmati_eraser;              -- emit() inserts with RETURNING id (as 009)

-- Erasure is tenant-wide: every pod, every tier, restricted import rows too. Permissive policies are ORed, so on each table
-- whose public policy is narrower than the tenant this one widens it for the eraser only. scoring_cache, submittals and
-- events already have tenant_only. No 'system' role: app.role means nothing here.
create policy eraser_tenant on candidates          to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on candidate_sources   to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on pod_notes           to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on shortlist_decisions to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on shortlist_items     to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on shortlists          to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on screening_results   to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on screening_runs      to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on hires               to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
create policy eraser_tenant on import_rows         to pragmati_eraser
    using (tenant_id = nullif(current_setting('app.tenant_id', true), ''))
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), ''));
