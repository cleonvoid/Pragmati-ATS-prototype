"""Job postings to external channels and requisition close/takedown (row 13, SPEC-13). Client-neutral.

Nothing here names a tenant, a client system, or a board vendor. Allowed channels come from tenant config via the web
layer, and outbound HTTP delivery happens through JobBoardPort passed in by the worker composition root.

Lock order (app/core/locks.py): requisition (0) -> outbox row (3) -> job posting (4).
- publish: locks requisition (0), inserts job_postings + outbox (no further locks).
- close_requisition: locks requisition (0), updates requisitions to 'closed', locks each active job_posting (4) in id
  order, marks 'removing', enqueues posting.remove.
- retry_posting: locks job_posting (4), increments round, re-enqueues publish (open req) or remove (closed req).
- worker (run_publish / run_remove): holds outbox row (3), locks job_posting (4).
"""

import re
import uuid

import psycopg

from app.core import outbox
from app.core.events import emit
from app.core.locks import lock_for_update
from app.ports.job_boards import JobBoardPort

PUBLISH_KIND = "posting.publish"
REMOVE_KIND = "posting.remove"
WORKER_TRIGGER = "posting_worker"

SOURCE_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,47}$")
LONG_DIGITS_RE = re.compile(r"\d{8,}")


class Refused(Exception):
    """Rule refusal. Codes: not_found, requisition_not_open, not_open, channel_invalid, not_failed."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def table_ready(conn: psycopg.Connection) -> bool:
    """True once migration 024 is applied (keeps existing pages working under MIGRATIONS_MAX=023)."""
    return bool(conn.execute("select to_regclass('public.job_postings') is not null").fetchone()[0])


def source_tag_ok(tag: str | None) -> bool:
    """True if `tag` is a safe PII-free source tag (no emails, phones, national IDs, or spaces)."""
    if not isinstance(tag, str):
        return False
    return SOURCE_TAG_RE.fullmatch(tag) is not None and not LONG_DIGITS_RE.search(tag)


def make_source_tag(requisition_id: str, channel: str) -> str:
    """Deterministic PII-free source tag per (requisition, channel), e.g. req-1a2b3c4d-channel."""
    short = requisition_id.replace("-", "")[:8].lower()
    # Guard against an all-digit hex prefix tripping the 8-digit phone/ID guard
    if LONG_DIGITS_RE.search(short):
        short = f"r{short[:7]}"
    return f"req-{short}-{channel}"


def _parse_uuid(value: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise Refused("not_found") from None


def publish(
    conn: psycopg.Connection,
    requisition_id: str,
    channels: list[str],
    *,
    allowed_channels: list[str],
    ui_trigger: str = "posting_publish",
) -> list[dict]:
    """Queue outbound job postings for an `open` requisition on the requested channels.

    Idempotent: a channel that already has a posting row for this requisition is skipped (no duplicate posting or outbox
    row). Returns the newly created posting dicts.
    """
    rid = _parse_uuid(requisition_id)
    cleaned = list(dict.fromkeys(ch.strip().lower() for ch in channels if ch and ch.strip()))
    if not cleaned or any(ch not in allowed_channels for ch in cleaned):
        raise Refused("channel_invalid")

    lock_for_update(conn, requisition_id=rid)
    req = conn.execute("select status from requisitions where id = %s", (rid,)).fetchone()
    if req is None:
        raise Refused("not_found")
    if req[0] != "open":
        raise Refused("requisition_not_open")

    created: list[dict] = []
    for channel in cleaned:
        tag = make_source_tag(rid, channel)
        row = conn.execute(
            """
            insert into job_postings (tenant_id, pod_id, requisition_id, channel, source_tag, status, round)
            select tenant_id, pod_id, id, %s, %s, 'queued', 1
              from requisitions where id = %s
            on conflict (requisition_id, channel) do nothing
            returning id::text, channel, source_tag, status, round
            """,
            (channel, tag, rid),
        ).fetchone()
        if row is None:
            continue
        pid, ch, stag, status, rnd = row
        outbox.enqueue(conn, PUBLISH_KIND, f"posting-publish:{pid}:{rnd}", {"posting_id": pid})
        emit(conn, "posting_queued", ui_trigger, {
            "requisition_id": rid, "posting_id": pid, "channel": ch, "source_tag": stag,
        })
        created.append({"id": pid, "channel": ch, "source_tag": stag, "status": status, "round": rnd})
    return created


def close_requisition(
    conn: psycopg.Connection,
    requisition_id: str,
    *,
    ui_trigger: str = "requisition_close",
) -> int:
    """Close an `open` requisition and queue takedowns for all non-removed postings. Returns count queued."""
    rid = _parse_uuid(requisition_id)
    lock_for_update(conn, requisition_id=rid)
    req = conn.execute("select status from requisitions where id = %s", (rid,)).fetchone()
    if req is None:
        raise Refused("not_found")
    if req[0] != "open":
        raise Refused("not_open")

    conn.execute(
        "update requisitions set status = 'closed', closed_at = clock_timestamp() where id = %s",
        (rid,),
    )

    posting_ids = [
        r[0] for r in conn.execute(
            "select id::text from job_postings where requisition_id = %s and status <> 'removed' order by id",
            (rid,),
        ).fetchall()
    ]
    queued = 0
    for pid in posting_ids:
        lock_for_update(conn, posting_id=pid)
        row = conn.execute(
            "update job_postings set status = 'removing', last_error = null, updated_at = now() "
            "where id = %s and status <> 'removed' returning channel, round",
            (pid,),
        ).fetchone()
        if row is None:
            continue
        channel, rnd = row
        outbox.enqueue(conn, REMOVE_KIND, f"posting-remove:{pid}:{rnd}", {"posting_id": pid})
        emit(conn, "posting_remove_queued", ui_trigger, {
            "requisition_id": rid, "posting_id": pid, "channel": channel,
        })
        queued += 1

    emit(conn, "requisition_closed", ui_trigger, {"requisition_id": rid, "postings_removed": queued})
    return queued


def retry_posting(
    conn: psycopg.Connection,
    requisition_id: str,
    posting_id: str,
    *,
    ui_trigger: str = "posting_retry",
) -> dict:
    """Retry a `failed` posting by incrementing `round` and queueing publish (open req) or remove (closed req)."""
    rid = _parse_uuid(requisition_id)
    pid = _parse_uuid(posting_id)
    lock_for_update(conn, posting_id=pid)
    row = conn.execute(
        """
        select p.channel, p.status, p.round, r.status
          from job_postings p join requisitions r on r.id = p.requisition_id
         where p.id = %s and p.requisition_id = %s
        """,
        (pid, rid),
    ).fetchone()
    if row is None:
        raise Refused("not_found")
    channel, status, rnd, req_status = row
    if status != "failed":
        raise Refused("not_failed")

    next_round = rnd + 1
    if req_status == "closed":
        next_status, kind, key = "removing", REMOVE_KIND, f"posting-remove:{pid}:{next_round}"
    elif req_status == "open":
        next_status, kind, key = "queued", PUBLISH_KIND, f"posting-publish:{pid}:{next_round}"
    else:
        raise Refused("requisition_not_open")

    conn.execute(
        "update job_postings set status = %s, round = %s, last_error = null, updated_at = now() where id = %s",
        (next_status, next_round, pid),
    )
    outbox.enqueue(conn, kind, key, {"posting_id": pid})
    emit(conn, "posting_retried", ui_trigger, {
        "requisition_id": rid, "posting_id": pid, "channel": channel, "round": next_round,
    })
    return {"id": pid, "channel": channel, "status": next_status, "round": next_round}


def list_for_requisition(conn: psycopg.Connection, requisition_id: str) -> list[dict]:
    """Postings for one requisition (RLS: viewer's tenant and pod), ordered by channel."""
    if not table_ready(conn):
        return []
    rows = conn.execute(
        """
        select id::text, channel, source_tag, status, external_id, round, last_error, published_at, removed_at
          from job_postings where requisition_id = %s order by channel
        """,
        (str(requisition_id),),
    ).fetchall()
    keys = ("id", "channel", "source_tag", "status", "external_id", "round", "last_error", "published_at", "removed_at")
    return [dict(zip(keys, r)) for r in rows]


def list_for_pod(conn: psycopg.Connection) -> list[dict]:
    """Postings visible to the viewer's pod (for the /imports source_tag dropdown)."""
    if not table_ready(conn):
        return []
    rows = conn.execute(
        """
        select p.id::text, p.channel, p.source_tag, p.status, r.title
          from job_postings p join requisitions r on r.id = p.requisition_id
         where p.status in ('queued', 'live', 'removing', 'removed')
         order by p.created_at desc, p.channel
         limit 50
        """
    ).fetchall()
    return [dict(zip(("id", "channel", "source_tag", "status", "title"), r)) for r in rows]


# Worker handlers ------------------------------------------------------------------------------------------------------


def run_publish(
    conn: psycopg.Connection,
    payload: dict,
    board_port: JobBoardPort,
    outbox_id: str | None = None,
) -> outbox.Done | outbox.Permanent:
    """Deliver a queued posting over JobBoardPort. Holds outbox row (3) -> locks job posting (4)."""
    pid = str(payload["posting_id"])
    lock_for_update(conn, posting_id=pid)
    row = conn.execute(
        """
        select p.tenant_id, p.requisition_id::text, p.channel, p.source_tag, p.status, p.round,
               r.title, r.headcount, r.branch_code, r.status
          from job_postings p join requisitions r on r.id = p.requisition_id
         where p.id = %s
        """,
        (pid,),
    ).fetchone()
    if row is None:
        return outbox.Done()
    tenant_id, rid, channel, source_tag, status, rnd, title, headcount, branch_code, req_status = row
    if status == "live":
        return outbox.Done()
    if status in ("removing", "removed") or req_status != "open":
        # Requisition closed before we published: never push a stale ad
        if status != "removed":
            conn.execute(
                "update job_postings set status = 'removed', removed_at = coalesce(removed_at, now()), updated_at = now() "
                "where id = %s",
                (pid,),
            )
        return outbox.Done()

    idem_key = f"posting-publish:{pid}:{rnd}"
    delivery = board_port.publish(
        channel,
        {
            "tenant_id": tenant_id,
            "requisition_ref": rid,
            "source_tag": source_tag,
            "title": title,
            "headcount": headcount,
            "branch_code": branch_code,
        },
        idem_key,
    )
    if delivery.status == "delivered":
        conn.execute(
            "update job_postings set status = 'live', external_id = %s, last_error = null, "
            "published_at = coalesce(published_at, now()), updated_at = now() where id = %s",
            (delivery.external_id or None, pid),
        )
        emit(conn, "posting_published", WORKER_TRIGGER, {
            "requisition_id": rid, "posting_id": pid, "channel": channel,
            "source_tag": source_tag, "latency_ms": delivery.latency_ms,
        })
        return outbox.Done(delivery.latency_ms)

    reason = delivery.detail or "worker_error"
    if delivery.retryable:
        raise outbox.Retry(reason, delivery.latency_ms)
    return outbox.Permanent(reason, delivery.latency_ms)


def run_remove(
    conn: psycopg.Connection,
    payload: dict,
    board_port: JobBoardPort,
    outbox_id: str | None = None,
) -> outbox.Done | outbox.Permanent:
    """Take down a posting over JobBoardPort. Holds outbox row (3) -> locks job posting (4)."""
    pid = str(payload["posting_id"])
    lock_for_update(conn, posting_id=pid)
    row = conn.execute(
        "select requisition_id::text, channel, status, external_id, round from job_postings where id = %s",
        (pid,),
    ).fetchone()
    if row is None or row[2] == "removed":
        return outbox.Done()
    rid, channel, _status, external_id, rnd = row
    idem_key = f"posting-remove:{pid}:{rnd}"
    delivery = board_port.remove(channel, external_id or rid, idem_key, requisition_ref=rid)
    if delivery.status == "delivered":
        conn.execute(
            "update job_postings set status = 'removed', last_error = null, "
            "removed_at = coalesce(removed_at, now()), updated_at = now() where id = %s",
            (pid,),
        )
        emit(conn, "posting_removed", WORKER_TRIGGER, {
            "requisition_id": rid, "posting_id": pid, "channel": channel, "latency_ms": delivery.latency_ms,
        })
        return outbox.Done(delivery.latency_ms)

    reason = delivery.detail or "worker_error"
    if delivery.retryable:
        raise outbox.Retry(reason, delivery.latency_ms)
    return outbox.Permanent(reason, delivery.latency_ms)


def on_dead(conn: psycopg.Connection, payload: dict, *, action: str, outbox_id: str | None = None) -> None:
    """Mark a posting `failed` once outbox retries are exhausted or a permanent 4xx returned."""
    pid = str(payload["posting_id"])
    lock_for_update(conn, posting_id=pid)
    err = None
    if outbox_id:
        erow = conn.execute("select last_error from outbox where id = %s", (str(outbox_id),)).fetchone()
        err = erow[0] if erow else None
    reason = err if (err and (err in {"timeout", "unreachable", "retries_exhausted", "worker_error"} or err.startswith("http_"))) else "retries_exhausted"
    row = conn.execute(
        "update job_postings set status = 'failed', last_error = %s, updated_at = now() "
        "where id = %s returning requisition_id::text, channel",
        (reason, pid),
    ).fetchone()
    if row is not None:
        emit(conn, "posting_failed", WORKER_TRIGGER, {
            "requisition_id": row[0], "posting_id": pid, "channel": row[1], "action": action, "reason": reason,
        })
