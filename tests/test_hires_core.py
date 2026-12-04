"""C-02-006a: the hires core's rules, called directly (no HTTP, no worker): confirm and record_offer.

AC-02-01 (queue), 02, 03, 05, 08 (double confirm), 15 (message text), 19, 20 (core), 22, 23, 30 (message + reason code).
The directory is the real PeopleCoreDirectory over real HTTP to the sims process (conftest `sims_server`), as in
test_handoff_core.py. The web routes (C-02-008) and the worker (C-02-007) have their own tests; this file proves the rules.

Name keywords for `pytest -k`: confirm, validate, duplicate, one_open.
"""

import threading
import uuid
from contextlib import contextmanager
from datetime import date

import psycopg
import pytest

from conftest import (
    CLOSED_URL,
    app_dsn,
    free_cb_candidates,
    handoff_rows,
    hire,
    hire_events,
    new_cccd,
    seeded_hire_id,
    set_lock,
    set_persona,
    sim_api,
)

START = date(2027, 1, 4)


@contextmanager
def core(role="recruiter"):
    """A pragmati_app connection with the CB recruiter's tenant context: what the web layer hands the core."""
    with psycopg.connect(app_dsn()) as conn:
        with conn.transaction():
            set_persona(conn, "carbon_bank", "cb-ta", role)
            yield conn


def fields(national_id, branch_code="CB-HN-01", start_date=START):
    from app.core.hires import HireFields

    return HireFields(national_id=national_id, branch_code=branch_code, start_date=start_date)


def confirm(hire_id, national_id, **kw):
    """hires.confirm as the web layer calls it: the tenant's own adapters, in one transaction that commits."""
    from app.adapters.auto_approve import AutoApprove
    from app.adapters.carbon_bank import PeopleCoreDirectory
    from app.core import hires

    with core() as conn:
        return hires.confirm(conn, hire_id, fields(national_id, **kw), PeopleCoreDirectory(), AutoApprove())


def record_offer(candidate_id, national_id, **kw):
    from app.adapters.auto_approve import AutoApprove
    from app.adapters.carbon_bank import PeopleCoreDirectory
    from app.core import hires

    with core() as conn:
        return hires.record_offer(conn, candidate_id, fields(national_id, **kw), PeopleCoreDirectory(), AutoApprove())


def an_accepted_hire(conn, candidate_id, national_id=None, branch_code="CB-HN-01") -> str:
    return str(conn.execute(
        "insert into hires (tenant_id, pod_id, candidate_id, national_id, branch_code, start_date, status) "
        "values ('carbon_bank', 'cb-ta', %s, %s, %s, current_date + 14, 'accepted') returning id",
        (candidate_id, national_id, branch_code),
    ).fetchone()[0])


# AC-02-01 (queue half) ---------------------------------------------------------------------------------


def test_confirm_valid_hire_is_queued_with_one_outbox_row(unlocked, admin_conn):
    """AC-02-01: Confirm → queued, round 1, one outbox row holding only the hire id, hire_validated."""
    hid = seeded_hire_id(admin_conn, "valid")
    result = confirm(hid, hire(admin_conn, hid)["national_id"])
    assert (result.hire_id, result.status, result.reason) == (hid, "queued", None)
    h = hire(admin_conn, hid)
    assert (h["status"], h["round"], h["reason"]) == ("queued", 1, None)
    assert h["validated_at"] is not None
    (row,) = handoff_rows(admin_conn, hid)
    assert row["payload"] == {"hire_id": hid}, "the outbox holds the hire id and nothing else"
    assert row["idempotency_key"] == f"handoff:{hid}:1"
    assert row["status"] == "pending"
    assert hire_events(admin_conn, hid) == ["hire_validated"]


# AC-02-02, 03, 19: validation --------------------------------------------------------------------------


def test_validate_malformed_id_is_rejected_and_never_reaches_the_outbox(unlocked, admin_conn, peoplecore_requests):
    """AC-02-02: the 11-digit hire → rejected national_id_malformed, no outbox row, no call to PeopleCore, hire_rejected."""
    hid = seeded_hire_id(admin_conn, "bad_cccd_11_digits")
    result = confirm(hid, hire(admin_conn, hid)["national_id"])
    assert (result.status, result.reason) == ("rejected", "national_id_malformed")
    h = hire(admin_conn, hid)
    assert (h["status"], h["reason"], h["round"]) == ("rejected", "national_id_malformed", 0)
    assert handoff_rows(admin_conn, hid) == []
    assert peoplecore_requests == [], "caught before any call to PeopleCore"
    assert hire_events(admin_conn, hid) == ["hire_rejected"]


def test_validate_rejected_hire_is_corrected_through_confirm(unlocked, admin_conn):
    """AC-02-02: the same hire, fixed ID → queued; one hire, events typo → fix."""
    hid = seeded_hire_id(admin_conn, "bad_cccd_11_digits")
    confirm(hid, "99900012345")
    fixed = confirm(hid, new_cccd())
    assert fixed.status == "queued"
    assert hire(admin_conn, hid)["round"] == 1
    assert len(handoff_rows(admin_conn, hid)) == 1
    assert hire_events(admin_conn, hid) == ["hire_rejected", "hire_validated"]
    assert admin_conn.execute("select count(*) from hires where id = %s", (hid,)).fetchone()[0] == 1


def test_validate_peoplecore_worker_id_and_unknown_branch(unlocked, admin_conn):
    """AC-02-03: an ID already on a PeopleCore worker; a branch PeopleCore doesn't know."""
    worker_id = admin_conn.execute("select national_id from sim_peoplecore_workers limit 1").fetchone()[0]
    a, b = free_cb_candidates(admin_conn, 2)
    h1, h2 = an_accepted_hire(admin_conn, a), an_accepted_hire(admin_conn, b)
    assert confirm(h1, worker_id).reason == "national_id_duplicate_hcm"
    assert confirm(h2, new_cccd(), branch_code="CB-XX-99").reason == "branch_code_unknown"
    assert handoff_rows(admin_conn, h1) == [] and handoff_rows(admin_conn, h2) == []


def test_validate_spaces_around_the_id_are_trimmed_and_saved_trimmed(unlocked, admin_conn):
    """AC-02-03: an unused 12-digit ID with spaces around it is not malformed, and what is stored is the trimmed ID."""
    (cand,) = free_cb_candidates(admin_conn, 1)
    hid, nid = an_accepted_hire(admin_conn, cand), new_cccd()
    assert confirm(hid, f"  {nid} ").status == "queued"
    assert hire(admin_conn, hid)["national_id"] == nid


def test_validate_missing_id_or_branch_is_rejected_by_the_directory(unlocked, admin_conn, peoplecore_requests):
    """AC-02-19: an empty (or blank) national ID or branch → the adapter's reason code; nothing stored but NULL, nothing sent."""
    a, b, c = free_cb_candidates(admin_conn, 3)
    h1, h2, h3 = (an_accepted_hire(admin_conn, x) for x in (a, b, c))
    assert confirm(h1, "").reason == "national_id_missing"
    assert confirm(h2, "   ").reason == "national_id_missing"
    assert confirm(h3, new_cccd(), branch_code="").reason == "branch_code_missing"
    assert hire(admin_conn, h1)["national_id"] is None, "an empty ID is saved as NULL (the column is nullable)"
    assert all(handoff_rows(admin_conn, h) == [] for h in (h1, h2, h3))
    assert peoplecore_requests == []


def test_validate_directory_down_leaves_the_hire_as_it_was(unlocked, admin_conn, monkeypatch):
    """PeopleCore can't be asked → DirectoryUnavailable, and (the caller's transaction rolling back) the hire is as it was."""
    from app.ports import DirectoryUnavailable

    hid = seeded_hire_id(admin_conn, "valid")
    before = hire(admin_conn, hid)
    monkeypatch.setenv("PEOPLECORE_URL", CLOSED_URL)
    with pytest.raises(DirectoryUnavailable):
        confirm(hid, new_cccd(), branch_code="CB-HN-02")
    assert hire(admin_conn, hid) == before
    assert handoff_rows(admin_conn, hid) == [] and hire_events(admin_conn, hid) == []


def test_validate_works_while_the_payroll_is_locked(unlocked, admin_conn):
    """AC-02-04 (validation half): the lock freezes writes to PeopleCore, not reads, so Confirm still validates."""
    set_lock("on")
    hid = seeded_hire_id(admin_conn, "payroll_lock_demo")
    assert confirm(hid, hire(admin_conn, hid)["national_id"]).status == "queued"


# AC-02-15, 30: the message text ----------------------------------------------------------------------


def test_messages_fixed_text_for_every_reason_code():
    """AC-02-15, AC-02-30: each reason has one fixed message. For Carbon Bank (system name PeopleCore) the texts are the
    SPEC's; none can hold a value (no digits besides "12 digits"); the templates themselves name no client system."""
    from app.config.tenants import message_names
    from app.core.events import REASON_CODES
    from app.core.hires import MESSAGES, describe

    shown = {code: describe(code, **message_names("carbon_bank")) for code in MESSAGES}
    assert shown["system_locked"] == "Waiting for the payroll lock to lift"
    assert shown["national_id_missing"] == "National ID is required"
    assert shown["branch_code_missing"] == "Branch code is required"
    assert shown["national_id_malformed"] == "National ID must be 12 digits"
    assert shown["branch_code_unknown"] == "This branch code isn't in PeopleCore's branch list"
    assert shown["national_id_duplicate_hcm"] == "This ID is already on a PeopleCore worker"
    assert shown["national_id_duplicate_pending"] == "This ID is already on a hire that is queued or held"
    assert shown["hire_ref_conflict"] == "Already in PeopleCore with different details, contact HR"
    assert shown["http_error"] == "PeopleCore refused this hand-off, contact HR"
    assert shown["start_date_invalid"] == "Start date must be a date"
    assert shown["hire_queued_or_held"] == "This candidate already has a hire that is queued or held"
    assert shown["hire_failed"] == "This candidate's hire failed to send: retry or cancel it on the Hires page"
    for code in ("national_id_missing", "branch_code_missing", "national_id_malformed", "branch_code_unknown",
                 "national_id_duplicate_hcm", "national_id_duplicate_pending", "hire_ref_conflict", "http_error",
                 "retries_exhausted", "system_locked"):
        assert code in REASON_CODES, f"{code} must be allowed in events"
    assert not any(ch.isdigit() for ch in "".join(m for m in shown.values() if "12 digits" not in m))
    assert not any(w in m.lower() for m in MESSAGES.values() for w in ("peoplecore", "bench erp", "payroll", "vn-paysync"))


def test_reason_codes_reach_events_for_every_rejection(unlocked, admin_conn):
    """AC-02-15: hire_rejected carries the reason code (a code from the fixed list, never a value)."""
    hid = seeded_hire_id(admin_conn, "bad_cccd_11_digits")
    confirm(hid, "99900012345")
    props = admin_conn.execute(
        "select properties from events where event_name = 'hire_rejected' and properties->>'hire_id' = %s", (hid,)
    ).fetchone()[0]
    assert props == {"hire_id": hid, "reason": "national_id_malformed"}


# AC-02-05: duplicates of a waiting hire ------------------------------------------------------------


@pytest.mark.parametrize("waiting_status", ["queued", "held"])
def test_duplicate_pending_hire_is_rejected_while_the_other_is_queued_or_held(unlocked, admin_conn, waiting_status):
    """AC-02-05: a second hire with the ID of a queued (or held) hire → rejected national_id_duplicate_pending, no outbox row."""
    a, b = free_cb_candidates(admin_conn, 2)
    first, second, nid = an_accepted_hire(admin_conn, a), an_accepted_hire(admin_conn, b), new_cccd()
    assert confirm(first, nid).status == "queued"
    if waiting_status == "held":  # the worker does this in C-02-007; here the state is set directly
        admin_conn.execute("update hires set status = 'held' where id = %s", (first,))
    result = confirm(second, nid)
    assert (result.status, result.reason) == ("rejected", "national_id_duplicate_pending")
    assert handoff_rows(admin_conn, second) == []
    assert hire(admin_conn, first)["status"] == waiting_status, "the waiting hire is untouched"
    assert hire(admin_conn, second)["national_id"] == nid, "the rejected form keeps the value, to be shown for fixing"


def test_duplicate_pending_two_confirms_at_once_queue_exactly_one(unlocked, admin_conn):
    """AC-02-05: two hires confirmed with one ID at the same moment → one queued, one rejected (the partial unique index)."""
    a, b = free_cb_candidates(admin_conn, 2)
    ids, nid = [an_accepted_hire(admin_conn, a), an_accepted_hire(admin_conn, b)], new_cccd()
    results = [None, None]

    def run(i):
        results[i] = confirm(ids[i], nid)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted((r.status, r.reason) for r in results) == [("queued", None), ("rejected", "national_id_duplicate_pending")]
    assert sum(len(handoff_rows(admin_conn, h)) for h in ids) == 1


def test_duplicate_pending_ignores_a_sent_hire(unlocked, admin_conn):
    """A sent hire's ID is PeopleCore's business (duplicate_hcm), not a pending duplicate: only queued/held count."""
    a, b = free_cb_candidates(admin_conn, 2)
    first, second, nid = an_accepted_hire(admin_conn, a, national_id=new_cccd()), an_accepted_hire(admin_conn, b), new_cccd()
    admin_conn.execute("update hires set national_id = %s, status = 'sent' where id = %s", (nid, first))
    assert confirm(second, nid).status == "queued", "no PeopleCore worker has it in this test, and `sent` doesn't block"


# AC-02-08: double confirm ----------------------------------------------------------------------------


def test_confirm_twice_second_is_a_conflict_and_there_is_one_outbox_row(unlocked, admin_conn):
    """AC-02-08: Confirm on a queued hire → HireConflict (the web layer's 409); still one outbox row, one round."""
    from app.core.hires import HireConflict

    hid = seeded_hire_id(admin_conn, "valid")
    nid = hire(admin_conn, hid)["national_id"]
    confirm(hid, nid)
    with pytest.raises(HireConflict):
        confirm(hid, nid)
    assert len(handoff_rows(admin_conn, hid)) == 1 and hire(admin_conn, hid)["round"] == 1


@pytest.mark.parametrize("status", ["queued", "held", "sent", "failed", "cancelled"])
def test_confirm_only_from_accepted_or_rejected(unlocked, admin_conn, status):
    """FR-02-02: any other status → HireConflict, and nothing about the hire changes."""
    from app.core.hires import HireConflict

    (cand,) = free_cb_candidates(admin_conn, 1)
    hid = an_accepted_hire(admin_conn, cand, national_id=new_cccd())
    admin_conn.execute("update hires set status = %s where id = %s", (status, hid))
    before = hire(admin_conn, hid)
    with pytest.raises(HireConflict):
        confirm(hid, new_cccd())
    assert hire(admin_conn, hid) == before


def test_confirm_unknown_or_invisible_hire_is_not_found(unlocked, admin_conn):
    """An unknown id, and an exec_band_L9 candidate's hire for a recruiter, are both HireNotFound (the web layer's 404)."""
    from app.core.hires import HireNotFound

    with pytest.raises(HireNotFound):
        confirm(str(uuid.uuid4()), new_cccd())
    l9 = str(admin_conn.execute(
        "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'exec_band_L9'").fetchone()[0])
    hid = an_accepted_hire(admin_conn, l9)
    with pytest.raises(HireNotFound):
        confirm(hid, new_cccd())


def test_confirm_needs_the_approval_port_to_say_yes(unlocked, admin_conn):
    """The core step "confirm to offer after the approval says yes": a no leaves the hire untouched."""
    from app.adapters.carbon_bank import PeopleCoreDirectory
    from app.core import hires

    class Never:
        def is_approved(self, tenant_id, subject_id):
            return False

    hid = seeded_hire_id(admin_conn, "valid")
    before = hire(admin_conn, hid)
    with pytest.raises(hires.HireConflict):
        with core() as conn:
            hires.confirm(conn, hid, fields(new_cccd()), PeopleCoreDirectory(), Never())
    assert hire(admin_conn, hid) == before


# AC-02-20, 22, 23: record_offer and the one-open-hire rule ----------------------------------------


def test_one_open_record_offer_creates_one_hire_and_validates_it(unlocked, admin_conn):
    """FR-02-07: no hire yet → one new hire, confirmed at once (validated at offer time)."""
    (cand,) = free_cb_candidates(admin_conn, 1)
    result = record_offer(cand, new_cccd())
    assert result.status == "queued"
    rows = admin_conn.execute("select id, status from hires where candidate_id = %s", (cand,)).fetchall()
    assert [r[1] for r in rows] == ["queued"]
    assert len(handoff_rows(admin_conn, str(rows[0][0]))) == 1


def test_one_open_typo_then_fix_updates_the_same_hire(unlocked, admin_conn):
    """AC-02-20 (core): offer with a typo → rejected; the corrected offer updates that hire and never inserts a second;
    the events for one hire_id read rejected → validated."""
    (cand,) = free_cb_candidates(admin_conn, 1)
    typo = record_offer(cand, "12345678901")
    assert typo.status == "rejected"
    fixed = record_offer(cand, new_cccd())
    assert fixed.status == "queued" and fixed.hire_id == typo.hire_id
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (cand,)).fetchone()[0] == 1
    assert hire_events(admin_conn, typo.hire_id) == ["hire_rejected", "hire_validated"]


@pytest.mark.parametrize(
    "status, code",
    [("queued", "hire_queued_or_held"), ("held", "hire_queued_or_held"), ("failed", "hire_failed")],
)
def test_one_open_second_offer_is_a_conflict_while_queued_held_or_failed(unlocked, admin_conn, status, code):
    """AC-02-20 (core): a candidate whose hire is queued / held / failed → HireConflict with the fixed message code;
    nothing changes."""
    from app.core.hires import HireConflict

    (cand,) = free_cb_candidates(admin_conn, 1)
    hid = an_accepted_hire(admin_conn, cand, national_id=new_cccd())
    admin_conn.execute("update hires set status = %s where id = %s", (status, hid))
    before = hire(admin_conn, hid)
    with pytest.raises(HireConflict) as caught:
        record_offer(cand, new_cccd())
    assert caught.value.code == code
    assert hire(admin_conn, hid) == before
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (cand,)).fetchone()[0] == 1


def test_one_open_two_offers_at_once_leave_one_hire(unlocked, admin_conn):
    """AC-02-20 (core): two offers for one candidate at the same moment → one hire row; the loser is a HireConflict."""
    from app.core.hires import HireConflict

    (cand,) = free_cb_candidates(admin_conn, 1)
    outcomes = [None, None]

    def run(i):
        try:
            outcomes[i] = record_offer(cand, new_cccd()).status
        except HireConflict as exc:
            outcomes[i] = f"conflict:{exc.code}"

    threads = [threading.Thread(target=run, args=(i,)) for i in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (cand,)).fetchone()[0] == 1
    assert sorted(outcomes, key=str)[1] == "queued" and sorted(outcomes, key=str)[0].startswith("conflict:"), outcomes


@pytest.mark.parametrize("closed", ["sent", "cancelled"])
def test_one_open_a_sent_or_cancelled_hire_allows_a_new_one(unlocked, admin_conn, closed):
    """AC-02-22: sent and cancelled don't block: the candidate gets a new hire next to the old one."""
    (cand,) = free_cb_candidates(admin_conn, 1)
    old = an_accepted_hire(admin_conn, cand, national_id=new_cccd())
    admin_conn.execute("update hires set status = %s where id = %s", (closed, old))
    result = record_offer(cand, new_cccd())
    assert result.status == "queued" and result.hire_id != old
    rows = admin_conn.execute("select status from hires where candidate_id = %s order by created_at", (cand,)).fetchall()
    assert [r[0] for r in rows] == [closed, "queued"]


def test_one_open_rehire_with_a_peoplecore_workers_id_is_rejected(unlocked, admin_conn):
    """AC-02-23: a candidate whose hire was sent offers the same ID again (now a PeopleCore worker) → rejected
    national_id_duplicate_hcm by the directory; no outbox row."""
    (cand,) = free_cb_candidates(admin_conn, 1)
    nid = new_cccd()
    old = an_accepted_hire(admin_conn, cand, national_id=nid)
    sent = {"hire_ref": old, "national_id": nid, "full_name": "Sent Earlier", "branch_code": "CB-HN-01", "start_date": "2027-01-04"}
    assert sim_api("POST", "/api/hires", json=sent, headers={"Idempotency-Key": "earlier"}).status_code == 201
    admin_conn.execute("update hires set status = 'sent' where id = %s", (old,))
    result = record_offer(cand, nid)
    assert (result.status, result.reason) == ("rejected", "national_id_duplicate_hcm")
    assert handoff_rows(admin_conn, result.hire_id) == []


def test_one_open_unknown_or_invisible_candidate_is_not_found(unlocked, admin_conn):
    from app.core.hires import HireNotFound

    with pytest.raises(HireNotFound):
        record_offer(str(uuid.uuid4()), new_cccd())
    l9 = str(admin_conn.execute(
        "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'exec_band_L9'").fetchone()[0])
    with pytest.raises(HireNotFound):
        record_offer(l9, new_cccd())
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (l9,)).fetchone()[0] == 0
