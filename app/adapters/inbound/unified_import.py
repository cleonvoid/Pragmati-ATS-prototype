"""The `import.parse` handler of the unified import (an inbound adapter). C-01-007b, SPEC-01 FR-01-02 / FR-01-05.

The worker first calls start (the job reads `running`, committed on its own), then run_job(conn, payload) inside one
transaction, with the tenant and role `system` already set. The whole import is that one transaction: parse the file first, then import the rows one by one (so a person who appears twice
in one file merges into one record), then write the counts. If anything raises, all of it rolls back and the outbox
retries the job (3 attempts) while the job keeps reading `running`; after the last one the worker calls on_dead.

A file we can't use is not an error to retry: the job ends `failed` with a code, nothing is imported, and the outbox row
is done. The payload holds the job id only. Nothing here logs or raises with a name, email or phone.
"""

import time

import psycopg

from app.adapters.inbound import boards
from app.core import pool, postings
from app.core.events import emit

UI_TRIGGER = "import_worker"


def start(conn: psycopg.Connection, payload: dict) -> None:
    """The worker calls this in its own short transaction, committed before run_job. So `running` shows at once, and it
    stays if the import below rolls back or the worker dies: the job reads `running` until the retry finishes it."""
    conn.execute(
        "update import_jobs set status = 'running', started_at = now() where id = %s and status in ('queued', 'running')",
        (payload["job_id"],),
    )


def run_job(conn: psycopg.Connection, payload: dict) -> None:
    job_id = payload["job_id"]
    # The outbox row is locked already; this lock keeps the job's own row ours while we count.
    has_tag_col = postings.table_ready(conn)
    if has_tag_col:
        job = conn.execute(
            "select board, uploaded_by_role, status, file_bytes, source_tag from import_jobs where id = %s for update",
            (job_id,),
        ).fetchone()
    else:
        job = conn.execute(
            "select board, uploaded_by_role, status, file_bytes, null::text from import_jobs where id = %s for update",
            (job_id,),
        ).fetchone()
    if job is None:
        raise LookupError("import job not found")  # no such job in this tenant; the outbox retries, then on_dead
    board, uploaded_by_role, status, file_bytes, job_source_tag = job
    if status in ("done", "failed"):
        return  # finished already: running the same job twice changes nothing. (`queued` or `running`: go on.)

    started = time.perf_counter()
    try:
        if file_bytes is None:
            raise boards.BoardFileError(boards.FILE_UNREADABLE)
        rows = boards.parse_board(board, bytes(file_bytes))
    except boards.BoardFileError as err:
        _fail(conn, job_id, err.code)
        return

    import_job = pool.ImportJob(id=str(job_id), board=board, uploaded_by_role=uploaded_by_role, source_tag=job_source_tag)
    counts = {"created": 0, "merged": 0, "needs_review": 0, "held_for_hr": 0}
    for row in rows:
        result = pool.import_row(conn, import_job, row)
        if result.status == pool.IMPORTED:
            counts["created"] += 1
        elif result.status == pool.MERGED:
            counts["merged"] += 1
        elif result.reason == "restricted_match":
            counts["held_for_hr"] += 1  # the uploader sees only "N rows held for HR review"
        else:
            counts["needs_review"] += 1

    conn.execute(
        """
        update import_jobs
           set status = 'done', rows = %(rows)s, created = %(created)s, merged = %(merged)s,
               needs_review = %(needs_review)s, held_for_hr = %(held_for_hr)s,
               file_bytes = null, finished_at = now()
         where id = %(id)s
        """,
        {"id": job_id, "rows": len(rows), **counts},
    )
    emit(conn, "import_completed", UI_TRIGGER, {
        "job_id": str(job_id), "rows": len(rows), **counts, "duration_sec": round(time.perf_counter() - started, 3),
    })


def on_dead(conn: psycopg.Connection, payload: dict) -> None:
    """The outbox gave up on this job (3 failed attempts). The attempts rolled back, so the job is still queued."""
    job_id = payload["job_id"]
    ended = conn.execute(
        """
        update import_jobs set status = 'failed', error_code = 'retries_exhausted', file_bytes = null, finished_at = now()
         where id = %s and status in ('queued', 'running')
        returning id
        """,
        (job_id,),
    ).fetchone()
    if ended:
        emit(conn, "import_failed", UI_TRIGGER, {"job_id": str(job_id), "reason": "retries_exhausted"})


def _fail(conn: psycopg.Connection, job_id, code: str) -> None:
    conn.execute(
        "update import_jobs set status = 'failed', error_code = %s, file_bytes = null, finished_at = now() where id = %s",
        (code, job_id),
    )
    emit(conn, "import_failed", UI_TRIGGER, {"job_id": str(job_id), "reason": code})
