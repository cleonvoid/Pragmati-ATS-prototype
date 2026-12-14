"""Erase one candidate's personal data (SPEC-14 FR-14-02..05, 09): all or nothing, in one pragmati_eraser transaction.

Who may erase is decided by the web layer (tenants.py `erasure_roles`); this module never sees a role it must trust.

Locks, in the one order (.claude/rules/core.md, ranks in app/core/locks.py): its offers (1) → the shortlists holding it (2)
→ their guest links (3) → stale import jobs (6, FIX-09) → its import rows (7) → the candidate (8) → its hires (9) → its
screening results (11) → the runs listing it (14) → its interviews (15). Then the refusals are
checked, before anything changes. Contact values are matched in SQL only: no personal value is read into Python.
A guest request locks its own link row (and a decision holds it through its foreign key), so a guest decision and an
erasure queue up on that row: the later one finds what the first committed (the erasure deletes the decision; the guest
finds no item: 404).

The one retry: rows found before the candidate lock can change while we wait for it (a merge adds an import row or a
contact, a sharer adds the candidate to another shortlist), and those rows come earlier in the order than the candidate.
So they are found again under the candidate lock; if they differ, the transaction is rolled back and run again, and
after MAX_TRIES it gives up with Busy (the web layer answers 409 "busy"), having changed nothing.
"""

import uuid

from psycopg.types.json import Jsonb

from app.core import events
from app.core.events import BOARDS
from app.core.locks import lock_for_update, note_locks
from app.db.session import eraser_tx

# FR-14-04 (T-3): the only raw keys kept in an import row after erasure. Every other key is set to JSON null.
IMPORT_KEEP_KEYS = {"topdev": {"skills", "years_experience"},
                    "itviec": {"ky_nang", "kinh_nghiem_nam"},
                    "linkedin": {"Skills"}}
IMPORT_PERSONAL_KEYS = {
    "topdev": {"topdev_id", "full_name", "email", "phone", "cv_text"},
    "itviec": {"itviec_id", "ho_ten", "email", "so_dien_thoai", "cv_text"},
    "linkedin": {"Profile URL", "First Name", "Last Name", "Email Address", "Phone Number", "Headline", "Summary"},
}
_EMAIL_KEYS = ["email", "Email Address"]
_PHONE_KEYS = ["phone", "so_dien_thoai", "Phone Number"]

# Sources a candidate may have and still be erased here; any other (a client system's own record) → bench_managed.
ERASABLE_SOURCES = sorted(BOARDS | {"seed"})

# Refusal codes (FR-14-05) and their messages; {system} is filled by the web layer from tenants.py.
REFUSAL_MESSAGES = {
    "hire_exists": "Has a hire: personal data stays while the hire is open or done.",
    "bench_managed": "Managed by {system}; erase there.",
    "screening_in_progress": "Screening in progress: try again in a minute.",
    "import_in_progress": "Import in progress: try again in a minute.",
}
BUSY_MESSAGE = "Busy: this candidate changed while erasing. Try again in a minute."
TRIGGERS = {"erase_button", "erase_api", "retention"}
MAX_TRIES = 3
# An import takes seconds; one still `running` after this was left by a worker that died (or whose on_dead failed), and
# would otherwise block every erasure in the tenant for good. An erasure that goes ahead cancels it (FIX-09), so a
# worker coming back never reads it. `queued` always blocks: the worker has not read its file yet.
IMPORT_STALE_MINUTES = 15

# identity.normalize_phone in SQL, for the text in %(t)s's place (kept equal by test_erasure.py).
PHONE_NORM_SQL = """(case
    when left(btrim(t), 1) <> '+' and length(d) = 10 and d like '0%%' then '+84' || substr(d, 2)
    when left(btrim(t), 1) <> '+' and length(d) = 11 and d like '02%%' then '+84' || substr(d, 2)
    when length(d) = 11 and d like '84%%' then '+' || d
    when length(d) = 12 and d like '842%%' then '+' || d
    when left(btrim(t), 1) = '+' and d not like '84%%' and length(d) between 8 and 15 and d not like '0%%' then '+' || d
end)"""

# Unlinked import rows (no candidate_id) whose raw or edited email or phone is one of the candidate's contacts.
_UNLINKED_ROWS = f"""
    with contacts as (
        select email_norm as e, phone_norm as p from candidates where id = %(c)s
        union all
        select email_norm, phone_norm from candidate_sources where candidate_id = %(c)s
    ), vals as (
        select r.id, v.key, regexp_replace(v.value, '^[\\s\\u00a0]+|[\\s\\u00a0]+$', '', 'g') as t,  -- FIX-17: trimmed as str.strip()
               regexp_replace(v.value, '\\D', '', 'g') as d
          from import_rows r
         cross join lateral (values (r.raw), (r.edited)) as doc (j)
         cross join lateral jsonb_each_text(coalesce(doc.j, '{{}}'::jsonb)) as v
         where r.candidate_id is null
    )
    select distinct id::text from vals
     where (key = any(%(email_keys)s) and lower(btrim(t)) in (select e from contacts where e is not null))
        or (key = any(%(phone_keys)s) and {PHONE_NORM_SQL} in (select p from contacts where p is not null))
"""

# Every key not on the row's board's keep list becomes JSON null (an unknown board keeps nothing).
_CLEAR = """coalesce((select jsonb_object_agg(key, case when %(keep)s::jsonb -> j.board ? key then value
                                                     else 'null'::jsonb end)
                        from jsonb_each(r.{col})), '{{}}'::jsonb)"""


class NotFound(Exception):
    """Unknown, another tenant's, or already erased: the caller answers 404."""


class Refused(Exception):
    """FR-14-05: nothing was changed; `code` is one of REFUSAL_MESSAGES."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Busy(Exception):
    """The candidate's rows kept changing while we waited for its lock (MAX_TRIES times); nothing was changed."""


class _Moved(Exception):
    """The candidate's rows changed while we waited for its lock: run the transaction again."""


def erase(tenant_id: str, candidate_id: str, *, trigger: str, actor_pod: str, actor_role: str) -> dict:
    """Erase one candidate (FR-14-03/04) and emit `candidate_erased`. Returns {"erasure_id", "rows": {table: count}}.
    Raises NotFound, Busy, or Refused after writing `candidate_erase_refused` (and nothing else)."""
    if trigger not in TRIGGERS:
        raise ValueError(f"unknown trigger {trigger!r}")
    try:
        cid = str(uuid.UUID(str(candidate_id)))
    except ValueError:
        raise NotFound from None
    for _ in range(MAX_TRIES):
        try:
            with eraser_tx(tenant_id) as conn:
                result = _erase(conn, cid, trigger, actor_pod, actor_role)
        except _Moved:
            continue
        if isinstance(result, str):
            raise Refused(result)
        return result
    raise Busy


def tenant_ids() -> list[str]:
    """Every tenant, for the retention sweep (read as the eraser with no tenant set: `tenants` has no RLS)."""
    with eraser_tx("") as conn:
        return [r[0] for r in conn.execute("select id from tenants order by id")]


def due_for_retention(tenant_id: str, as_of, no_consent_days: int, consent_days: int) -> list[str]:
    """FR-14-10/11: ids of this tenant's candidates whose last activity is older than the rule allows at `as_of`. Read as
    the eraser, the one role that sees every pod's notes, shortlists and hires (migration 020). Ids only."""
    with eraser_tx(tenant_id) as conn:
        return [r[0] for r in conn.execute(
            "select candidate_id::text from candidates_last_activity() "
            "where last_activity < %(t)s - make_interval(days => case when consent_at is null "
            "then %(n)s else %(c)s end) order by 1",
            {"t": as_of, "n": no_consent_days, "c": consent_days})]


def record_sweep(tenant_id: str, counts: dict) -> None:
    """The one `retention_sweep` event of a tenant's sweep (counts only), with the worker's context: no pod, `system`."""
    with eraser_tx(tenant_id) as conn:
        _act_as(conn, "", "system")
        events.emit(conn, "retention_sweep", "retention", counts)


def _related_offers(conn, cid: str) -> list[str]:
    return [r[0] for r in conn.execute("select id::text from offers where candidate_id = %s order by 1", (cid,))]


def _related(conn, cid: str) -> tuple[list[str], list[str], list[str]]:
    """(shortlist ids holding the candidate, their guest link ids, its import row ids: linked or matched by contact),
    each sorted."""
    shortlists = [r[0] for r in conn.execute(
        "select distinct shortlist_id::text from shortlist_items where candidate_id = %s order by 1", (cid,))]
    links = [r[0] for r in conn.execute(
        "select id::text from guest_links where shortlist_id = any(%s::uuid[]) order by 1", (shortlists,))]
    linked = {r[0] for r in conn.execute("select id::text from import_rows where candidate_id = %s", (cid,))}
    unlinked = {r[0] for r in conn.execute(_UNLINKED_ROWS, {"c": cid, "email_keys": _EMAIL_KEYS,
                                                            "phone_keys": _PHONE_KEYS})}
    return shortlists, links, sorted(linked | unlinked)


def _erase(conn, cid: str, trigger: str, actor_pod: str, actor_role: str) -> dict | str:
    """The erasure's result, or a refusal code (its event emitted, nothing else written)."""
    if conn.execute("select 1 from candidates where id = %s and erased_at is null", (cid,)).fetchone() is None:
        raise NotFound
    offer_ids = _related_offers(conn, cid)
    related = _related(conn, cid)
    shortlists, links, import_rows = related
    for offer_id in offer_ids:  # rank 1: before shortlists, links, import rows and candidate
        lock_for_update(conn, offer_id=offer_id)
    for shortlist_id in shortlists:  # every shortlist first, then every link: never a link before a shortlist
        lock_for_update(conn, shortlist_id=shortlist_id)
    for link_id in links:
        lock_for_update(conn, link_id=link_id)
    # FIX-09: an import still running IMPORT_STALE_MINUTES after it started is cancelled below if this erasure goes ahead.
    # Locked here, before the import rows and the candidate, as the worker does (outbox → job → rows → candidate). The
    # WHERE is checked again once the lock is ours: a job the worker resumed meanwhile (fresh started_at) is not taken,
    # and the import_in_progress refusal below sees it.
    stale = [r[0] for r in conn.execute(
        "select id::text from import_jobs where status = 'running' and started_at <= now() - %s * interval '1 minute' "
        "order by id", (IMPORT_STALE_MINUTES,))]
    note_locks(conn, *[("import job", job_id) for job_id in stale])
    stale_jobs = [r[0] for r in conn.execute(
        "select id::text from import_jobs where id = any(%s::uuid[]) and status = 'running' "
        "and started_at <= now() - %s * interval '1 minute' order by id for update", (stale, IMPORT_STALE_MINUTES))]
    for row_id in import_rows:
        lock_for_update(conn, import_row_id=row_id)
    if lock_for_update(conn, candidate_id=cid) is None:
        raise NotFound
    if conn.execute("select erased_at from candidates where id = %s", (cid,)).fetchone()[0] is not None:
        raise NotFound  # erased by the transaction we waited for
    if _related(conn, cid) != related or _related_offers(conn, cid) != offer_ids:
        raise _Moved
    hires = [r[0] for r in conn.execute("select id::text from hires where candidate_id = %s order by id", (cid,))]
    for hire_id in hires:
        lock_for_update(conn, candidate_id=cid, hire_id=hire_id)
    runs = [r[0] for r in conn.execute(
        "select run_id::text from screening_results where candidate_id = %s order by 1", (cid,))]
    note_locks(conn, *[("screening result", f"{run}:{cid}") for run in runs])
    statuses = {r[0] for r in conn.execute(
        "select status from screening_results where candidate_id = %s for update", (cid,))}
    # FIX-09: the runs listing this candidate (rank 14) are updated below; lock them here, before the interviews (15).
    run_ids = [r[0] for r in conn.execute(
        "select id::text from screening_runs where %s::uuid = any(candidate_ids) order by id", (cid,))]
    note_locks(conn, *[("screening run", run_id) for run_id in run_ids])
    conn.execute("select 1 from screening_runs where id = any(%s::uuid[]) order by id for update", (run_ids,))
    interview_ids = [r[0] for r in conn.execute(
        "select id::text from interviews where candidate_id = %s order by id", (cid,))]
    for iv_id in interview_ids:
        lock_for_update(conn, interview_id=iv_id)

    # FR-14-05: refusals, before anything changes. The tenant context names who asked.
    if conn.execute("select 1 from hires where candidate_id = %s and status <> 'cancelled'", (cid,)).fetchone():
        code = "hire_exists"
    elif conn.execute("select 1 from candidate_sources where candidate_id = %s and board <> all(%s)",
                      (cid, ERASABLE_SOURCES)).fetchone():
        code = "bench_managed"
    elif statuses & {"pending", "running"}:
        code = "screening_in_progress"
    elif conn.execute("select 1 from import_jobs where status = 'queued' or (status = 'running' and "
                      "coalesce(started_at > now() - %s * interval '1 minute', true)) limit 1",
                      (IMPORT_STALE_MINUTES,)).fetchone():
        code = "import_in_progress"  # FIX-06: its file may hold this person, and the worker would create them again
    else:
        code = None
    _act_as(conn, actor_pod, actor_role)
    if code:  # returned, not raised, so the transaction commits the refusal event (and only it)
        events.emit(conn, "candidate_erase_refused", trigger, {"candidate_id": cid, "reason": code})
        return code

    if stale_jobs:  # FIX-09: never read again, so the person is not created again (the worker runs queued/running only)
        conn.execute("update import_jobs set status = 'cancelled', error_code = 'cancelled_by_erasure', file_bytes = null, "
                     "finished_at = now() where id = any(%s::uuid[])", (stale_jobs,))
    rows = {}

    def run(table: str, sql: str, params) -> None:
        rows[table] = conn.execute(sql, params).rowcount

    # A fix_queued row becomes discarded, so the worker's fix job skips it (it runs only on fix_queued); its poll status
    # row goes too, so the poll says "not available" rather than "being imported" forever.
    conn.execute("delete from import_row_status where row_id in (select id from import_rows "
                 "where id = any(%s::uuid[]) and status = 'fix_queued')", (import_rows,))
    run("import_rows", f"update import_rows r set raw = {_CLEAR.format(col='raw')}, "
        f"edited = case when r.edited is null then null else {_CLEAR.format(col='edited')} end, "
        "status = case when r.status = 'fix_queued' then 'discarded' else r.status end, "
        "discarded_at = case when r.status = 'fix_queued' then now() else r.discarded_at end "
        "from import_jobs j where j.id = r.job_id and r.id = any(%(ids)s::uuid[])",
        {"keep": Jsonb({board: sorted(keys) for board, keys in IMPORT_KEEP_KEYS.items()}), "ids": import_rows})
    run("candidate_sources", "delete from candidate_sources where candidate_id = %s", (cid,))
    run("pod_notes", "delete from pod_notes where candidate_id = %s", (cid,))
    run("submittal_acknowledgements", "delete from submittal_acknowledgements where candidate_id = %s", (cid,))
    run("interview_client_feedback", "delete from interview_client_feedback where interview_id = any(%s::uuid[])", (interview_ids,))
    run("interview_scorecards", "delete from interview_scorecards where interview_id = any(%s::uuid[])", (interview_ids,))
    run("panelist_bookings", "delete from panelist_bookings where interview_id = any(%s::uuid[])", (interview_ids,))
    if interview_ids:
        conn.execute("update interviews set status = 'cancelled', scheduled_slot_id = null where id = any(%s::uuid[])",
                     (interview_ids,))
    run("interview_slots", "delete from interview_slots where interview_id = any(%s::uuid[])", (interview_ids,))
    run("interview_panelists", "delete from interview_panelists where interview_id = any(%s::uuid[])", (interview_ids,))
    run("interviews", "delete from interviews where id = any(%s::uuid[])", (interview_ids,))
    run("shortlist_decisions", "delete from shortlist_decisions where item_id in "
        "(select id from shortlist_items where candidate_id = %s)", (cid,))
    run("shortlist_items", "delete from shortlist_items where candidate_id = %s", (cid,))
    run("screening_advances", "delete from screening_advances where candidate_id = %s", (cid,))
    run("screening_disagreements", "delete from screening_disagreements where candidate_id = %s", (cid,))
    run("screening_results", "delete from screening_results where candidate_id = %s", (cid,))
    run("scoring_cache", "delete from scoring_cache where candidate_id = %s", (cid,))
    run("screening_runs", "update screening_runs set candidate_ids = array_remove(candidate_ids, %(c)s::uuid), "
        "candidates = greatest(candidates - 1, 0) where %(c)s::uuid = any(candidate_ids)", {"c": cid})
    run("hires", "update hires set national_id = null where candidate_id = %s", (cid,))
    run("offers", "update offers set status = 'withdrawn', closed_at = clock_timestamp(), updated_at = now() "
        "where id = any(%s::uuid[]) and status in ('pending_approval', 'approved', 'sent')", (offer_ids,))
    run("offer_versions", "update offer_versions set base_salary = 0, allowance = 0, clauses = '', erased_at = now() "
        "where offer_id = any(%s::uuid[]) and erased_at is null", (offer_ids,))
    run("candidates", "update candidates set full_name = '', email = null, phone = null, email_norm = null, "
        "phone_norm = null, seniority = null, available_from = null, availability = null, cv_text = '', "
        "skills = '{}', erased_at = now() where id = %s", (cid,))
    erasure_id = str(uuid.uuid4())
    events.emit(conn, "candidate_erased", trigger, {"candidate_id": cid, "erasure_id": erasure_id, "rows": rows})
    return {"erasure_id": erasure_id, "rows": rows}


def _act_as(conn, pod: str, role: str) -> None:
    """The event's tenant context says who asked (D8). The eraser's own policies read neither setting."""
    conn.execute("select set_config('app.pod_id', %s, true), set_config('app.role', %s, true)", (pod, role))
