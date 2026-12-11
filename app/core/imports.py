"""Import jobs, the web side of CB-F3: store the upload and queue it; the worker parses it later (C-01-007).

create_job runs in the caller's transaction, which already carries the tenant's settings (app.tenant_id, app.pod_id,
app.role). The tenant, pod and role are read from those settings in SQL, so a caller can't create a job for someone else.
It does three things together or not at all: insert the job (with the file), enqueue `import.parse`, emit `import_started`.
Nothing here parses the file, so the HTTP reply never waits for it (">25 CVs gives 504" is fixed by not parsing inline).

Row 05 (SPEC-05): fixing a needs-review row works the same way. queue_fix saves what the recruiter typed and queues
`import.fix_row`; it never imports. The worker's handler (app/adapters/inbound/review_fix.py) runs pool.import_row with
`fix_of`, then record_fix writes the outcome. Only ids leave the database: the payload is {job_id, row_id}, the status
table holds no personal data, and import_row_fixed carries {job_id, row_id, outcome}.
"""

import hashlib
from dataclasses import dataclass

import psycopg
from psycopg.types.json import Jsonb

from app.core import outbox, pool, postings
from app.core.events import emit
from app.core.locks import lock_for_update

# The review reasons a recruiter may fix by editing the row (FR-05-01). Never restricted_match: HR only.
EDITABLE_REASONS = ("missing_name", "missing_name_and_contact", "matches_two_candidates")
FIX_KIND = "import.fix_row"
FIX_UI_TRIGGER = "import_fix_worker"  # import_row_fixed is always written by the worker
QUEUED, NOT_FOUND, CONFLICT = "queued", "not_found", "conflict"
# import_row_fixed outcome → the status the row's poll reads (import_row_status, FR-05-08)
STATUS_OF_OUTCOME = {
    "created": "imported_after_edit",
    "merged": "imported_after_edit",
    "still_needs_review": "still_needs_review",
    "matches_two_candidates": "still_needs_review",
    "fix_failed": "still_needs_review",
    "held_for_hr": "held_for_hr",
}


class KeyConflict(Exception):
    """The Idempotency-Key was already used for a different file (the API answers 409)."""


@dataclass(frozen=True)
class Job:
    id: str
    status: str
    created: bool  # False: this key was used before with the same file, so this is the earlier job


def create_job(
    conn: psycopg.Connection,
    board: str,
    file_name: str,
    data: bytes,
    idempotency_key: str,
    ui_trigger: str,
    *,
    source_tag: str | None = None,
) -> Job:
    """Store the file and queue it. A repeated key with the same file returns the earlier job and writes nothing.
    A repeated key with a different file raises KeyConflict. The key is unique per tenant (RLS limits the lookup to ours)."""
    sha256 = hashlib.sha256(data).hexdigest()
    has_tag_col = postings.table_ready(conn)
    if has_tag_col:
        row = conn.execute(
            """
            insert into import_jobs (tenant_id, uploaded_by_pod, uploaded_by_role, idempotency_key,
                                     board, file_name, file_sha256, file_bytes, source_tag)
            values (nullif(current_setting('app.tenant_id', true), ''), current_setting('app.pod_id', true),
                    current_setting('app.role', true), %s, %s, %s, %s, %s, %s)
            on conflict (tenant_id, idempotency_key) do nothing
            returning id, status
            """,
            (idempotency_key, board, file_name, sha256, data, source_tag or None),
        ).fetchone()
    else:
        row = conn.execute(
            """
            insert into import_jobs (tenant_id, uploaded_by_pod, uploaded_by_role, idempotency_key,
                                     board, file_name, file_sha256, file_bytes)
            values (nullif(current_setting('app.tenant_id', true), ''), current_setting('app.pod_id', true),
                    current_setting('app.role', true), %s, %s, %s, %s, %s)
            on conflict (tenant_id, idempotency_key) do nothing
            returning id, status
            """,
            (idempotency_key, board, file_name, sha256, data),
        ).fetchone()

    if row is None:
        # The key exists. Two uploads with the same key at the same moment end up here too: the second insert waits
        # for the first to commit, does nothing, and this lookup (a new statement) sees the committed job.
        earlier = conn.execute(
            "select id, status, file_sha256 from import_jobs where idempotency_key = %s", (idempotency_key,)
        ).fetchone()
        if earlier is None:  # not visible to us: no tenant context. Fail closed.
            raise PermissionError("no tenant context")
        if earlier[2] != sha256:
            raise KeyConflict()
        return Job(str(earlier[0]), earlier[1], created=False)

    job_id = str(row[0])
    outbox.enqueue(conn, "import.parse", f"import:{job_id}", {"job_id": job_id})
    emit(conn, "import_started", ui_trigger, {"job_id": job_id, "board": board})
    return Job(job_id, row[1], created=True)


def get_job(conn: psycopg.Connection, job_id: str) -> dict | None:
    """The job's status and counts, or None (unknown, or another tenant's: RLS hides it). Never the file or its rows."""
    row = conn.execute(
        """
        select id, board, status, rows, created, merged, needs_review, error_code
          from import_jobs where id = %s
        """,
        (job_id,),
    ).fetchone()
    if row is None:
        return None
    keys = ("job_id", "board", "status", "rows", "created", "merged", "needs_review", "error_code")
    job = dict(zip(keys, row))
    job["job_id"] = str(job["job_id"])
    return job


# ---------------------------------------------------------------------------------------------
# Fixing a needs-review row (row 05, SPEC-05 FR-05-04, FR-05-10)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FixResult:
    outcome: str  # queued | not_found | conflict
    row: dict | None  # the row as it now is (id, row_no, status, reason, raw, edited), for the reply; None if not_found


def queue_fix(conn: psycopg.Connection, job_id: str, row_id: str, typed: dict) -> FixResult:
    """Save the edited fields on the row and queue it for the worker. Imports nothing. In the caller's transaction.

    `typed`: the board's own field names (the web layer keeps only that board's editable fields) → the values typed.
    They are laid over the row's last edit, or its raw fields if it has none, so every other field is carried over.

    not_found: no such row in this job, a row RLS hides from the viewer (held for HR), or another pod's job (only the
    uploading pod may change a job's rows; RLS refuses the update too). conflict: the row can't be fixed now (being
    imported, imported, discarded, or a reason that isn't editable). Two submits at once: the second waits at the lock,
    then the conditional update finds the row no longer `needs_review` → conflict, and no second outbox row."""
    lock_for_update(conn, import_row_id=row_id)
    found = conn.execute(
        """
        select r.id::text, r.row_no, r.status, r.reason, r.raw, r.edited,
               j.uploaded_by_pod = nullif(current_setting('app.pod_id', true), '') as mine
          from import_rows r join import_jobs j on j.id = r.job_id
         where r.id = %s and r.job_id = %s
        """,
        (row_id, job_id),
    ).fetchone()
    if found is None or not found[6]:
        return FixResult(NOT_FOUND, None)
    row = dict(zip(("id", "row_no", "status", "reason", "raw", "edited"), found[:6]))

    base = row["edited"] or row["raw"]
    if not set(typed) <= set(base):
        raise ValueError("a fix may only change fields the row already has")
    edited = {**base, **typed}

    # The status is checked here, in the update, and nowhere before it: this one statement decides who wins.
    queued = conn.execute(
        """
        update import_rows
           set edited = %s, edited_at = now(), fix_round = fix_round + 1,
               fixed_by_role = current_setting('app.role', true), status = 'fix_queued'
         where id = %s and job_id = %s and status = 'needs_review' and reason = any(%s)
        returning fix_round
        """,
        (Jsonb(edited), row_id, job_id, list(EDITABLE_REASONS)),
    ).fetchone()
    if queued is None:
        return FixResult(CONFLICT, row)

    conn.execute(
        """
        insert into import_row_status (row_id, tenant_id, pod_id, job_id, status)
        values (%s, nullif(current_setting('app.tenant_id', true), ''), nullif(current_setting('app.pod_id', true), ''),
                %s, 'fix_queued')
        on conflict (row_id) do update set status = 'fix_queued', updated_at = now()
        """,
        (row_id, job_id),
    )
    outbox.enqueue(conn, FIX_KIND, f"import-fix:{row_id}:{queued[0]}", {"job_id": job_id, "row_id": row_id})
    return FixResult(QUEUED, {**row, "status": "fix_queued", "edited": edited})


def outcome_of(result: pool.RowResult) -> str:
    """The import_row_fixed outcome code for what pool.import_row did with a fixed row."""
    if result.status == pool.IMPORTED:
        return "created"
    if result.status == pool.MERGED:
        return "merged"
    if result.reason == "restricted_match":
        return "held_for_hr"  # the recruiter is told only "Held for HR review"
    if result.reason == "matches_two_candidates":
        return "matches_two_candidates"
    return "still_needs_review"


def record_fix(conn: psycopg.Connection, job_id: str, row_id: str, outcome: str, restricted: bool = False) -> None:
    """Write where the fix ended (the status the row's poll reads) and emit import_row_fixed. In the worker's
    transaction, with the import itself, so the poll never sees an outcome that didn't commit."""
    conn.execute(
        "update import_row_status set status = %s, updated_at = now() where row_id = %s",
        (STATUS_OF_OUTCOME[outcome], row_id),
    )
    properties = {"job_id": str(job_id), "row_id": str(row_id), "outcome": outcome}
    if restricted:  # the true outcome is stored; the console shows a viewer who can't see the candidate a held row
        properties["restricted"] = True
    emit(conn, "import_row_fixed", FIX_UI_TRIGGER, properties)
