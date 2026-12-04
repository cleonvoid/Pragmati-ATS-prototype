"""AC-02-17: the clinic task 2 sheet (fixtures/clinic_task2_ids.md) is usable by five participants.

Each row: a candidate who exists after clinic task 1's three imports and has no hire, an obviously fake 12-digit ID
that nothing else uses, and an 11-digit typo of that ID (one digit dropped). Format pinned in conftest.clinic_sheet_rows.
"""

import re

from conftest import CB_SEED, CLINIC_SHEET, clinic_sheet_rows, import_fixtures, login


def test_clinic_sheet_has_five_well_formed_rows():
    rows = clinic_sheet_rows()
    assert [r["n"] for r in rows] == [1, 2, 3, 4, 5]
    for r in rows:
        assert re.fullmatch(r"[0-9]{12}", r["valid"]), r["n"]
        assert re.fullmatch(r"[0-9]{11}", r["typo"]), r["n"]
        assert any(r["valid"][:i] + r["valid"][i + 1:] == r["typo"] for i in range(12)), "the typo drops one digit"
    assert len({r["valid"] for r in rows}) == 5
    assert len({r["name"] for r in rows}) == 5


def test_clinic_sheet_ids_collide_with_nothing_seeded():
    valid = {r["valid"] for r in clinic_sheet_rows()}
    seeded = {w["national_id"] for w in CB_SEED["peoplecore_workers"]} | {h["national_id"] for h in CB_SEED["hires"]}
    assert valid.isdisjoint(seeded)


def test_clinic_sheet_candidates_exist_after_task1_without_a_hire(fresh_db, client, admin_conn):
    login(client, "cb_recruiter")
    import_fixtures(client)
    for r in clinic_sheet_rows():
        found = admin_conn.execute(
            "select id, confidentiality_tier from candidates where tenant_id = 'carbon_bank' and full_name = %s", (r["name"],)
        ).fetchall()
        assert len(found) == 1, f"row {r['n']}: exactly one candidate with that name"
        assert found[0][1] == "standard"
        assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (found[0][0],)).fetchone()[0] == 0
        assert admin_conn.execute(
            "select count(*) from sim_peoplecore_workers where national_id = %s", (r["valid"],)).fetchone()[0] == 0


def test_clinic_sheet_task_steps_are_in_the_decided_order():
    text = CLINIC_SHEET.read_text(encoding="utf-8").lower()
    steps = ["typo", "lock on", "fix", "held", "lock off", "sent"]
    positions = [text.find(s) for s in steps]
    assert all(p >= 0 for p in positions) and positions == sorted(positions)
