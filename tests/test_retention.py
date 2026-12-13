"""SPEC-14 AC-14-08: the retention sweep (FR-14-10, 11, 12).

The contract these tests pin for C-14-007:
- `app.core.retention.RETENTION_DAYS_NO_CONSENT == 365`, `RETENTION_DAYS_CONSENT == 730`.
- `app.core.retention.sweep(now: datetime, *, dry_run: bool = False) -> dict` → {tenant_id: {"erased",
  "skipped_hire", "skipped_bench", "skipped_screening", "skipped_import"}}: every tenant, as `system`; each due candidate through
  `erasure.erase(trigger="retention")`. Without dry_run: one `retention_sweep` event per tenant with those counts and
  `latency_ms`. dry_run: the same counts, nothing written.
- `python -m app.retention [--now YYYY-MM-DD] [--dry-run]` prints counts only; `python -m app.worker --now …` is refused.
- Last activity (FR-14-11): candidates created/updated, sources seen, notes, submittals (created, contacted, updated),
  shortlist items added, screening results updated, hires updated; FIX-06 and FIX-15 add more (SPEC-14 FR-14-11).
T-4: `now` is passed in, timestamps are backdated as the DB owner; no clock is mocked.
"""

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import add_candidates, make_shortlist, open_requisition

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def planted(admin, tenant: str = "silico", *, days: int, consent: bool) -> str:
    """A candidate whose own timestamps are `days` before NOW, with or without consent."""
    cid = add_candidates(admin, tenant, 1, skill="Retention14")[0]
    when = NOW - timedelta(days=days)
    admin.execute("update candidates set created_at = %s, updated_at = %s, consent_at = %s, consent_source = %s "
                  "where id = %s", (when, when, when if consent else None,
                                    "seed" if consent else "board_export_unverified", cid))
    return cid


def erased(admin, cid: str) -> bool:
    return admin.execute("select erased_at is not null from candidates where id = %s", (cid,)).fetchone()[0]


def sweep(dry_run: bool = False) -> dict:
    from app.core import retention

    return retention.sweep(NOW, dry_run=dry_run)


def test_retention_constants(seeded_db):
    from app.core import retention

    assert (retention.RETENTION_DAYS_NO_CONSENT, retention.RETENTION_DAYS_CONSENT) == (365, 730)


def test_due_by_each_rule_erased_inside_the_window_kept(fresh_db, admin_conn):
    due_no_consent = planted(admin_conn, days=366, consent=False)
    kept_no_consent = planted(admin_conn, days=364, consent=False)
    due_consent = planted(admin_conn, days=731, consent=True)
    kept_consent = planted(admin_conn, "carbon_bank", days=729, consent=True)
    counts = sweep()
    assert counts["silico"]["erased"] == 2 and counts["carbon_bank"]["erased"] == 0, counts
    assert erased(admin_conn, due_no_consent) and erased(admin_conn, due_consent)
    assert not erased(admin_conn, kept_no_consent) and not erased(admin_conn, kept_consent)
    triggers = [t for (t,) in admin_conn.execute("select ui_trigger from events where event_name = 'candidate_erased'")]
    assert triggers == ["retention", "retention"]


def test_refused_candidates_are_skipped_and_counted(fresh_db, admin_conn):
    hired = planted(admin_conn, days=400, consent=False)
    admin_conn.execute("insert into hires (tenant_id, candidate_id, pod_id, start_date, status, created_at, updated_at) "
                       "values ('silico', %(c)s, 'pod-a', '2027-01-04', 'sent', %(t)s, %(t)s)",
                       {"c": hired, "t": NOW - timedelta(days=400)})  # an old hire: hires.updated_at is activity too
    bench = str(admin_conn.execute("select candidate_id from candidate_sources where board = 'bench_erp' "
                                   "and external_ref not in ('ERP-ENG-111', 'ERP-ENG-136', 'ERP-ENG-137') "
                                   "and not exists (select 1 from hires h where h.candidate_id = candidate_sources.candidate_id) "
                                   "order by external_ref limit 1").fetchone()[0])
    old = NOW - timedelta(days=800)
    admin_conn.execute("update candidates set created_at = %s, updated_at = %s where id = %s", (old, old, bench))
    admin_conn.execute("update candidate_sources set seen_at = %s where candidate_id = %s", (old, bench))
    admin_conn.execute("update submittals set created_at = %s, contacted_at = %s, updated_at = %s "
                       "where candidate_id = %s", (old, old, old, bench))
    admin_conn.execute("update pod_notes set created_at = %s where candidate_id = %s", (old, bench))
    admin_conn.execute("update shortlist_items set added_at = %s where candidate_id = %s", (old, bench))
    screening = planted(admin_conn, days=400, consent=False)
    rid = open_requisition(admin_conn)
    run = admin_conn.execute(
        "insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, "
        "model_code, prompt_version, candidates, started_by_role) values ('silico', 'pod-a', %s, %s::uuid[], "
        "'{Go experience}', 'x', 'standin-v1', 'v1', 1, 'recruiter') returning id", (rid, [screening])).fetchone()[0]
    admin_conn.execute("insert into screening_results (run_id, tenant_id, pod_id, candidate_id, status, updated_at) "
                       "values (%s, 'silico', 'pod-a', %s, 'pending', %s)", (run, screening, old))

    counts = sweep()["silico"]
    assert (counts["skipped_hire"], counts["skipped_bench"], counts["skipped_screening"]) == (1, 1, 1), counts
    assert counts["erased"] == 0
    assert not any(erased(admin_conn, c) for c in (hired, bench, screening))
    event = admin_conn.execute("select properties, ui_trigger from events where event_name = 'retention_sweep' "
                               "and tenant_id = 'silico' order by id desc limit 1").fetchone()
    assert event, "one retention_sweep event per tenant"
    props, trigger = event
    assert set(props) == {"erased", "skipped_hire", "skipped_bench", "skipped_screening", "skipped_import", "failed",
                          "latency_ms"}  # failed: FIX-05, skipped_import: FIX-08
    assert (props["skipped_hire"], props["skipped_bench"], props["skipped_screening"]) == (1, 1, 1)
    assert trigger == "retention"


ACTIVITY = {  # FR-14-11: one recent activity of each kind keeps an old candidate (10 days ago)
    "source_seen": "insert into candidate_sources (tenant_id, candidate_id, board, seen_at) "
                   "values ('silico', %(c)s, 'topdev', %(t)s)",
    "pod_note": "insert into pod_notes (tenant_id, pod_id, candidate_id, body, created_at) "
                "values ('silico', 'pod-b', %(c)s, 'Follow up', %(t)s)",
    "submittal_created": "insert into submittals (tenant_id, candidate_id, pod_id, created_at, updated_at) "
                         "values ('silico', %(c)s, 'pod-a', %(t)s, %(old)s)",
    "submittal_contacted": "insert into submittals (tenant_id, candidate_id, pod_id, created_at, contacted_at, "
                           "updated_at) values ('silico', %(c)s, 'pod-a', %(old)s, %(t)s, %(old)s)",
    "submittal_updated": "insert into submittals (tenant_id, candidate_id, pod_id, created_at, updated_at) "
                         "values ('silico', %(c)s, 'pod-a', %(old)s, %(t)s)",
    "hire_updated": "insert into hires (tenant_id, candidate_id, pod_id, start_date, status, created_at, updated_at) "
                    "values ('silico', %(c)s, 'pod-a', '2027-01-04', 'cancelled', %(old)s, %(t)s)",
}


@pytest.mark.parametrize("kind", [*ACTIVITY, "shortlist_item", "screening_result"])
def test_recent_activity_of_each_kind_keeps_an_old_candidate(fresh_db, admin_conn, kind):
    cid = planted(admin_conn, days=400, consent=False)
    recent, old = NOW - timedelta(days=10), NOW - timedelta(days=400)
    if kind in ACTIVITY:
        admin_conn.execute(ACTIVITY[kind], {"c": cid, "t": recent, "old": old})
    elif kind == "shortlist_item":
        sl = make_shortlist(admin_conn, "silico", "pod-a", [cid])
        admin_conn.execute("update shortlist_items set added_at = %s where id = %s", (recent, sl["item_ids"][0]))
    else:
        rid = open_requisition(admin_conn)
        run = admin_conn.execute(
            "insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256, "
            "model_code, prompt_version, candidates, started_by_role) values ('silico', 'pod-a', %s, %s::uuid[], "
            "'{Go experience}', 'x', 'standin-v1', 'v1', 1, 'recruiter') returning id", (rid, [cid])).fetchone()[0]
        admin_conn.execute("insert into screening_results (run_id, tenant_id, pod_id, candidate_id, status, "
                           "band, score, updated_at) values (%s, 'silico', 'pod-a', %s, 'scored', 'B', 70, %s)", (run, cid, recent))
    assert sweep()["silico"]["erased"] == 0
    assert not erased(admin_conn, cid), f"{kind} 10 days ago must keep the candidate"


def test_dry_run_changes_nothing(fresh_db, admin_conn):
    cid = planted(admin_conn, days=400, consent=False)
    before = admin_conn.execute("select count(*), max(id) from events").fetchone()
    counts = sweep(dry_run=True)
    assert counts["silico"]["erased"] == 1
    assert not erased(admin_conn, cid)
    assert admin_conn.execute("select count(*), max(id) from events").fetchone() == before


def _run(module: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DB_NAME": "pragmati_test"}
    return subprocess.run([sys.executable, "-m", module, *args], cwd=ROOT, env=env, capture_output=True, text=True,
                          timeout=60)


def test_cli_dry_run_prints_counts_only(fresh_db, admin_conn):
    cid = planted(admin_conn, days=400, consent=False)
    name, email = admin_conn.execute("select full_name, email from candidates where id = %s", (cid,)).fetchone()
    later = (NOW + timedelta(days=1)).date().isoformat()
    done = _run("app.retention", "--now", later, "--dry-run")
    assert done.returncode == 0, done.stderr
    out = done.stdout + done.stderr
    assert "erased" in out and name not in out and email not in out and cid not in out
    assert not erased(admin_conn, cid)


def test_worker_refuses_now(seeded_db):
    done = _run("app.worker", "--now", "2030-01-01", "--once")
    assert done.returncode != 0


def test_worker_runs_the_sweep(seeded_db):
    """Once at start and every 24 h (FR-14-10): the loop calls retention.sweep and waits a day between runs."""
    from app import worker

    assert worker.RETENTION_SECONDS == 24 * 3600
    assert "retention.sweep(" in (ROOT / "app" / "worker.py").read_text(encoding="utf-8")
