"""The spend ledger (SPEC-15 FR-15-13, 14, 16, 17, 18): real money, so the cap is checked in the database.

One ledger row for every tenant (one key, one cap): `reserve()` is a single conditional UPDATE on it, so two workers
can't both fit under the cap (the second waits on the row lock, then sees the first's reservation). Each reservation
is also a row of the worker's current tenant (RLS), for settle/release/sweep and their events. Every close is a
conditional UPDATE on the reservation's status, so settle, release and sweep apply at most once between them.
Money is Decimal / numeric, never float, and rounded up to the column's 6 places. None of these functions commits:
the caller's transaction does. Lock order (app/core/locks.py RANKS): scoring reservation → scoring ledger, both reported
to note_locks just before the statement that locks them; inserting a reservation locks none.
"""

from decimal import ROUND_CEILING, Decimal, InvalidOperation

from app import settings
from app.core.events import emit
from app.core.locks import note_locks

LEDGER = ("scoring ledger", "1")

HARD_CAP_USD = Decimal("5.00")
SWEEP_AFTER_MINUTES = 10
CENT_PLACES = Decimal("0.000001")  # numeric(10, 6)


def usd_up(amount: Decimal) -> Decimal:
    """Money as the ledger stores it: 6 places, rounded up."""
    return amount.quantize(CENT_PLACES, rounding=ROUND_CEILING)  # never round money down into a bound


def parse_usd(raw: str | None, name: str) -> Decimal | None:
    """An env amount, or None if unset. Unparsable or negative: ValueError naming the variable (start-up refuses)."""
    if raw is None:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValueError(f"{name} must be a number such as 5.00") from None
    if not value.is_finite() or value < 0:
        raise ValueError(f"{name} must be a number such as 5.00")
    return value


def cap() -> Decimal:
    """min(HARD_CAP_USD, SCORING_CAP_USD). Above the hard cap: ignored with a log line. Unparsable: ValueError (the live
    worker refuses to start)."""
    value = parse_usd(settings.scoring_cap_usd(), "SCORING_CAP_USD")
    if value is None:
        return HARD_CAP_USD
    if value > HARD_CAP_USD:
        print(f"spend: SCORING_CAP_USD is above the hard cap and is ignored; the cap is {HARD_CAP_USD}", flush=True)
        return HARD_CAP_USD
    return value


def daily_cap() -> Decimal:
    """min(cap(), SCORING_DAILY_CAP_USD); unset = cap(), so outside the hosted demo nothing changes (SPEC-22 FR-22-03)."""
    value = parse_usd(settings.scoring_daily_cap_usd(), "SCORING_DAILY_CAP_USD")
    return cap() if value is None else min(value, cap())


def budget(conn) -> tuple[Decimal, Decimal, Decimal]:
    """(spent, reserved, today's spend + holds) through the definer function; today is 0 below migration 038."""
    if conn.execute("select to_regprocedure('scoring_budget_v2()')").fetchone()[0]:
        return tuple(conn.execute("select spent_usd, reserved_usd, day_usd from scoring_budget_v2()").fetchone())
    spent, reserved = conn.execute("select spent_usd, reserved_usd from scoring_budget()").fetchone()
    return spent, reserved, Decimal(0)


def remaining(conn) -> tuple[Decimal, Decimal]:
    """(left in total, left today), never below 0."""
    spent, reserved, today = budget(conn)
    return max(Decimal(0), cap() - spent - reserved), max(Decimal(0), daily_cap() - today)


def worst(request_bytes: int, price_prompt: Decimal, price_completion: Decimal, max_tokens: int = 2000) -> Decimal:
    """A provable upper bound (FR-15-14): a token covers at least one byte, so prompt tokens <= request bytes."""
    return request_bytes * price_prompt + max_tokens * price_completion  # exact; reserve() rounds it up to the column


TODAY = "(now() at time zone 'Asia/Ho_Chi_Minh')::date"  # the day of the daily cap: midnight to midnight, ICT
DAY_SO_FAR = f"(case when day_ict = {TODAY} then day_usd else 0 end)"  # today's spend + holds (0 on a new day)


def reserve(conn, worst_usd: Decimal) -> str | None:
    """Hold worst_usd on the shared ledger if it fits under both caps, total and today's (rolling the day over at
    midnight ICT in the same UPDATE); returns the reservation id, or None (no call)."""
    worst_usd = usd_up(worst_usd)
    note_locks(conn, LEDGER)
    fits = conn.execute(
        f"update scoring_ledger set reserved_usd = reserved_usd + %(w)s, day_usd = {DAY_SO_FAR} + %(w)s, day_ict = {TODAY} "
        f"where id = 1 and spent_usd + reserved_usd + %(w)s <= %(cap)s and {DAY_SO_FAR} + %(w)s <= %(daily)s "
        "returning day_ict",
        {"w": worst_usd, "cap": cap(), "daily": daily_cap()}).fetchone()
    if fits is None:
        return None
    return str(conn.execute(
        "insert into scoring_reservations (tenant_id, worst_usd, day_ict) "
        "values (nullif(current_setting('app.tenant_id', true), ''), %s, %s) returning id", (worst_usd, fits[0])).fetchone()[0])


def settle(conn, reservation_id: str, actual_usd: Decimal | None) -> bool:
    """Count what the call cost (None: no usable usage, so the whole reservation counts) and free the hold. An actual
    above the reservation is counted in full (the caller emits llm_cost_overrun). False if not open (or not ours)."""
    actual = None if actual_usd is None else usd_up(actual_usd)
    note_locks(conn, ("scoring reservation", reservation_id))
    row = conn.execute(
        "update scoring_reservations set status = 'settled', actual_usd = coalesce(%s, worst_usd), "
        "closed_at = clock_timestamp() where id = %s and status = 'open' returning worst_usd, actual_usd, day_ict",
        (actual, reservation_id)).fetchone()
    if row is None:
        return False
    note_locks(conn, LEDGER)
    conn.execute("update scoring_ledger set spent_usd = spent_usd + %(a)s, reserved_usd = reserved_usd - %(w)s, "
                 "day_usd = case when day_ict = %(d)s then greatest(day_usd - %(w)s + %(a)s, 0) else day_usd end where id = 1",
                 {"a": row[1], "w": row[0], "d": row[2]})  # the hold becomes the actual, on its own day only
    return True


def release(conn, reservation_id: str) -> bool:
    """Give the hold back (the call failed before any cost). False if not open (or not ours)."""
    note_locks(conn, ("scoring reservation", reservation_id))
    row = conn.execute(
        "update scoring_reservations set status = 'released', closed_at = clock_timestamp() "
        "where id = %s and status = 'open' returning worst_usd, day_ict", (reservation_id,)).fetchone()
    if row is None:
        return False
    note_locks(conn, LEDGER)
    conn.execute("update scoring_ledger set reserved_usd = reserved_usd - %(w)s, "
                 "day_usd = case when day_ict = %(d)s then greatest(day_usd - %(w)s, 0) else day_usd end where id = 1",
                 {"w": row[0], "d": row[1]})
    return True


def sweep(conn) -> int:
    """Close the current tenant's reservations open for over 10 minutes (a worker that died mid-call): each is counted as
    spent, in full (it may have been billed; FR-15-18, FIX-07), with one scoring_reservation_swept event. Returns how many."""
    stale = "status = 'open' and created_at < clock_timestamp() - make_interval(mins => %s)"
    if not conn.execute(f"select exists (select 1 from scoring_reservations where {stale})", (SWEEP_AFTER_MINUTES,)).fetchone()[0]:
        return 0  # runs every loop for every tenant: an empty pass takes no lock and no transaction id
    note_locks(conn, ("scoring reservation", "stale"))  # every stale one of this tenant; ids unknown until the update
    rows = conn.execute(
        f"update scoring_reservations set status = 'swept', closed_at = clock_timestamp() where {stale} "
        # age_sec is an event count (at most 1,000,000: core/events.py); an older reservation must still be swept
        "returning id, worst_usd, least(extract(epoch from closed_at - created_at)::int, 1000000)", (SWEEP_AFTER_MINUTES,)).fetchall()
    if rows:
        note_locks(conn, LEDGER)
        swept = sum(r[1] for r in rows)  # FIX-07: the worker may have died after sending, so the money counts (fail closed)
        # day_usd is untouched: the hold was already counted on its day at its full worst case
        conn.execute("update scoring_ledger set reserved_usd = reserved_usd - %s, spent_usd = spent_usd + %s where id = 1",
                     (swept, swept))
    for rid, worst_usd, age_sec in rows:
        emit(conn, "scoring_reservation_swept", "worker",
             {"reservation_id": str(rid), "worst_usd": float(worst_usd), "age_sec": age_sec})
    return len(rows)
