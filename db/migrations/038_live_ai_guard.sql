-- 038: guarded live AI on the hosted demo (row 22, SPEC-22 Data).
--
--   * scoring_ledger: day_ict (the ICT date the day figure is for) and day_usd (that day's spend + holds). reserve()
--     rolls the day and checks both caps in its one conditional UPDATE (FR-22-03). No RLS change: worker only, as before.
--   * scoring_reservations.day_ict: the ledger day a hold was counted on, so settle and release adjust today only for
--     today's holds. NULL on older rows (never adjusted).
--   * screening_runs: live_failed_cvs (the streak of distinct CVs with a provider-level failure) and fallback_at (set
--     once, when the streak reaches 3: the rest of the run is scored by the simulator; FR-22-06). The worker may update
--     both; existing tenant/pod RLS covers them.
--   * scoring_budget_v2(): the app's read of the ledger, with today's figure already rolled (0 on a new day).

alter table scoring_ledger
    add column day_ict date not null default (now() at time zone 'Asia/Ho_Chi_Minh')::date,
    add column day_usd numeric(10, 6) not null default 0 check (day_usd >= 0);

alter table scoring_reservations add column day_ict date;

alter table screening_runs
    add column live_failed_cvs uuid[] not null default '{}',
    add column fallback_at timestamptz;

grant update (live_failed_cvs, fallback_at) on screening_runs to pragmati_worker;

-- Definer, fixed search_path with pg_temp last, schema-qualified (as scoring_budget(), 015).
create function scoring_budget_v2() returns table (spent_usd numeric, reserved_usd numeric, day_ict date, day_usd numeric)
    language sql stable security definer
    set search_path = public, pg_temp
    as $$ select l.spent_usd, l.reserved_usd, (now() at time zone 'Asia/Ho_Chi_Minh')::date,
                 case when l.day_ict = (now() at time zone 'Asia/Ho_Chi_Minh')::date then l.day_usd else 0 end
            from public.scoring_ledger l where l.id = 1 $$;
revoke execute on function scoring_budget_v2() from public;
grant execute on function scoring_budget_v2() to pragmati_app, pragmati_worker;
