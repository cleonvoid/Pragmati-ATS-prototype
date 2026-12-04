"""AC-02-18: `python -m app.seed --reset-hires` clears only the hand-off data, so task 1's imports survive.

It deletes every hire and every hire.handoff outbox row, removes the workers the simulator received (hire_ref set),
puts the lock back to auto and re-inserts the three seeded hires as `accepted`. Candidates, imports, notes, submittals,
seeded PeopleCore workers and stored events are untouched.
"""

import subprocess
import sys

from conftest import (
    clinic_sheet_rows,
    confirm,
    hire_fields,
    import_fixtures,
    login,
    make_due,
    offer,
    run_worker,
    seeded_hire_id,
    set_lock,
)

KEPT = ("candidates", "import_jobs", "import_rows", "pod_notes", "events", "submittals")


def counts(conn) -> dict:
    return {t: conn.execute(f"select count(*) from {t}").fetchone()[0] for t in KEPT}


def run_task2(client, conn, row) -> None:
    cand = str(conn.execute(
        "select id from candidates where tenant_id = 'carbon_bank' and full_name = %s", (row["name"],)).fetchone()[0])
    offer(client, cand, row["typo"])
    set_lock("on")
    offer(client, cand, row["valid"])
    run_worker()
    set_lock("off")
    make_due(include_held=True)
    run_worker()
    assert conn.execute("select status from hires where candidate_id = %s", (cand,)).fetchone()[0] == "sent"


def test_reset_hires_keeps_imports_and_restores_seeded_hires(unlocked, client, admin_conn):
    login(client, "cb_recruiter")
    import_fixtures(client)
    rows = clinic_sheet_rows()
    run_task2(client, admin_conn, rows[0])
    run_task2(client, admin_conn, rows[1])
    hid = seeded_hire_id(admin_conn, "valid")
    confirm(client, hid, **hire_fields(admin_conn, hid))
    run_worker()
    set_lock("on")
    before = counts(admin_conn)

    done = subprocess.run([sys.executable, "-m", "app.seed", "--reset-hires"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout[-300:] + done.stderr[-300:]
    for row in rows:
        assert row["valid"] not in done.stdout and row["name"] not in done.stdout, "prints counts only"

    assert admin_conn.execute("select status, count(*) from hires group by status").fetchall() == [("accepted", 3)]
    assert admin_conn.execute("select count(*) from outbox where kind = 'hire.handoff'").fetchone()[0] == 0
    assert admin_conn.execute("select count(*) from sim_peoplecore_workers where hire_ref is not null").fetchone()[0] == 0
    assert admin_conn.execute("select count(*) from sim_peoplecore_workers").fetchone()[0] > 0, "seeded workers stay"
    assert admin_conn.execute("select value from sim_settings where key = 'payroll_lock_override'").fetchone()[0] == "auto"
    kept = {k: v for k, v in before.items() if k != "events"}
    assert {k: v for k, v in counts(admin_conn).items() if k != "events"} == kept
    # AC-02-32: events are only added to (one demo_reset, counts only), never deleted
    assert counts(admin_conn)["events"] == before["events"] + 1
    marker = admin_conn.execute(
        "select tenant_id, ui_trigger, properties from events where event_name = 'demo_reset' order by id desc limit 1"
    ).fetchone()
    assert marker[0] == "carbon_bank" and marker[1] == "seed_reset_hires"
    assert set(marker[2]) == {"hires", "outbox_rows", "workers"} and marker[2]["hires"] >= 3

    set_lock("off")
    run_task2(client, admin_conn, rows[0])
