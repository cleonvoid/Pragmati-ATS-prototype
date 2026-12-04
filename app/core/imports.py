"""Import jobs, the web side of CB-F3: store the upload and queue it; the worker parses it later (C-01-007).

create_job runs in the caller's transaction, which already carries the tenant's settings (app.tenant_id, app.pod_id,
app.role). The tenant, pod and role are read from those settings in SQL, so a caller can't create a job for someone else.
It does three things together or not at all: insert the job (with the file), enqueue `import.parse`, emit `import_started`.
Nothing here parses the file, so the HTTP reply never waits for it (">25 CVs gives 504" is fixed by not parsing inline).
"""

import hashlib
from dataclasses import dataclass

import psycopg

from app.core import outbox
from app.core.events import emit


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
) -> Job:
    """Store the file and queue it. A repeated key with the same file returns the earlier job and writes nothing.
    A repeated key with a different file raises KeyConflict. The key is unique per tenant (RLS limits the lookup to ours)."""
    sha256 = hashlib.sha256(data).hexdigest()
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
