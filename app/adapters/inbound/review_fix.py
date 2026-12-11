"""The `import.fix_row` handler: import a needs-review row the recruiter fixed (row 05, SPEC-05 FR-05-05, FR-05-12).

The fix POST (app/web/imports.py) only saved the edited fields and queued this job (app.core.imports.queue_fix). The
worker calls run_job(conn, payload) in one transaction, as role `system`, with the tenant set. It runs the same import
as an upload, pool.import_row, with `fix_of` so the result is written on the row being fixed. Then record_fix writes
the outcome for the row's poll and emits import_row_fixed, in that same transaction.

Lock order (CLAUDE.md Rules): the worker holds the outbox row; then the import row, through lock_for_update; a merge
then locks the candidate (inside pool._merge), which is later in the order.

The payload is {job_id, row_id}. Nothing here logs or raises with a name, email or phone.
"""

import psycopg

from app.adapters.inbound import boards
from app.core import imports, pool, postings
from app.core.locks import lock_for_update


def run_job(conn: psycopg.Connection, payload: dict) -> None:
    job_id, row_id = payload["job_id"], payload["row_id"]
    lock_for_update(conn, import_row_id=row_id)
    has_tag_col = postings.table_ready(conn)
    tag_expr = "j.source_tag" if has_tag_col else "null::text"
    found = conn.execute(
        f"""
        select r.row_no, r.status, r.edited, r.fixed_by_role, j.board, j.uploaded_by_role, {tag_expr}
          from import_rows r join import_jobs j on j.id = r.job_id
         where r.id = %s and r.job_id = %s
        """,
        (row_id, job_id),
    ).fetchone()
    if found is None or found[1] != "fix_queued":
        return  # done already (or gone): running the same fix twice changes nothing
    row_no, _, edited, fixed_by_role, board, uploaded_by_role, job_source_tag = found

    # The edited row is in the board's own shape, so it goes through the same mapping as an upload (one mapping).
    row = boards.row_from_raw(board, row_no, edited)
    result = pool.import_row(
        conn,
        pool.ImportJob(id=job_id, board=board, uploaded_by_role=fixed_by_role, source_tag=job_source_tag),
        row,
        fix_of=row_id,
    )
    # An HR exec's fix that went to a candidate the uploader can't see: the event says so, and the console shows the
    # uploader's pod a held row instead (B-30). The worker (role system) sees every candidate.
    restricted = bool(result.candidate_id) and not pool.sees_restricted(uploaded_by_role) and conn.execute(
        "select confidentiality_tier <> 'standard' from candidates where id = %s", (result.candidate_id,)).fetchone()[0]
    imports.record_fix(conn, job_id, row_id, imports.outcome_of(result), restricted=restricted)


def on_dead(conn: psycopg.Connection, payload: dict) -> None:
    """The outbox gave up (3 failed attempts; each rolled back). The row goes back to review with its reason and its
    edited values, so the recruiter can submit again."""
    job_id, row_id = payload["job_id"], payload["row_id"]
    lock_for_update(conn, import_row_id=row_id)
    back = conn.execute(
        "update import_rows set status = 'needs_review' where id = %s and job_id = %s and status = 'fix_queued' returning id",
        (row_id, job_id),
    ).fetchone()
    if back is not None:
        imports.record_fix(conn, job_id, row_id, "fix_failed")
