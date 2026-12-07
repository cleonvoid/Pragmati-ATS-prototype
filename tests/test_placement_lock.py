"""C-03-006: the placement lock and what pods see (SPEC-03 FR-03-06 to 09, 14; decided Dec 4: the lock follows
`candidates.availability`, hires are pod-private).

AC-03-03 (the same-transaction side of a placement), AC-03-08 (blocked, labels, no buttons, no pod names), AC-03-09 (full
cycle), AC-03-10 (in progress in another pod), AC-03-11 (races), AC-03-12 (Cancel lifts the lock).

The seeded collision engineer ERP-ENG-136 is `assigned`, active in Pod A and Pod B, not in Pod C.

Name keywords for `pytest -k`: lock, race, cycle, elsewhere, cancel.
"""

import html
import re
import threading
import time
from datetime import date

import pytest

from conftest import (app_dsn, candidate_row, engineer_id, events_named, hire, log_contact, login, place, roll_off,
                      run_worker, set_fail_next, set_persona, submittals_of)

OTHER_PODS_FROM = {  # what each pod must never see: another pod by name or id, as a whole word, any case
    "silico_pod_b": re.compile(r"\bpod[ -]?[ac]\b", re.IGNORECASE),
    "silico_pod_c": re.compile(r"\bpod[ -]?[ab]\b", re.IGNORECASE),
}
PLACED_ELSEWHERE = "Placed by another pod"
PLACED_HERE = "Placed by your pod"
WITHDRAWN = "Your pod's submittal was withdrawn"
CANT_SUBMIT = "Placed by another pod: can't be submitted"
IN_PROGRESS_ELSEWHERE = "In progress in another pod"


def main_of(page: str) -> str:
    """The page inside <main>: no header (its persona picker lists every pod) and no event console."""
    match = re.search(r"<main>(.*?)</main>", page, re.DOTALL)
    assert match, "page has no <main>"
    return html.unescape(match.group(1))


def profile(client, persona, cid) -> str:
    login(client, persona)
    r = client.get(f"/candidates/{cid}")
    assert r.status_code == 200
    return main_of(r.text)


def has_contact_button(page: str, cid: str) -> bool:
    return f"/candidates/{cid}/contact" in page


def has_placement_form(page: str, cid: str) -> bool:
    return f"/candidates/{cid}/hires" in page


def place_136(client, admin_conn, persona="silico_pod_a") -> tuple[str, str]:
    """Pod A records a placement of ERP-ENG-136. Returns (candidate id, hire id)."""
    cid = engineer_id(admin_conn, "ERP-ENG-136")
    login(client, persona)
    r = place(client, cid)
    assert r.status_code == 303, r.text
    hid = str(admin_conn.execute("select id from hires where candidate_id = %s", (cid,)).fetchone()[0])
    return cid, hid


def free_engineer(admin_conn) -> str:
    """An `available` Silico engineer with no submittal and no hire."""
    row = admin_conn.execute(
        "select c.id from candidates c where c.tenant_id = 'silico' and c.availability = 'available' "
        "and not exists (select 1 from submittals s where s.candidate_id = c.id) "
        "and not exists (select 1 from hires h where h.candidate_id = c.id) order by c.full_name limit 1").fetchone()
    return str(row[0])


# AC-03-03: one transaction ---------------------------------------------------------------------------------


def test_lock_placement_withdraws_places_and_marks_placed_in_one_go(bench, client, admin_conn):
    cid, hid = place_136(client, admin_conn)
    h = hire(admin_conn, hid)
    assert (h["status"], h["pod_id"]) == ("queued", "pod-a")
    assert submittals_of(admin_conn, cid) == {"pod-a": "placed", "pod-b": "withdrawn"}
    placed = admin_conn.execute(
        "select hire_id::text, availability_before from submittals where candidate_id = %s and status = 'placed'", (cid,)).fetchone()
    assert placed == (hid, "assigned")
    assert candidate_row(admin_conn, cid)["availability"] == "placed"
    assert candidate_row(admin_conn, cid)["available_from"] is None
    (withdrawn,) = events_named(admin_conn, "submittal_withdrawn", candidate_id=cid)
    assert withdrawn["pod_id"] == "pod-b"


def silico_approval():
    """Silico's configured ApprovalPort (ClientErpApproval from row 10; it says yes to every placement until row 12, as
    AutoApprove did). These tests are about the placement lock, not approval."""
    from app.config import tenants

    return tenants.adapter("silico", "approval")


def test_lock_nothing_is_kept_when_the_placement_is_rolled_back(bench, admin_conn):
    """The same transaction: if the confirm rolls back, no submittal or availability change survives."""
    from app.adapters.silico import NoHcmDirectory
    from app.core import hires

    cid = engineer_id(admin_conn, "ERP-ENG-136")
    import psycopg

    with psycopg.connect(app_dsn()) as conn:
        with pytest.raises(RuntimeError):
            with conn.transaction():
                set_persona(conn, "silico", "pod-a", "recruiter")
                hires.record_offer(conn, cid, hires.HireFields(None, None, date(2027, 1, 4)), NoHcmDirectory(), silico_approval(),
                                   locks_candidate=True)
                raise RuntimeError("roll back")
    assert submittals_of(admin_conn, cid) == {"pod-a": "active", "pod-b": "active"}
    assert candidate_row(admin_conn, cid)["availability"] == "assigned"


# AC-03-08: blocked, labels, no buttons ------------------------------------------------------------------------


def test_lock_other_pods_see_placed_by_another_pod_and_no_buttons(bench, client, admin_conn):
    cid, _ = place_136(client, admin_conn)
    run_worker()
    b = profile(client, "silico_pod_b", cid)
    assert PLACED_ELSEWHERE in b and WITHDRAWN in b
    c = profile(client, "silico_pod_c", cid)
    assert PLACED_ELSEWHERE in c and WITHDRAWN not in c
    for page in (b, c):
        assert not has_contact_button(page, cid) and not has_placement_form(page, cid)
    a = profile(client, "silico_pod_a", cid)
    assert PLACED_HERE in a and PLACED_ELSEWHERE not in a
    assert not has_contact_button(a, cid) and not has_placement_form(a, cid)
    for persona, page in (("silico_pod_b", b), ("silico_pod_c", c)):
        assert not OTHER_PODS_FROM[persona].search(page), persona


def test_lock_pool_row_shows_placed(bench, client, admin_conn):
    cid, _ = place_136(client, admin_conn)
    login(client, "silico_pod_b")
    page = client.get("/pool/results", params={"q": candidate_row(admin_conn, cid)["full_name"]}).text
    assert "placed" in page


def test_lock_direct_log_contact_by_another_pod_is_409_and_logged(bench, client, admin_conn):
    cid, _ = place_136(client, admin_conn)
    run_worker()
    login(client, "silico_pod_b")
    r = log_contact(client, cid)
    assert r.status_code == 409
    assert CANT_SUBMIT in html.unescape(r.text)
    assert submittals_of(admin_conn, cid)["pod-b"] == "withdrawn"
    assert admin_conn.execute(
        "select count(*) from submittals where candidate_id = %s and status = 'active'", (cid,)).fetchone()[0] == 0
    (blocked,) = events_named(admin_conn, "submittal_collision_blocked", candidate_id=cid)
    assert blocked["pod_id"] == "pod-b"


def test_lock_direct_placement_by_another_pod_after_sent_is_409(bench, client, admin_conn):
    cid, hid = place_136(client, admin_conn)
    run_worker()
    assert hire(admin_conn, hid)["status"] == "sent"
    outbox_before = admin_conn.execute("select count(*) from outbox where kind = 'hire.handoff'").fetchone()[0]
    login(client, "silico_pod_c")
    r = place(client, cid)
    assert r.status_code == 409
    assert PLACED_ELSEWHERE in html.unescape(r.text)
    assert admin_conn.execute("select count(*) from hires where candidate_id = %s", (cid,)).fetchone()[0] == 1
    assert admin_conn.execute("select count(*) from outbox where kind = 'hire.handoff'").fetchone()[0] == outbox_before
    assert [e["pod_id"] for e in events_named(admin_conn, "submittal_collision_blocked", candidate_id=cid)] == ["pod-c"]


# AC-03-09: the full cycle -------------------------------------------------------------------------------------


def test_cycle_place_blocked_roll_off_contact_allowed_again(bench, client, admin_conn):
    cid, _ = place_136(client, admin_conn)
    run_worker()
    login(client, "silico_pod_b")
    assert log_contact(client, cid).status_code == 409
    assert roll_off("ERP-ENG-136").status_code in (200, 303)
    run_worker()
    row = candidate_row(admin_conn, cid)
    assert row["availability"] == "available" and row["available_from"] is not None
    assert submittals_of(admin_conn, cid)["pod-a"] == "ended"
    b = profile(client, "silico_pod_b", cid)
    assert PLACED_ELSEWHERE not in b
    assert has_contact_button(b, cid) and has_placement_form(b, cid)
    assert log_contact(client, cid).status_code == 303
    assert submittals_of(admin_conn, cid)["pod-b"] == "active"


# AC-03-10: in progress in another pod; pod-private hires --------------------------------------------------------


def test_elsewhere_pod_b_sees_the_label_not_the_hire_and_gets_in_progress(bench, client, admin_conn, app_conn):
    cid, hid = place_136(client, admin_conn)  # queued: the worker hasn't run
    b = profile(client, "silico_pod_b", cid)
    assert PLACED_ELSEWHERE in b
    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-b", "recruiter")
        assert app_conn.execute("select count(*) from hires where id = %s", (hid,)).fetchone()[0] == 0
    login(client, "silico_pod_b")
    assert hid not in client.get("/hires").text
    for method, path in (("get", f"/v1/hires/{hid}"), ("get", f"/hires/{hid}/status"),
                         ("post", f"/hires/{hid}/retry"), ("post", f"/hires/{hid}/cancel")):
        assert getattr(client, method)(path).status_code == 404, path
    console = html.unescape(client.get("/events/recent").text)
    assert hid not in console and '"hire_id": "hidden"' in console
    r = place(client, cid)
    assert r.status_code == 409
    text = html.unescape(r.text)
    assert IN_PROGRESS_ELSEWHERE in text
    assert hid not in text and not OTHER_PODS_FROM["silico_pod_b"].search(main_of(f"<main>{text}</main>"))
    assert [e["pod_id"] for e in events_named(admin_conn, "submittal_collision_blocked", candidate_id=cid)] == ["pod-b"]


def test_elsewhere_failed_placement_also_says_in_progress(bench, client, admin_conn):
    set_fail_next("on")
    cid, hid = place_136(client, admin_conn)
    run_worker(skip_backoff=True)
    assert hire(admin_conn, hid)["status"] == "failed"
    login(client, "silico_pod_b")
    r = place(client, cid)
    assert r.status_code == 409 and IN_PROGRESS_ELSEWHERE in html.unescape(r.text)


def test_elsewhere_pod_a_sees_its_own_placement(bench, client, admin_conn):
    _, hid = place_136(client, admin_conn)
    assert hid in client.get("/hires").text
    assert client.get(f"/v1/hires/{hid}").status_code == 200


def test_elsewhere_placements_nav_and_form_for_silico(bench, client, admin_conn):
    login(client, "silico_pod_a")
    cid = engineer_id(admin_conn, "ERP-ENG-136")
    page = client.get(f"/candidates/{cid}").text
    assert ">Placements<" in page
    main = main_of(page)
    assert "Record placement (client confirmed)" in main and "Record accepted offer" not in main
    assert 'name="start_date"' in main and 'name="national_id"' not in main and 'name="branch_code"' not in main


# AC-03-11: races ------------------------------------------------------------------------------------------------
#
# Each race below is a pair that REALLY collides: the second transaction needs a row the first one holds. The test
# proves it waited (Postgres reports it blocked by the first, on a lock, while the first is still open), then lets the
# first commit and checks both finished: one end state, one 409, no error. Both sides run with a short lock_timeout,
# so a lock cycle would come back as an error (DeadlockDetected after 1 s, or LockNotAvailable) and fail the test,
# never hang it. The lock order they all follow is in CLAUDE.md: outbox row → candidate row → hire row → submittals.

LOCK_TIMEOUT = "3s"


class Holding:
    """`action(conn)` run as `persona` in a transaction that stays open (its locks held) until `commit()`."""

    def __init__(self, persona: tuple[str, str], action):
        import psycopg

        self.conn = psycopg.connect(app_dsn())
        self.tx = self.conn.transaction()
        self.tx.__enter__()
        self.conn.execute("select set_config('lock_timeout', %s, true)", (LOCK_TIMEOUT,))
        set_persona(self.conn, "silico", persona[1], "recruiter")
        self.pid = self.conn.info.backend_pid
        self.result = action(self.conn)

    def commit(self):
        self.tx.__exit__(None, None, None)
        self.conn.close()


def web_in_thread(monkeypatch, persona: str, request):
    """`request(client)` as `persona`, in a thread with its own client, so it can wait on a lock. Its DB connection gets
    the short lock_timeout too (PGOPTIONS: one connection per request). Returns (thread, out): out["response"] or
    out["error"] (the exception's class name, e.g. a deadlock or a lock timeout)."""
    monkeypatch.setenv("PGOPTIONS", f"-c lock_timeout={LOCK_TIMEOUT}")
    out = {}

    def run():
        from fastapi.testclient import TestClient

        from app.main import app

        try:
            with TestClient(app) as c:
                login(c, persona)
                out["response"] = request(c)
        except Exception as exc:
            out["error"] = type(exc).__name__

    t = threading.Thread(target=run)
    t.start()
    return t, out


def assert_waits_on(admin_conn, holder: Holding, within: float = 2.0) -> None:
    """Some backend is blocked by the holder, waiting on a lock, while the holder is still open."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        waiting = admin_conn.execute(
            """
            select a.pid from pg_stat_activity a
             where a.wait_event_type = 'Lock' and %s = any(pg_blocking_pids(a.pid))
               and exists (select 1 from pg_locks l where l.pid = a.pid and not l.granted)
            """,
            (holder.pid,),
        ).fetchall()
        if waiting:
            assert len(waiting) == 1, waiting
            return
        time.sleep(0.02)
    raise AssertionError("the second transaction never waited on the first: this pair doesn't collide")


def finish(holder: Holding, thread: threading.Thread, out: dict) -> None:
    holder.commit()
    thread.join(timeout=10)
    assert not thread.is_alive(), "the second transaction is still waiting after the first committed"
    assert "error" not in out, out.get("error")


def failed_placement(client, admin_conn) -> tuple[str, str]:
    """Pod A's placement of ERP-ENG-136 that failed to send (the ERP's Fail toggle): hire `failed`, outbox row `dead`."""
    set_fail_next("on")
    cid, hid = place_136(client, admin_conn)
    run_worker(skip_backoff=True)
    assert hire(admin_conn, hid)["status"] == "failed"
    return cid, hid


def accepted_placement(admin_conn) -> tuple[str, str]:
    """An `accepted` Pod A placement of ERP-ENG-136, not confirmed yet (as the DB admin: the page confirms at once)."""
    cid = engineer_id(admin_conn, "ERP-ENG-136")
    hid = admin_conn.execute(
        "insert into hires (tenant_id, pod_id, candidate_id, start_date, status) "
        "values ('silico', 'pod-a', %s, '2027-01-04', 'accepted') returning id::text", (cid,)).fetchone()[0]
    return cid, hid


def handoff_row(admin_conn, hid: str):
    return admin_conn.execute(
        "select status, attempts from outbox where kind = 'hire.handoff' and payload->>'hire_id' = %s", (hid,)).fetchone()


POD_A, POD_B = ("silico", "pod-a"), ("silico", "pod-b")


def test_race_retry_first_then_cancel_waits_and_gets_409(bench, client, admin_conn, monkeypatch):
    """Retry and Cancel on the same failed placement; Retry holds the hire. Cancel waits for it, then finds the hire
    handed off again: 409, and the placement stays."""
    from app.core import hires

    cid, hid = failed_placement(client, admin_conn)
    holder = Holding(POD_A, lambda conn: hires.retry(conn, hid))
    t, out = web_in_thread(monkeypatch, "silico_pod_a", lambda c: c.post(f"/hires/{hid}/cancel"))
    assert_waits_on(admin_conn, holder)
    finish(holder, t, out)
    assert out["response"].status_code == 409
    assert "Sent to Bench ERP, contact HR to reverse" in html.unescape(out["response"].text)
    assert hire(admin_conn, hid)["status"] == "queued" and handoff_row(admin_conn, hid) == ("pending", 0)
    assert candidate_row(admin_conn, cid)["availability"] == "placed"
    assert len(events_named(admin_conn, "hire_retried", hire_id=hid)) == 1
    assert events_named(admin_conn, "hire_cancelled", hire_id=hid) == []


def test_race_cancel_first_then_retry_waits_and_gets_409(bench, client, admin_conn, monkeypatch):
    """The other way round: Cancel holds the hire (and the candidate). Retry has locked the dead outbox row, waits for
    the hire, then finds it cancelled: 409, and the placement is given back."""
    from app.core import hires

    cid, hid = failed_placement(client, admin_conn)
    holder = Holding(POD_A, lambda conn: hires.cancel(conn, hid))
    t, out = web_in_thread(monkeypatch, "silico_pod_a", lambda c: c.post(f"/hires/{hid}/retry"))
    assert_waits_on(admin_conn, holder)
    finish(holder, t, out)
    assert out["response"].status_code == 409
    assert "Only a failed hire can be retried" in html.unescape(out["response"].text)
    assert hire(admin_conn, hid)["status"] == "cancelled" and handoff_row(admin_conn, hid)[0] == "dead"
    assert candidate_row(admin_conn, cid)["availability"] == "assigned"  # what it was before the placement
    assert submittals_of(admin_conn, cid)["pod-a"] == "withdrawn"
    assert events_named(admin_conn, "hire_retried", hire_id=hid) == []


def test_race_confirm_first_then_cancel_waits_and_gets_409(bench, admin_conn, monkeypatch):
    """Confirm and Cancel on the same accepted placement; Confirm holds the candidate row. Cancel waits for it, then
    finds the hire handed off: 409, and the placement stands."""
    from app.adapters.silico import NoHcmDirectory
    from app.core import hires

    cid, hid = accepted_placement(admin_conn)
    holder = Holding(POD_A, lambda conn: hires.confirm(conn, hid, hires.HireFields(None, None, date(2027, 1, 4)),
                                                       NoHcmDirectory(), silico_approval(), locks_candidate=True))
    assert holder.result.status == "queued"
    t, out = web_in_thread(monkeypatch, "silico_pod_a", lambda c: c.post(f"/hires/{hid}/cancel"))
    assert_waits_on(admin_conn, holder)
    finish(holder, t, out)
    assert out["response"].status_code == 409
    assert "Sent to Bench ERP, contact HR to reverse" in html.unescape(out["response"].text)
    assert hire(admin_conn, hid)["status"] == "queued" and handoff_row(admin_conn, hid) == ("pending", 0)
    assert candidate_row(admin_conn, cid)["availability"] == "placed"
    assert submittals_of(admin_conn, cid) == {"pod-a": "placed", "pod-b": "withdrawn"}


def test_race_cancel_first_then_confirm_waits_and_gets_409(bench, admin_conn, monkeypatch):
    """The other way round: Cancel holds the candidate and the hire. Confirm waits for the candidate row, then finds
    the hire cancelled: 409, no hand-off, nothing placed."""
    from app.core import hires

    cid, hid = accepted_placement(admin_conn)
    holder = Holding(POD_A, lambda conn: hires.cancel(conn, hid))
    t, out = web_in_thread(monkeypatch, "silico_pod_a",
                           lambda c: c.post(f"/hires/{hid}/confirm", data={"start_date": "2027-01-04"}))
    assert_waits_on(admin_conn, holder)
    finish(holder, t, out)
    assert out["response"].status_code == 409
    assert "This hire has already been confirmed or closed" in html.unescape(out["response"].text)
    assert hire(admin_conn, hid)["status"] == "cancelled" and handoff_row(admin_conn, hid) is None
    assert candidate_row(admin_conn, cid)["availability"] == "assigned"
    assert submittals_of(admin_conn, cid) == {"pod-a": "active", "pod-b": "active"}


def test_race_placement_first_then_contact_waits_and_is_placed_by_another_pod(bench, admin_conn, monkeypatch):
    """The real collision (FR-03-07): Pod A's placement holds the engineer's candidate row while Pod B logs a contact.
    Pod B waits for it, then is told "Placed by another pod": no active submittal beside the placed one."""
    from app.adapters.silico import NoHcmDirectory
    from app.core import hires

    cid = engineer_id(admin_conn, "ERP-ENG-136")
    holder = Holding(POD_A, lambda conn: hires.record_offer(conn, cid, hires.HireFields(None, None, date(2027, 1, 4)),
                                                            NoHcmDirectory(), silico_approval(), locks_candidate=True))
    assert holder.result.status == "queued"
    t, out = web_in_thread(monkeypatch, "silico_pod_b", lambda c: log_contact(c, cid))
    assert_waits_on(admin_conn, holder)
    finish(holder, t, out)
    assert out["response"].status_code == 409
    assert CANT_SUBMIT in html.unescape(out["response"].text)
    assert submittals_of(admin_conn, cid) == {"pod-a": "placed", "pod-b": "withdrawn"}
    assert admin_conn.execute(
        "select count(*) from submittals where candidate_id = %s and status = 'active'", (cid,)).fetchone()[0] == 0
    assert [e["pod_id"] for e in events_named(admin_conn, "submittal_collision_blocked", candidate_id=cid)] == ["pod-b"]


def test_race_contact_first_then_placement_waits_and_withdraws_it(bench, admin_conn, monkeypatch):
    """The other way round: Pod B's Log contact holds the candidate row; Pod A's placement waits for it, then withdraws
    the contact Pod B just logged."""
    from app.core import pool

    cid = engineer_id(admin_conn, "ERP-ENG-136")
    holder = Holding(POD_B, lambda conn: pool.log_contact(conn, cid))
    assert holder.result == pool.CONTACT_LOGGED
    t, out = web_in_thread(monkeypatch, "silico_pod_a", lambda c: place(c, cid))
    assert_waits_on(admin_conn, holder)
    finish(holder, t, out)
    assert out["response"].status_code == 303
    assert submittals_of(admin_conn, cid) == {"pod-a": "placed", "pod-b": "withdrawn"}


def test_race_contact_committed_first_is_withdrawn_by_the_placement(bench, client, admin_conn):
    cid = engineer_id(admin_conn, "ERP-ENG-136")
    login(client, "silico_pod_c")
    assert log_contact(client, cid).status_code == 303
    place_136(client, admin_conn)
    assert submittals_of(admin_conn, cid) == {"pod-a": "placed", "pod-b": "withdrawn", "pod-c": "withdrawn"}


def test_race_two_pods_place_at_once_one_wins(bench, admin_conn, monkeypatch):
    """Pod A's placement holds the candidate row; Pod B's waits for it, then is refused: one queued, one 409."""
    from app.adapters.silico import NoHcmDirectory
    from app.core import hires

    cid = engineer_id(admin_conn, "ERP-ENG-136")
    holder = Holding(POD_A, lambda conn: hires.record_offer(conn, cid, hires.HireFields(None, None, date(2027, 1, 4)),
                                                            NoHcmDirectory(), silico_approval(), locks_candidate=True))
    t, out = web_in_thread(monkeypatch, "silico_pod_b", lambda c: place(c, cid))
    assert_waits_on(admin_conn, holder)
    finish(holder, t, out)
    assert out["response"].status_code == 409
    assert admin_conn.execute("select status from hires where candidate_id = %s", (cid,)).fetchall() == [("queued",)]
    assert admin_conn.execute(
        "select count(*) from submittals where candidate_id = %s and status = 'placed'", (cid,)).fetchone()[0] == 1


def test_race_never_two_placed_submittals(bench, admin_conn):
    import psycopg

    cid = engineer_id(admin_conn, "ERP-ENG-136")
    admin_conn.execute("insert into submittals (tenant_id, candidate_id, pod_id, status) values ('silico', %s, 'pod-a', 'placed')", (cid,))
    with pytest.raises(psycopg.errors.UniqueViolation) as exc:
        admin_conn.execute("insert into submittals (tenant_id, candidate_id, pod_id, status) values ('silico', %s, 'pod-c', 'placed')", (cid,))
    assert exc.value.diag.constraint_name == "submittals_one_placed_per_candidate"


# AC-03-12: Cancel lifts the lock ------------------------------------------------------------------------------------


def test_cancel_of_a_failed_placement_restores_availability_and_lifts_the_lock(bench, client, admin_conn):
    cid = free_engineer(admin_conn)
    before = candidate_row(admin_conn, cid)
    assert before["availability"] == "available"
    set_fail_next("on")
    login(client, "silico_pod_a")
    assert place(client, cid).status_code == 303
    hid = str(admin_conn.execute("select id from hires where candidate_id = %s", (cid,)).fetchone()[0])
    run_worker(skip_backoff=True)
    assert hire(admin_conn, hid)["status"] == "failed"
    assert candidate_row(admin_conn, cid)["availability"] == "placed"
    assert client.post(f"/hires/{hid}/cancel", follow_redirects=False).status_code == 200
    assert hire(admin_conn, hid)["status"] == "cancelled"
    assert submittals_of(admin_conn, cid) == {"pod-a": "withdrawn"}
    after = candidate_row(admin_conn, cid)
    assert (after["availability"], after["available_from"]) == (before["availability"], before["available_from"])
    login(client, "silico_pod_b")
    assert log_contact(client, cid).status_code == 303
