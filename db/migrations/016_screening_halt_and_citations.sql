-- 016: screening after C-15-003 and C-15-005 (SPEC-15 change logs): a third citation count, and a run halted by the
-- provider (401 provider_auth, 402 provider_credit). 015 had run on the test DB, so this is a new migration.

alter table screening_results
    add column citations_bad_length int not null default 0 check (citations_bad_length >= 0);

alter table screening_runs
    add column halted_reason text check (halted_reason in ('provider_auth', 'provider_credit'));

grant update (halted_reason) on screening_runs to pragmati_worker;
