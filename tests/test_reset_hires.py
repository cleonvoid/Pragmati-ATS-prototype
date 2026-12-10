"""AC-02-18: `python -m app.seed --reset-hires` clears only the hand-off data, so task 1's imports survive.

It deletes every hire and every hire.handoff outbox row, removes the workers the simulator received (hire_ref set),
puts the lock back to auto and re-inserts the three seeded hires as `accepted`. Candidates, imports, notes, submittals,
seeded PeopleCore workers and stored events are untouched.
"""

import subprocess
import sys

from conftest import (
    clinic_sheet_rows,
    fault_state,
    set_fault,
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


def test_reset_hires_leaves_silico_placements_exactly_as_they_were(fresh_db, admin_conn):
    """Hoang, Dec 4 (during C-03-002): `--reset-hires` is Carbon Bank only. After a Silico placement (ERP-ENG-136 placed by
    Pod A: hire sent, its outbox row done, candidate `placed`, Pod A's submittal `placed`, Pod B's `withdrawn`), the reset
    leaves the Silico hire, its outbox row, the engineer's availability and every submittal exactly as they were.
    The state is set up by SQL, as a placement leaves it, so this test checks the reset alone. The Silico reset is parked."""
    from conftest import engineer_id

    cid = engineer_id(admin_conn, "ERP-ENG-136")
    (hid,) = admin_conn.execute(
        "insert into hires (tenant_id, pod_id, candidate_id, start_date, status, round) "
        "values ('silico', 'pod-a', %s, current_date + 14, 'sent', 1) returning id::text", (cid,)).fetchone()
    admin_conn.execute(
        "insert into outbox (tenant_id, kind, idempotency_key, payload, status, attempts) "
        "values ('silico', 'hire.handoff', %s, jsonb_build_object('hire_id', %s::text), 'done', 1)", (f"handoff:{hid}:1", hid))
    admin_conn.execute("update candidates set availability = 'placed', available_from = null where id = %s", (cid,))
    admin_conn.execute(
        "update submittals set status = case pod_id when 'pod-a' then 'placed' else 'withdrawn' end, "
        "hire_id = case pod_id when 'pod-a' then %s::uuid end, "
        "availability_before = case pod_id when 'pod-a' then 'assigned' end where candidate_id = %s", (hid, cid))

    def silico_state():
        return {
            "hires": admin_conn.execute("select id::text, status, pod_id from hires where tenant_id = 'silico' order by id").fetchall(),
            "outbox": admin_conn.execute(
                "select idempotency_key, status, attempts from outbox where tenant_id = 'silico' order by id").fetchall(),
            "candidate": admin_conn.execute("select availability, available_from from candidates where id = %s", (cid,)).fetchone(),
            "submittals": admin_conn.execute(
                "select pod_id, status, hire_id::text, availability_before, updated_at from submittals "
                "where tenant_id = 'silico' order by id").fetchall(),
        }

    before = silico_state()
    assert before["candidate"][0] == "placed" and ("pod-b", "withdrawn") in [(s[0], s[1]) for s in before["submittals"]]
    done = subprocess.run([sys.executable, "-m", "app.seed", "--reset-hires"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-300:]
    assert silico_state() == before
    carbon = admin_conn.execute("select status, count(*) from hires where tenant_id = 'carbon_bank' group by 1").fetchall()
    assert carbon == [("accepted", 3)], "Carbon Bank's three seeded hires are restored as before"


def test_reset_hires_clears_the_fault_plan(fresh_db, sims_server):
    """Row 16 (Hoang, Dec 10): the sims fault plan is global, so a fault left from a rehearsal would fail either tenant's
    next AI calls on camera. Every reset leaves "No fault"; --reset does it by re-migrating, --reset-hires here."""
    set_fault("timeout", 3)
    assert fault_state() == {"kind": "timeout", "remaining": 3}
    done = subprocess.run([sys.executable, "-m", "app.seed", "--reset-hires"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert fault_state() == {"kind": "none", "remaining": 0}
    assert "fault plan cleared" in done.stdout
