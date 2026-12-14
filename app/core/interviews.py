"""Client-neutral interview scheduling, blind scorecards, and guest-link client feedback (row 11, SPEC-11).

Zero client names or client-system names live here (tests/test_no_core_branching.py).
All timestamps are stored in UTC (timestamptz) and formatted per party via stdlib zoneinfo.
Double-booking prevention is enforced by Postgres exclusion constraint `panelist_bookings_no_overlap` (SQLSTATE 23P01);
this module catches ExclusionViolation inside a savepoint, emits `interview_slot_conflict`, and raises SlotConflict.
"""

from datetime import datetime, timezone
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from psycopg import errors

from app.core import events
from app.core.events import (
    INTERVIEW_ACTORS,
    INTERVIEW_RECOMMENDATIONS,
    INTERVIEW_SLOT_REASONS,
    INTERVIEW_TERMINAL_STATUSES,
)
from app.core.locks import lock_for_update

COMMON_TIMEZONES = (
    "Asia/Ho_Chi_Minh",
    "America/New_York",
    "America/Los_Angeles",
    "Europe/London",
    "Europe/Berlin",
    "Asia/Singapore",
    "UTC",
)

RECOMMENDATION_LABELS = {
    "strong_yes": "Strong yes",
    "yes": "Yes",
    "no": "No",
    "strong_no": "Strong no",
}

REASON_LABELS = {
    "candidate_no_show": "Candidate no-show",
    "panelist_no_show": "Panelist no-show",
    "panelist_cancelled": "Panelist cancelled",
    "client_rescheduled": "Client rescheduled",
    "candidate_rescheduled": "Candidate rescheduled",
    "recruiter_rescheduled": "Recruiter rescheduled",
    "other": "Other",
}

MAX_COMMENT_CHARS = 500
MAX_SLOT_MINUTES = 480


class InterviewNotFound(Exception):
    """Interview, candidate, shortlist item or slot does not exist or is hidden by RLS."""


class InvalidInput(Exception):
    """Caller passed malformed input (bad timezone, time range, score, code or comment length)."""


class SlotConflict(Exception):
    """A panelist is already booked during that window, or the slot is no longer offered."""


class InvalidState(Exception):
    """The interview's current state does not allow this transition."""


class DuplicateScorecard(Exception):
    """This panelist has already submitted a scorecard for this interview."""


def _uuid(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise InterviewNotFound from None


def parse_tz(tz_name: str | None, fallback: str = "Asia/Ho_Chi_Minh") -> ZoneInfo:
    name = (tz_name or "").strip() or fallback
    if len(name) > 64:
        raise InvalidInput("Unknown timezone.")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        raise InvalidInput(f"Unknown timezone: {name}") from None


def parse_slot_times(starts_at: str, ends_at: str, tz_name: str) -> tuple[datetime, datetime, int]:
    """Parse start/end ISO strings in `tz_name` (if naive) and return UTC-aware datetimes + duration minutes."""
    tz = parse_tz(tz_name)
    try:
        s = datetime.fromisoformat((starts_at or "").strip())
        e = datetime.fromisoformat((ends_at or "").strip())
    except ValueError:
        raise InvalidInput("Enter valid start and end dates and times.") from None
    if s.tzinfo is None:
        s = s.replace(tzinfo=tz)
    if e.tzinfo is None:
        e = e.replace(tzinfo=tz)
    s_utc = s.astimezone(timezone.utc)
    e_utc = e.astimezone(timezone.utc)
    minutes = int((e_utc - s_utc).total_seconds() // 60)
    if e_utc <= s_utc or minutes < 1 or minutes > MAX_SLOT_MINUTES:
        raise InvalidInput("End time must be after start time (up to 8 hours).")
    return s_utc, e_utc, minutes


def format_slot(starts_at: datetime, ends_at: datetime, tz_name: str) -> str:
    """Render a UTC slot range in the viewer's IANA timezone, including DST abbreviation."""
    tz = parse_tz(tz_name)
    s = starts_at.astimezone(tz)
    e = ends_at.astimezone(tz)
    abbr = s.tzname() or tz.key
    if s.date() == e.date():
        return f"{s.strftime('%Y-%m-%d %H:%M')}–{e.strftime('%H:%M')} {abbr}"
    return f"{s.strftime('%Y-%m-%d %H:%M')} – {e.strftime('%Y-%m-%d %H:%M')} {abbr}"


def _clean_rubric(role_fit, problem_solving, communication, recommendation: str, comment: str | None) -> tuple[int, int, int, str, str | None]:
    scores = []
    for raw in (role_fit, problem_solving, communication):
        try:
            val = int(raw)
        except (TypeError, ValueError):
            raise InvalidInput("Each rating must be between 1 and 5.") from None
        if val < 1 or val > 5:
            raise InvalidInput("Each rating must be between 1 and 5.")
        scores.append(val)
    rec = (recommendation or "").strip()
    if rec not in INTERVIEW_RECOMMENDATIONS:
        raise InvalidInput("Pick a valid recommendation.")
    clean_comment = (comment or "").strip() or None
    if clean_comment is not None and len(clean_comment) > MAX_COMMENT_CHARS:
        raise InvalidInput(f"Comment can be at most {MAX_COMMENT_CHARS} characters.")
    return scores[0], scores[1], scores[2], rec, clean_comment


def list_panelists(conn: psycopg.Connection, tenant_id: str) -> list[dict]:
    rows = conn.execute(
        "select panelist_key, display_label from panelists where tenant_id = %s order by panelist_key",
        (tenant_id,),
    ).fetchall()
    return [{"panelist_key": r[0], "display_label": r[1]} for r in rows]


def create_interview(
    conn: psycopg.Connection,
    *,
    tenant_id: str,
    pod_id: str,
    candidate_id: str,
    title: str,
    shortlist_item_id: str | None = None,
    requisition_id: str | None = None,
    panelist_keys: list[str] | tuple[str, ...] = (),
    default_timezone: str = "Asia/Ho_Chi_Minh",
) -> dict:
    cid = _uuid(candidate_id)
    if cid is None:
        raise InvalidInput("Candidate is required.")
    clean_title = (title or "").strip()
    if not (1 <= len(clean_title) <= 120):
        raise InvalidInput("Title must be between 1 and 120 characters.")
    tz = parse_tz(default_timezone)
    item_id = _uuid(shortlist_item_id)
    req_id = _uuid(requisition_id)

    # FIX-21: the requisition (rank 0) first, as starting a run does: the interview row takes a key-share lock on it.
    if req_id is not None:
        lock_for_update(conn, requisition_id=req_id)

    # Validate shortlist item (lock shortlist at rank 2 before candidate at rank 8).
    if item_id is not None:
        sl_row = conn.execute(
            "select shortlist_id::text, candidate_id::text from shortlist_items where id = %s and removed_at is null",
            (item_id,),
        ).fetchone()
        if sl_row is None or sl_row[1] != cid:
            raise InterviewNotFound("Shortlist item not found for this candidate.")
        lock_for_update(conn, shortlist_id=sl_row[0])

    if lock_for_update(conn, candidate_id=cid) is None:
        raise InterviewNotFound("Candidate not found.")

    if req_id is not None:
        if conn.execute("select 1 from requisitions where id = %s", (req_id,)).fetchone() is None:
            raise InterviewNotFound("Requisition not found.")

    unique_keys = list(dict.fromkeys(k.strip() for k in panelist_keys if k and k.strip()))
    if len(unique_keys) > 10:
        raise InvalidInput("Too many panelists selected.")
    if unique_keys:
        valid = {r[0] for r in conn.execute(
            "select panelist_key from panelists where tenant_id = %s and panelist_key = any(%s)",
            (tenant_id, unique_keys),
        )}
        if set(unique_keys) != valid:
            raise InvalidInput("Unknown panelist selected.")

    iv_id = str(conn.execute(
        "insert into interviews (tenant_id, pod_id, candidate_id, shortlist_item_id, requisition_id, title, default_timezone) "
        "values (%s, %s, %s, %s, %s, %s, %s) returning id",
        (tenant_id, pod_id, cid, item_id, req_id, clean_title, tz.key),
    ).fetchone()[0])

    for pk in unique_keys:
        conn.execute(
            "insert into interview_panelists (tenant_id, pod_id, interview_id, panelist_key) values (%s, %s, %s, %s)",
            (tenant_id, pod_id, iv_id, pk),
        )

    events.emit(conn, "interview_created", "interview_create", {
        "interview_id": iv_id,
        "candidate_id": cid,
        "panelist_count": len(unique_keys),
        "has_shortlist_item": item_id is not None,
    })
    return {"id": iv_id, "candidate_id": cid, "title": clean_title, "status": "offered", "default_timezone": tz.key}


def offer_slot(
    conn: psycopg.Connection,
    *,
    tenant_id: str,
    interview_id: str,
    starts_at: str,
    ends_at: str,
    tz_name: str,
    offered_by_role: str,
) -> dict:
    iid = _uuid(interview_id)
    if iid is None:
        raise InterviewNotFound
    s_utc, e_utc, minutes = parse_slot_times(starts_at, ends_at, tz_name)
    lock_for_update(conn, interview_id=iid)
    iv = conn.execute("select pod_id, status from interviews where id = %s", (iid,)).fetchone()
    if iv is None:
        raise InterviewNotFound
    pod_id, iv_status = iv
    if iv_status in ("completed", "cancelled"):
        raise InvalidState("Cannot offer slots on a closed interview.")

    slot_id = str(conn.execute(
        "insert into interview_slots (tenant_id, pod_id, interview_id, starts_at, ends_at, offered_by_role) "
        "values (%s, %s, %s, %s, %s, %s) returning id",
        (tenant_id, pod_id, iid, s_utc, e_utc, offered_by_role),
    ).fetchone()[0])
    if iv_status in ("reschedule_requested", "no_show"):
        conn.execute("update interviews set status = 'offered', updated_at = now() where id = %s", (iid,))
    events.emit(conn, "interview_slot_offered", "interview_slot_offer", {
        "interview_id": iid, "slot_id": slot_id, "duration_minutes": minutes,
    })
    return {"id": slot_id, "interview_id": iid, "starts_at": s_utc, "ends_at": e_utc, "status": "offered"}


def pick_slot(
    conn: psycopg.Connection,
    *,
    tenant_id: str,
    interview_id: str,
    slot_id: str,
    actor: str,
    decided_by_role: str | None = None,
) -> dict:
    if actor not in INTERVIEW_ACTORS:
        raise InvalidInput("Unknown actor.")
    iid = _uuid(interview_id)
    sid = _uuid(slot_id)
    if iid is None or sid is None:
        raise InterviewNotFound

    lock_for_update(conn, interview_id=iid)
    iv = conn.execute("select status from interviews where id = %s", (iid,)).fetchone()
    if iv is None:
        raise InterviewNotFound
    if iv[0] in ("completed", "cancelled", "scheduled"):
        raise SlotConflict("This interview already has a scheduled or closed slot.")

    slot = conn.execute(
        "select status, starts_at, ends_at from interview_slots where id = %s and interview_id = %s",
        (sid, iid),
    ).fetchone()
    if slot is None:
        raise InterviewNotFound
    if slot[0] != "offered":
        raise SlotConflict("This slot is no longer available to pick.")

    # Serialize concurrent bookings per (tenant, panelist_key) in sorted order for ALL callers (including guests,
    # via SECURITY DEFINER lock_interview_panelists so pragmati_guest needs no SELECT on interview_panelists).
    conn.execute("select lock_interview_panelists(%s, %s)", (tenant_id, iid))

    stored_role = decided_by_role or actor
    try:
        with conn.transaction():  # savepoint: ExclusionViolation rolls back only the slot/interview writes
            conn.execute(
                "update interview_slots set status = 'scheduled', decided_by_role = %s, decided_at = now() where id = %s",
                (stored_role, sid),
            )
            conn.execute(
                "update interview_slots set status = 'superseded', decided_by_role = %s, decided_at = now() "
                "where interview_id = %s and id <> %s and status = 'offered'",
                (stored_role, iid, sid),
            )
            conn.execute(
                "update interviews set status = 'scheduled', scheduled_slot_id = %s, updated_at = now() where id = %s",
                (sid, iid),
            )
    except errors.ExclusionViolation:
        events.emit(conn, "interview_slot_conflict", "interview_slot_pick", {
            "interview_id": iid, "slot_id": sid, "reason_code": "panelist_double_booked",
        })
        raise SlotConflict("Panelist already booked during that time.") from None

    events.emit(conn, "interview_slot_picked", "interview_slot_pick", {
        "interview_id": iid, "slot_id": sid, "actor": actor,
    })
    return {"interview_id": iid, "slot_id": sid, "status": "scheduled", "starts_at": slot[1], "ends_at": slot[2]}


def reschedule(
    conn: psycopg.Connection,
    *,
    tenant_id: str,
    interview_id: str,
    reason_code: str,
    actor: str,
) -> dict:
    if actor not in INTERVIEW_ACTORS:
        raise InvalidInput("Unknown actor.")
    reason = (reason_code or "").strip()
    if reason not in INTERVIEW_SLOT_REASONS:
        raise InvalidInput("Pick a valid reschedule reason.")
    iid = _uuid(interview_id)
    if iid is None:
        raise InterviewNotFound

    lock_for_update(conn, interview_id=iid)
    iv = conn.execute("select status, scheduled_slot_id::text from interviews where id = %s", (iid,)).fetchone()
    if iv is None:
        raise InterviewNotFound
    if iv[0] != "scheduled" or not iv[1]:
        raise InvalidState("Only a scheduled interview can be rescheduled.")
    old_slot_id = iv[1]

    conn.execute(
        "update interviews set status = 'reschedule_requested', scheduled_slot_id = null, updated_at = now() where id = %s",
        (iid,),
    )
    conn.execute(
        "update interview_slots set status = 'rescheduled', reason_code = %s, decided_by_role = %s, decided_at = now() "
        "where id = %s",
        (reason, actor, old_slot_id),
    )
    has_offered = conn.execute(
        "select 1 from interview_slots where interview_id = %s and status = 'offered' limit 1", (iid,)
    ).fetchone() is not None
    next_status = "offered" if has_offered else "reschedule_requested"
    if next_status != "reschedule_requested":
        conn.execute("update interviews set status = %s, updated_at = now() where id = %s", (next_status, iid))

    events.emit(conn, "interview_rescheduled", "interview_reschedule", {
        "interview_id": iid, "slot_id": old_slot_id, "reason_code": reason, "actor": actor,
    })
    return {"interview_id": iid, "slot_id": old_slot_id, "status": next_status, "reason_code": reason}


def set_status(
    conn: psycopg.Connection,
    *,
    tenant_id: str,
    interview_id: str,
    status: str,
    reason_code: str | None = None,
    actor: str = "recruiter",
) -> dict:
    clean_status = (status or "").strip()
    if clean_status not in INTERVIEW_TERMINAL_STATUSES:
        raise InvalidInput("Unknown interview status.")
    reason = (reason_code or "").strip() or None
    if clean_status in ("no_show", "cancelled"):
        if reason not in INTERVIEW_SLOT_REASONS:
            raise InvalidInput("Pick a valid reason.")
    elif reason is not None and reason not in INTERVIEW_SLOT_REASONS:
        raise InvalidInput("Pick a valid reason.")

    iid = _uuid(interview_id)
    if iid is None:
        raise InterviewNotFound
    lock_for_update(conn, interview_id=iid)
    iv = conn.execute("select status, scheduled_slot_id::text from interviews where id = %s", (iid,)).fetchone()
    if iv is None:
        raise InterviewNotFound
    cur_status, active_slot_id = iv
    if cur_status in ("completed", "cancelled"):
        raise InvalidState("This interview is already closed.")
    if clean_status in ("completed", "no_show") and not active_slot_id:
        raise InvalidState("Only a scheduled interview can be marked completed or no-show.")

    conn.execute(
        "update interviews set status = %s, scheduled_slot_id = null, updated_at = now() where id = %s",
        (clean_status, iid),
    )
    if active_slot_id:
        conn.execute(
            "update interview_slots set status = %s, reason_code = %s, decided_by_role = %s, decided_at = now() where id = %s",
            (clean_status, reason, actor, active_slot_id),
        )
    if clean_status == "cancelled":
        conn.execute(
            "update interview_slots set status = 'cancelled', reason_code = %s, decided_by_role = %s, decided_at = now() "
            "where interview_id = %s and status = 'offered'",
            (reason, actor, iid),
        )

    props = {"interview_id": iid, "status": clean_status}
    if active_slot_id:
        props["slot_id"] = active_slot_id
    if reason:
        props["reason_code"] = reason
    events.emit(conn, "interview_status_changed", "interview_status", props)
    return {"interview_id": iid, "status": clean_status, "slot_id": active_slot_id}


def submit_scorecard(
    conn: psycopg.Connection,
    *,
    tenant_id: str,
    pod_id: str,
    interview_id: str,
    panelist_key: str,
    role_fit,
    problem_solving,
    communication,
    recommendation: str,
    comment: str | None = None,
) -> dict:
    iid = _uuid(interview_id)
    if iid is None:
        raise InterviewNotFound
    rf, ps, cm, rec, clean_comment = _clean_rubric(role_fit, problem_solving, communication, recommendation, comment)

    # Check visibility via RLS (assigned interviews only for pragmati_panelist).
    if conn.execute("select 1 from interviews where id = %s", (iid,)).fetchone() is None:
        raise InterviewNotFound

    try:
        with conn.transaction():
            sc_id = str(conn.execute(
                "insert into interview_scorecards "
                "(tenant_id, pod_id, interview_id, panelist_key, role_fit, problem_solving, communication, recommendation, comment) "
                "values (%s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
                (tenant_id, pod_id, iid, panelist_key, rf, ps, cm, rec, clean_comment),
            ).fetchone()[0])
    except errors.UniqueViolation:
        raise DuplicateScorecard("You already submitted a scorecard for this interview.") from None

    events.emit(conn, "interview_scorecard_submitted", "interview_scorecard_submit", {
        "interview_id": iid,
        "scorecard_id": sc_id,
        "has_comment": clean_comment is not None,
    })
    return {"id": sc_id, "interview_id": iid, "panelist_key": panelist_key, "recommendation": rec}


def submit_client_feedback(
    conn: psycopg.Connection,
    *,
    tenant_id: str,
    pod_id: str,
    interview_id: str,
    link_id: str,
    role_fit,
    problem_solving,
    communication,
    recommendation: str,
    comment: str | None = None,
) -> dict:
    iid = _uuid(interview_id)
    lid = _uuid(link_id)
    if iid is None or lid is None:
        raise InterviewNotFound
    rf, ps, cm, rec, clean_comment = _clean_rubric(role_fit, problem_solving, communication, recommendation, comment)

    lock_for_update(conn, interview_id=iid)
    if conn.execute("select 1 from interviews where id = %s", (iid,)).fetchone() is None:
        raise InterviewNotFound

    fb_id = str(conn.execute(
        "insert into interview_client_feedback "
        "(tenant_id, pod_id, interview_id, link_id, role_fit, problem_solving, communication, recommendation, comment) "
        "values (%s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (tenant_id, pod_id, iid, lid, rf, ps, cm, rec, clean_comment),
    ).fetchone()[0])

    events.emit(conn, "interview_client_feedback_submitted", "guest_feedback_submit", {
        "interview_id": iid,
        "feedback_id": fb_id,
        "has_comment": clean_comment is not None,
    })
    return {"id": fb_id, "interview_id": iid, "recommendation": rec}


def list_interviews(
    conn: psycopg.Connection,
    *,
    is_panelist: bool,
    tz_name: str,
    status: str | None = None,
) -> list[dict]:
    tz = parse_tz(tz_name)
    cand_col = "'' as candidate_name" if is_panelist else "c.full_name as candidate_name"
    where = ""
    params: list = []
    if status and status in ("offered", "scheduled", "reschedule_requested", "completed", "no_show", "cancelled"):
        where = "where i.status = %s"
        params.append(status)
    rows = conn.execute(
        f"""
        select i.id::text, i.title, i.status, i.candidate_id::text, {cand_col},
               c.seniority, c.skills, i.default_timezone,
               s.starts_at, s.ends_at,
               (select count(*) from interview_panelists ip where ip.interview_id = i.id) as panelist_count,
               (select count(*) from interview_scorecards sc where sc.interview_id = i.id) as visible_scorecards
          from interviews i
          join candidates c on c.id = i.candidate_id
          left join interview_slots s on s.id = i.scheduled_slot_id
          {where}
         order by i.created_at desc
        """,
        params,
    ).fetchall()
    out = []
    for r in rows:
        out.append({
            "id": r[0],
            "title": "Interview" if is_panelist else r[1],
            "status": r[2],
            "candidate_id": r[3],
            "candidate_name": r[4] or f"Candidate #{r[3][:8]}",
            "seniority": r[5],
            "skills": r[6] or [],
            "default_timezone": r[7],
            "scheduled_display": format_slot(r[8], r[9], tz.key) if r[8] and r[9] else None,
            "panelist_count": r[10],
            "visible_scorecards": r[11],
        })
    return out


def get_interview(
    conn: psycopg.Connection,
    interview_id: str,
    *,
    is_panelist: bool,
    tz_name: str,
    panelist_role: str | None = None,
) -> dict | None:
    try:
        iid = _uuid(interview_id)
    except InterviewNotFound:
        return None
    if iid is None:
        return None
    tz = parse_tz(tz_name)
    cand_col = "'' as candidate_name" if is_panelist else "c.full_name as candidate_name"
    row = conn.execute(
        f"""
        select i.id::text, i.title, i.status, i.candidate_id::text, {cand_col},
               c.seniority, c.skills, i.shortlist_item_id::text, i.requisition_id::text,
               i.default_timezone, i.scheduled_slot_id::text, i.created_at
          from interviews i
          join candidates c on c.id = i.candidate_id
         where i.id = %s
        """,
        (iid,),
    ).fetchone()
    if row is None:
        return None

    panelists = [
        {"panelist_key": r[0], "display_label": r[1]}
        for r in conn.execute(
            "select ip.panelist_key, p.display_label from interview_panelists ip "
            "join panelists p on p.tenant_id = ip.tenant_id and p.panelist_key = ip.panelist_key "
            "where ip.interview_id = %s order by ip.panelist_key",
            (iid,),
        ).fetchall()
    ]
    slots = [
        {
            "id": r[0],
            "starts_at": r[1],
            "ends_at": r[2],
            "display": format_slot(r[1], r[2], tz.key),
            "utc_display": format_slot(r[1], r[2], "UTC"),
            "status": r[3],
            "reason_code": r[4],
            "reason_label": REASON_LABELS.get(r[4], r[4]) if r[4] else None,
            "decided_by_role": r[5],
            "decided_at": r[6],
        }
        for r in conn.execute(
            "select id::text, starts_at, ends_at, status, reason_code, decided_by_role, decided_at "
            "from interview_slots where interview_id = %s order by created_at, starts_at",
            (iid,),
        ).fetchall()
    ]
    scorecards = [
        {
            "id": r[0],
            "panelist_key": r[1],
            "display_label": r[2],
            "role_fit": r[3],
            "problem_solving": r[4],
            "communication": r[5],
            "recommendation": r[6],
            "recommendation_label": RECOMMENDATION_LABELS.get(r[6], r[6]),
            "comment": r[7],
            "submitted_at": r[8],
        }
        for r in conn.execute(
            "select s.id::text, s.panelist_key, p.display_label, s.role_fit, s.problem_solving, "
            "s.communication, s.recommendation, s.comment, s.submitted_at "
            "from interview_scorecards s "
            "join panelists p on p.tenant_id = s.tenant_id and p.panelist_key = s.panelist_key "
            "where s.interview_id = %s order by s.submitted_at",
            (iid,),
        ).fetchall()
    ]

    client_feedback = []
    if not is_panelist:
        client_feedback = [
            {
                "id": r[0],
                "role_fit": r[1],
                "problem_solving": r[2],
                "communication": r[3],
                "recommendation": r[4],
                "recommendation_label": RECOMMENDATION_LABELS.get(r[4], r[4]),
                "comment": r[5],
                "submitted_at": r[6],
            }
            for r in conn.execute(
                "select id::text, role_fit, problem_solving, communication, recommendation, comment, submitted_at "
                "from interview_client_feedback where interview_id = %s order by submitted_at desc",
                (iid,),
            ).fetchall()
        ]

    own_submitted = any(sc["panelist_key"] == panelist_role for sc in scorecards) if is_panelist else True
    return {
        "id": row[0],
        "title": "Interview" if is_panelist else row[1],
        "status": row[2],
        "candidate_id": row[3],
        "candidate_name": row[4] or f"Candidate #{row[3][:8]}",
        "seniority": row[5],
        "skills": row[6] or [],
        "shortlist_item_id": row[7],
        "requisition_id": row[8],
        "default_timezone": row[9],
        "scheduled_slot_id": row[10],
        "created_at": row[11],
        "panelists": panelists,
        "slots": slots,
        "scorecards": scorecards,
        "client_feedback": client_feedback,
        "own_submitted": own_submitted,
        "tz": tz.key,
    }


def guest_interviews_for_item(conn: psycopg.Connection, item_id: str, *, tz_name: str | None = None) -> list[dict]:
    """Read interviews, slots and non-comment feedback for one shortlist item inside a pragmati_guest tx.
    Never returns recruiter free-text `title` to guests (shows fixed 'Interview' so unmasked names cannot leak)."""
    rows = conn.execute(
        "select id::text, status, default_timezone, scheduled_slot_id::text "
        "from interviews where shortlist_item_id = %s order by created_at desc",
        (str(item_id),),
    ).fetchall()
    out = []
    for iid, status, default_tz, sched_id in rows:
        tz = parse_tz(tz_name or default_tz, fallback=default_tz)
        slots = [
            {
                "id": s[0],
                "starts_at": s[1],
                "ends_at": s[2],
                "display": format_slot(s[1], s[2], tz.key),
                "status": s[3],
                "reason_code": s[4],
                "reason_label": REASON_LABELS.get(s[4], s[4]) if s[4] else None,
            }
            for s in conn.execute(
                "select id::text, starts_at, ends_at, status, reason_code "
                "from interview_slots where interview_id = %s order by created_at, starts_at",
                (iid,),
            ).fetchall()
        ]
        # Never select `comment`: pragmati_guest has no SELECT grant on comment.
        feedback = [
            {
                "id": f[0],
                "role_fit": f[1],
                "problem_solving": f[2],
                "communication": f[3],
                "recommendation": f[4],
                "recommendation_label": RECOMMENDATION_LABELS.get(f[4], f[4]),
                "submitted_at": f[5],
            }
            for f in conn.execute(
                "select id::text, role_fit, problem_solving, communication, recommendation, submitted_at "
                "from interview_client_feedback where interview_id = %s order by submitted_at desc",
                (iid,),
            ).fetchall()
        ]
        out.append({
            "id": iid,
            "title": "Interview",
            "status": status,
            "tz": tz.key,
            "scheduled_slot_id": sched_id,
            "slots": slots,
            "feedback": feedback,
        })
    return out
