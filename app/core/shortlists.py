"""Shortlists and guest review links (row 09, SPEC-09). Client-neutral: no tenant or client system is named here.

Guest side (C-09-004): `check_link` (every guest request, first), `guest_items`, `guest_item`, `record_decision`. They run in
a guest transaction (DB role pragmati_guest), whose grants and policies already limit it to its own link (migration 012).

Sharer side (C-09-003): create a shortlist, add and remove items, create and revoke guest links, and the shortlist page's
view. Every function runs in the caller's transaction (the web layer's `tenant_tx`), so RLS keeps it to the sharer's
tenant and pod: another pod's shortlist, item or link is simply not found. Nothing here commits.

Locks (CLAUDE.md Rules, one lock order): every change takes the shortlist row first, through `lock_for_update`, so the
20-item and 10-link caps hold with two sharers at once. Revoke takes the shortlist and then the link in one call. The
guest side (C-09-004) takes only its link row.

The core never sees a guest token, only its SHA-256. A refusal is a code (`Refused.code`, one of SHORTLIST_REFUSALS or
"links_full"), never text a person typed.
"""

import hmac
import uuid

from app.core import masking, placements, screening
from app.core.events import DECISION_REASONS, LINK_LIFETIMES_HOURS, emit
from app.core.locks import lock_for_update

MAX_ITEMS = 20
MAX_LINKS = 10  # unrevoked and unexpired, per shortlist
MAX_REQUESTS, WINDOW = 120, "10 minutes"  # per link (FR-09-09)
COMMENT_MAX = 500
TITLE_MAX, LABEL_MAX = 80, 60  # the checks in migration 012
STANDARD_TIER = "standard"


class NotFound(Exception):
    """The shortlist, item, link or candidate doesn't exist or isn't visible to this sharer (the two look the same)."""


class Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class NeedsShortlistAcknowledgements(Exception):
    """Both row 18 soft lock and row 19 Band C/D HITL justification failed in one shortlist add (409 naming both)."""

    def __init__(
        self,
        collision: placements.NeedsAcknowledgement,
        band: screening.NeedsBandJustification,
    ):
        super().__init__(f"{collision.problem} {band.problem}")
        self.collision = collision
        self.band = band


def _uuid(value) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise NotFound() from None


def _visible(conn, sid: str) -> None:
    """Called right after the lock (each path calls lock_for_update itself, so tests/test_lock_order.py sees the order)."""
    if conn.execute("select 1 from shortlists where id = %s", (sid,)).fetchone() is None:
        raise NotFound()


def _touch(conn, sid: str) -> None:
    conn.execute("update shortlists set updated_at = now() where id = %s", (sid,))


def create_shortlist(conn, title: str, ui_trigger: str = "shortlist_create") -> str:
    title = (title or "").strip()
    if not 1 <= len(title) <= TITLE_MAX:
        raise ValueError(f"title must be 1 to {TITLE_MAX} characters")
    sid = conn.execute(
        "insert into shortlists (tenant_id, pod_id, title) values (nullif(current_setting('app.tenant_id', true), ''), "
        "nullif(current_setting('app.pod_id', true), ''), %s) returning id::text", (title,)
    ).fetchone()[0]
    emit(conn, "shortlist_created", ui_trigger, {"shortlist_id": sid})
    return sid


def _refuse(conn, sid: str, code: str, ui_trigger: str):
    emit(conn, "shortlist_item_refused", ui_trigger, {"shortlist_id": sid, "reason": code})
    raise Refused(code)


def add_item(conn, shortlist_id, candidate_id, *, profile: dict, ui_trigger: str = "shortlist_add_item",
             acknowledge: str | None = None, reason: str | None = None,
             band_reason: str | None = None, run_id: str | None = None, actor_role: str = "recruiter") -> str:
    """Add a candidate the sharer can see, if it is standard tier, not placed, not already on, the shortlist isn't full,
    its CV masks safely (FR-09-01), any cross-pod soft lock is satisfied (FR-18-03), and any Band C/D HITL justification
    is satisfied (FR-19-06). Locks shortlist (rank 2) then candidate (rank 8). Returns the new item id; Refused(code)
    writes shortlist_item_refused first."""
    sid = _uuid(shortlist_id)
    lock_for_update(conn, shortlist_id=sid)
    _visible(conn, sid)
    cid = _uuid(candidate_id)
    if lock_for_update(conn, candidate_id=cid) is None:
        raise NotFound()
    row = conn.execute("select confidentiality_tier, availability from candidates where id = %s", (cid,)).fetchone()
    if row is None:
        raise NotFound()
    tier, availability = row
    if tier != STANDARD_TIER:
        _refuse(conn, sid, "restricted", ui_trigger)
    if placements.is_placed(availability):
        _refuse(conn, sid, "placed", ui_trigger)
    active = conn.execute(
        "select count(*), count(*) filter (where candidate_id = %s) from shortlist_items "
        "where shortlist_id = %s and removed_at is null", (cid, sid)
    ).fetchone()
    if active[1]:
        _refuse(conn, sid, "duplicate", ui_trigger)
    if active[0] >= MAX_ITEMS:
        _refuse(conn, sid, "full", ui_trigger)
    if isinstance(masking.mask(conn, cid, purpose="preview", profile=profile), masking.Withheld):
        _refuse(conn, sid, "withheld", ui_trigger)
    coll_exc: placements.NeedsAcknowledgement | None = None
    band_exc: screening.NeedsBandJustification | None = None
    band_pending: tuple[str, str, str] | None = None
    try:
        placements.soft_lock(conn, cid, "shortlist_add", acknowledge=acknowledge, reason=reason, ui_trigger=ui_trigger)
    except placements.NeedsAcknowledgement as exc:
        coll_exc = exc
    try:
        band_pending = screening.validate_band_advance(conn, cid, run_id=run_id, reason=band_reason)
    except screening.NeedsBandJustification as exc:
        band_exc = exc
    if coll_exc and band_exc:
        raise NeedsShortlistAcknowledgements(coll_exc, band_exc)
    if coll_exc:
        raise coll_exc
    if band_exc:
        raise band_exc
    if band_pending:
        found_run_id, band, trimmed_reason = band_pending
        screening.record_band_advance(
            conn, cid, sid, run_id=found_run_id, band=band, reason=trimmed_reason,
            actor_role=actor_role, ui_trigger=ui_trigger,
        )
    item_id = conn.execute(
        "insert into shortlist_items (tenant_id, pod_id, shortlist_id, candidate_id, position) "
        "select s.tenant_id, s.pod_id, s.id, %s, coalesce((select max(position) from shortlist_items where shortlist_id = s.id), 0) + 1 "
        "from shortlists s where s.id = %s returning id::text", (cid, sid)
    ).fetchone()[0]
    _touch(conn, sid)
    emit(conn, "shortlist_item_added", ui_trigger, {"shortlist_id": sid, "candidate_id": cid})
    return item_id


def remove_item(conn, shortlist_id, item_id, ui_trigger: str = "shortlist_remove_item") -> bool:
    """True if the item was removed now, False if it was already removed; NotFound if it isn't on this shortlist."""
    sid = _uuid(shortlist_id)
    lock_for_update(conn, shortlist_id=sid)
    _visible(conn, sid)
    iid = _uuid(item_id)
    row = conn.execute(
        "update shortlist_items set removed_at = now() where id = %s and shortlist_id = %s and removed_at is null "
        "returning candidate_id::text", (iid, sid)
    ).fetchone()
    if row is None:
        if conn.execute("select 1 from shortlist_items where id = %s and shortlist_id = %s", (iid, sid)).fetchone() is None:
            raise NotFound()
        return False
    _touch(conn, sid)
    emit(conn, "shortlist_item_removed", ui_trigger, {"shortlist_id": sid, "candidate_id": row[0]})
    return True


def create_link(conn, shortlist_id, *, link_id: str, token_sha256: bytes, reviewer_label: str, hours: int,
                ui_trigger: str = "guest_link_create") -> None:
    """Store a guest link for one reviewer (FR-09-02). The web layer mints the token for `link_id` and passes only its
    SHA-256. A lifetime other than 24 h or 72 h, an empty or long label, or a bad hash is a ValueError (the web's 422)."""
    if hours not in LINK_LIFETIMES_HOURS or isinstance(hours, bool):
        raise ValueError("lifetime must be 24 or 72 hours")
    label = (reviewer_label or "").strip()
    if not 1 <= len(label) <= LABEL_MAX:
        raise ValueError(f"reviewer label must be 1 to {LABEL_MAX} characters")
    if not isinstance(token_sha256, bytes) or len(token_sha256) != 32:
        raise ValueError("token_sha256 must be 32 bytes")
    lid, sid = _uuid(link_id), _uuid(shortlist_id)
    lock_for_update(conn, shortlist_id=sid)
    _visible(conn, sid)
    live = conn.execute(
        "select count(*) from guest_links where shortlist_id = %s and revoked_at is null and expires_at > now()", (sid,)
    ).fetchone()[0]
    if live >= MAX_LINKS:
        raise Refused("links_full")
    conn.execute(
        "insert into guest_links (id, tenant_id, pod_id, shortlist_id, token_sha256, reviewer_label, expires_at) "
        "select %s, s.tenant_id, s.pod_id, s.id, %s, %s, now() + make_interval(hours => %s) from shortlists s where s.id = %s",
        (lid, token_sha256, label, hours, sid),
    )
    _touch(conn, sid)
    emit(conn, "guest_link_created", ui_trigger, {"shortlist_id": sid, "link_id": lid, "expires_in_hours": hours})


def revoke_link(conn, shortlist_id, link_id, ui_trigger: str = "guest_link_revoke") -> bool:
    """End a link at once (FR-09-08): one conditional update. True if revoked now, False if it already was (a no-op).
    revoked_at is the clock after the link row lock, not now() (the transaction's start): a revoke that waited behind a
    decision must not look older than that decision (as decided_at, found by proof_09's revoke race)."""
    lid, sid = _uuid(link_id), _uuid(shortlist_id)
    lock_for_update(conn, shortlist_id=sid, link_id=lid)  # shortlist, then link (one call): never the other way round
    _visible(conn, sid)
    if conn.execute("select 1 from guest_links where id = %s and shortlist_id = %s", (lid, sid)).fetchone() is None:
        raise NotFound()
    if conn.execute("update guest_links set revoked_at = clock_timestamp() where id = %s and revoked_at is null", (lid,)).rowcount == 0:
        return False
    _touch(conn, sid)
    emit(conn, "guest_link_revoked", ui_trigger, {"shortlist_id": sid, "link_id": lid})
    return True


def shortlist_view(conn, shortlist_id) -> dict:
    """The sharer's page (FR-09-08): the shortlist, its active items, and each link with its state, "last opened" (a
    timestamp only) and its decisions per item, newest first (the first is the latest). No lock: a read."""
    sid = _uuid(shortlist_id)
    row = conn.execute("select id::text, title, created_at, updated_at from shortlists where id = %s", (sid,)).fetchone()
    if row is None:
        raise NotFound()
    items = [dict(zip(("item_id", "candidate_id", "position", "full_name", "availability", "added_at", "email", "phone"), r)) for r in conn.execute(
        "select i.id::text, i.candidate_id::text, i.position, c.full_name, c.availability, i.added_at, c.email, c.phone "
        "from shortlist_items i left join candidates c on c.id = i.candidate_id "
        "where i.shortlist_id = %s and i.removed_at is null order by i.position", (sid,))]
    links = {}
    for r in conn.execute(
        "select id::text, reviewer_label, case when revoked_at is not null then 'revoked' when expires_at <= now() "
        "then 'expired' else 'active' end, created_at, expires_at, revoked_at, last_used_at "
        "from guest_links where shortlist_id = %s order by created_at, id", (sid,)
    ):
        links[r[0]] = dict(zip(("link_id", "reviewer_label", "state", "created_at", "expires_at", "revoked_at", "last_opened"), r))
        links[r[0]]["decisions"] = {}
    for link_id, item_id, *decision in conn.execute(
        "select d.link_id::text, d.item_id::text, d.id::text, d.decision, d.reason, d.comment, d.decided_at "
        "from shortlist_decisions d join guest_links l on l.id = d.link_id where l.shortlist_id = %s "
        "order by d.decided_at desc, d.id desc", (sid,)
    ):
        links[link_id]["decisions"].setdefault(item_id, []).append(
            dict(zip(("decision_id", "decision", "reason", "comment", "decided_at"), decision)))
    return {"shortlist_id": row[0], "title": row[1], "created_at": row[2], "updated_at": row[3], "items": items,
            "links": list(links.values())}


# Guest side (C-09-004) ------------------------------------------------------------------------------------------------

LINK_ID = "nullif(current_setting('app.guest_link_id', true), '')::uuid"


def check_link(conn, presented_sha256: bytes, ui_trigger: str = "guest_request") -> str:
    """Every guest request, first (FR-09-04, 07, 09). Locks this transaction's link row (held until commit, so a revoke and
    a decision are strictly ordered), sets the pod from it, compares the hash in constant time, then makes the one
    rate-limit statement, which also checks the link is unrevoked and unexpired by the database clock and stamps
    last_used_at. Returns "ok", "missing" (no such row: 404), "mismatch" (404), "gone" (revoked or expired: 410) or
    "throttled" (429). Refusals write their event; a missing row has none."""
    link_id = conn.execute("select nullif(current_setting('app.guest_link_id', true), '')").fetchone()[0]
    lock_for_update(conn, link_id=link_id)  # the guest takes only its link row, never a shortlist
    row = conn.execute(
        "select pod_id, token_sha256, revoked_at is not null, expires_at <= now() from guest_links where id = %s", (link_id,)
    ).fetchone()
    if row is None:
        return "missing"
    pod_id, stored, revoked, expired = row
    conn.execute("select set_config('app.pod_id', %s, true)", (pod_id,))  # events carry the link's pod
    if not hmac.compare_digest(bytes(stored), bytes(presented_sha256)):
        emit(conn, "guest_link_refused", ui_trigger, {"link_id": link_id, "reason": "token_mismatch"})
        return "mismatch"
    if revoked or expired:
        emit(conn, "guest_link_refused", ui_trigger, {"link_id": link_id, "reason": "revoked" if revoked else "expired"})
        return "gone"
    counted = conn.execute(
        f"""update guest_links set
               window_start = case when window_start <= now() - interval '{WINDOW}' then now() else window_start end,
               window_count = case when window_start <= now() - interval '{WINDOW}' then 1 else window_count + 1 end,
               last_used_at = now()
             where id = %s and revoked_at is null and expires_at > now()
               and (window_start <= now() - interval '{WINDOW}' or window_count < {MAX_REQUESTS})
             returning window_count""", (link_id,)
    ).fetchone()
    if counted is not None:
        return "ok"
    # Over the limit: count this refusal too (MAX_REQUESTS + 1 marks "event written"), so the event is once per window.
    first = conn.execute(
        f"update guest_links set window_count = window_count + 1 where id = %s and window_count = {MAX_REQUESTS} returning 1",
        (link_id,)).fetchone()
    if first is not None:
        emit(conn, "guest_link_throttled", ui_trigger, {"link_id": link_id})
    return "throttled"


def _shortlist_and_link(conn) -> tuple[str, str]:
    return conn.execute(f"select shortlist_id::text, id::text from guest_links where id = {LINK_ID}").fetchone()


def guest_items(conn) -> list[dict]:
    """The link's active items whose candidate the guest may see (never exec_band_L9), by position, numbered 1…N, with
    this link's latest decision on each. Never a name, a candidate id or a comment."""
    rows = conn.execute(
        f"""select i.id::text, d.decision, d.reason, d.decided_at
              from shortlist_items i
              join candidates c on c.id = i.candidate_id
              left join lateral (select decision, reason, decided_at from shortlist_decisions
                                  where link_id = {LINK_ID} and item_id = i.id order by decided_at desc, id desc limit 1) d on true
             order by i.position""").fetchall()
    return [{"number": n, "item_id": r[0], "decision": r[1], "reason": r[2], "decided_at": r[3]} for n, r in enumerate(rows, 1)]


def _item_candidate(conn, item_id) -> str | None:
    try:
        item_id = str(uuid.UUID(str(item_id)))
    except ValueError:
        return None
    row = conn.execute("select i.candidate_id::text from shortlist_items i join candidates c on c.id = i.candidate_id "
                       "where i.id = %s", (item_id,)).fetchone()
    return row[0] if row else None


def guest_item(conn, item_id, *, profile: dict, ui_trigger: str = "guest_item") -> masking.Masked | masking.Withheld | None:
    """The item's CV through mask(purpose="guest") only, or None if the item isn't the guest's (removed, another
    shortlist's, an L9 candidate: the route's 404). Writes guest_cv_viewed (and mask()'s own event)."""
    candidate_id = _item_candidate(conn, item_id)
    if candidate_id is None:
        return None
    try:
        result = masking.mask(conn, candidate_id, purpose="guest", profile=profile)
    except masking.CandidateNotVisible:
        return None
    shortlist_id, link_id = _shortlist_and_link(conn)
    emit(conn, "guest_cv_viewed", ui_trigger, {"shortlist_id": shortlist_id, "link_id": link_id, "candidate_id": candidate_id,
                                               "result": "masked" if isinstance(result, masking.Masked) else "withheld"})
    return result


def open_link(conn, ui_trigger: str = "guest_open") -> int:
    """After check_link said "ok" on GET /g/{token}: write guest_link_opened and return the link's seconds left (the
    cookie's Max-Age), by the database clock."""
    shortlist_id, link_id, seconds = conn.execute(
        f"select shortlist_id::text, id::text, greatest(0, floor(extract(epoch from expires_at - now())))::int "
        f"from guest_links where id = {LINK_ID}").fetchone()
    emit(conn, "guest_link_opened", ui_trigger, {"shortlist_id": shortlist_id, "link_id": link_id})
    return seconds


def guest_shortlist_id(conn) -> str:
    return _shortlist_and_link(conn)[0]


def guest_link_meta(conn) -> dict:
    """Remaining lifetime of the active guest link by the database clock (row 19, FR-19-07)."""
    (seconds,) = conn.execute(
        f"select greatest(0, floor(extract(epoch from expires_at - now())))::int from guest_links where id = {LINK_ID}"
    ).fetchone()
    return {"remaining_seconds": seconds, "hours": seconds // 3600, "minutes": (seconds % 3600) // 60}


def check_decision(decision, reason, comment) -> str | None:
    """The decision body's rules (FR-09-07, 09), checked before any database work: returns the comment to store (None if
    empty); a decision, reason or comment outside them is a ValueError (the route's 422)."""
    if not isinstance(decision, str) or not isinstance(reason, str) or reason not in DECISION_REASONS.get(decision, ()):
        raise ValueError("decision and reason must come from the fixed lists")
    if comment is not None and not isinstance(comment, str):
        raise ValueError("comment must be text")
    comment = (comment or "").strip() or None
    if comment is not None and len(comment) > COMMENT_MAX:
        raise ValueError(f"comment must be at most {COMMENT_MAX} characters")
    return comment


def record_decision(conn, shortlist_id, item_id, *, decision: str, reason: str, comment: str | None = None,
                    ui_trigger: str = "guest_decision") -> str | None:
    """Append one decision on an active item of this link's shortlist (FR-09-07); call after check_link said "ok", in the
    same transaction. Returns its id, or None if the shortlist isn't the link's or the item isn't on it (404). A decision,
    reason or comment outside the rules is a ValueError (422), and nothing is stored.
    decided_at is the clock at the insert, not now() (the transaction's start): the link row is held, so decisions on one
    link get their real order even when a request that began first waited for the lock, or two share a transaction."""
    comment = check_decision(decision, reason, comment)
    try:
        sid, iid = str(uuid.UUID(str(shortlist_id))), str(uuid.UUID(str(item_id)))
    except ValueError:
        return None
    row = conn.execute(
        f"""with item as (
                select i.id, i.tenant_id, i.pod_id, i.candidate_id from shortlist_items i
                  join candidates c on c.id = i.candidate_id
                 where i.id = %(item)s and i.shortlist_id = %(sid)s
                   and i.shortlist_id = (select shortlist_id from guest_links where id = {LINK_ID}))
            insert into shortlist_decisions (tenant_id, pod_id, link_id, item_id, decision, reason, comment, decided_at)
            select tenant_id, pod_id, {LINK_ID}, id, %(decision)s, %(reason)s, %(comment)s, clock_timestamp() from item
            returning id::text, (select candidate_id::text from item)""",
        {"item": iid, "sid": sid, "decision": decision, "reason": reason, "comment": comment}).fetchone()
    if row is None:
        return None
    emit(conn, "guest_decision_recorded", ui_trigger, {
        "shortlist_id": sid, "link_id": _shortlist_and_link(conn)[1], "candidate_id": row[1], "decision": decision,
        "reason": reason, "has_comment": comment is not None})
    return row[0]
