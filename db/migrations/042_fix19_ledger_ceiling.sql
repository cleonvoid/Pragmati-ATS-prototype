-- 042: FIX-19 (docs/fix/FIX-19.md). Runs as pragmati_owner.
--
-- The absolute ceiling (015) was a CHECK on spent + reserved <= 9.99, so settling a billed overrun near it raised and
-- rolled back: the outbox row retried (spending again) and the sweep later counted only the hold. A database ceiling
-- that refuses what was already billed protects nothing. Now it refuses only a new hold that would cross it (reserve()
-- is the one statement that raises reserved_usd); counting money spent is never refused. reserve() also checks the
-- caps itself, so a ledger above them takes no new hold.
alter table scoring_ledger drop constraint scoring_ledger_absolute_ceiling;

create function scoring_ledger_ceiling() returns trigger
    language plpgsql
    set search_path = public, pg_temp
as $$
begin
    if new.reserved_usd > old.reserved_usd and new.spent_usd + new.reserved_usd > 9.99 then
        raise exception 'a hold may not take the scoring ledger above 9.99'
            using errcode = 'check_violation';
    end if;
    return new;
end
$$;
revoke execute on function scoring_ledger_ceiling() from public;

create trigger scoring_ledger_ceiling before update on scoring_ledger
    for each row execute function scoring_ledger_ceiling();
