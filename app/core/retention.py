"""The retention sweep (SPEC-14 FR-14-10..12): erase candidates nobody has worked on for too long, without a person.

Due: not erased, and last activity (FR-14-11, the SQL function candidates_last_activity()) older than 365 days without
consent or 730 days with it. Each due candidate goes through erasure.erase(trigger="retention") in its own transaction,
so one refusal or failure never stops the batch: a refusal is counted by reason, any other failure is left for the next
day's sweep. One `retention_sweep` event per tenant, counts only.
"""

import time
from datetime import datetime

from app.core import erasure

RETENTION_DAYS_NO_CONSENT = 365
RETENTION_DAYS_CONSENT = 730
_SKIPPED = {"hire_exists": "skipped_hire", "bench_managed": "skipped_bench", "screening_in_progress": "skipped_screening"}


def due(tenant_id: str, now: datetime) -> list[str]:
    return erasure.due_for_retention(tenant_id, now, RETENTION_DAYS_NO_CONSENT, RETENTION_DAYS_CONSENT)


def sweep(now: datetime, *, dry_run: bool = False) -> dict:
    """One sweep of every tenant at `now`. Returns {tenant_id: {"erased", "skipped_hire", "skipped_bench",
    "skipped_screening"}}. dry_run: the due count as "erased", nothing written (refusals aren't known without trying)."""
    result = {}
    for tenant_id in erasure.tenant_ids():
        started = time.monotonic()
        counts = {"erased": 0, "skipped_hire": 0, "skipped_bench": 0, "skipped_screening": 0}
        ids = due(tenant_id, now)
        if dry_run:
            counts["erased"] = len(ids)
            result[tenant_id] = counts
            continue
        for cid in ids:
            try:
                erasure.erase(tenant_id, cid, trigger="retention", actor_pod="", actor_role="system")
                counts["erased"] += 1
            except erasure.Refused as refused:
                counts[_SKIPPED[refused.code]] += 1
            except Exception:  # NotFound (erased meanwhile), Busy, a DB error: tomorrow's sweep tries again
                pass
        result[tenant_id] = counts
        erasure.record_sweep(tenant_id, {**counts, "latency_ms": round((time.monotonic() - started) * 1000)})
    return result
