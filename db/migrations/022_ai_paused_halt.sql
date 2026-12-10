-- Row 16 (SPEC-16 FR-16-09, C-16-004): a run paused by the tenant's AI switch is halted with reason ai_paused.
-- 016 limited halted_reason to the provider's two refusals; 021 missed widening it (found at C-16-004, Hoang Dec 10).
-- The values match app/core/events.py HALT_REASONS.
alter table screening_runs drop constraint screening_runs_halted_reason_check;
alter table screening_runs add constraint screening_runs_halted_reason_check
    check (halted_reason in ('provider_auth', 'provider_credit', 'ai_paused'));
