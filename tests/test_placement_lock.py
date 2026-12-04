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


def test_lock_nothing_is_kept_when_the_placement_is_rolled_back(bench, admin_conn):
    """The same transaction: if the confirm rolls back, no submittal or availability change survives."""
    from app.adapters.auto_approve import AutoApprove
    from app.adapters.silico import NoHcmDirectory
    from app.core import hires

    cid = engineer_id(admin_conn, "ERP-ENG-136")
    import psycopg

    with psycopg.connect(app_dsn()) as conn:
        with pytest.raises(RuntimeError):
            with conn.transaction():
                set_persona(conn, "silico", "pod-a", "recruiter")
                hires.record_offer(conn, cid, hires.HireFields(None, None, date(2027, 1, 4)), NoHcmDirectory(), AutoApprove(),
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


class Open:
    """Pod A's placement of a candidate, in a transaction held open until `commit()`."""

    def __init__(self, cid):
        import psycopg

        from app.adapters.auto_approve import AutoApprove
        from app.adapters.silico import NoHcmDirectory
        from app.core import hires

        self.conn = psycopg.connect(app_dsn())
        self.tx = self.conn.transaction()
        self.tx.__enter__()
        set_persona(self.conn, "silico", "pod-a", "recruiter")
        self.result = hires.record_offer(self.conn, cid, hires.HireFields(None, None, date(2027, 1, 4)), NoHcmDirectory(),
                                         AutoApprove(), locks_candidate=True)

    def commit(self):
        self.tx.__exit__(None, None, None)
        self.conn.close()


def in_thread(persona, action, cid):
    """Run a web request as `persona` in a thread with its own client. Returns (thread, result dict)."""
    out = {}

    def run():
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as c:
            login(c, persona)
            out["response"] = action(c, cid)

    t = threading.Thread(target=run)
    t.start()
    return t, out


def test_race_contact_waits_for_an_open_placement_then_is_blocked(bench, admin_conn):
    cid = engineer_id(admin_conn, "ERP-ENG-136")
    a = Open(cid)
    assert a.result.status == "queued"
    t, out = in_thread("silico_pod_b", log_contact, cid)
    time.sleep(0.5)
    assert t.is_alive(), "Pod B's Log contact must wait for the candidate row lock"
    a.commit()
    t.join(timeout=10)
    assert out["response"].status_code == 409
    statuses = submittals_of(admin_conn, cid)
    assert statuses == {"pod-a": "placed", "pod-b": "withdrawn"}


def test_race_contact_committed_first_is_withdrawn_by_the_placement(bench, client, admin_conn):
    cid = engineer_id(admin_conn, "ERP-ENG-136")
    login(client, "silico_pod_c")
    assert log_contact(client, cid).status_code == 303
    place_136(client, admin_conn)
    assert submittals_of(admin_conn, cid) == {"pod-a": "placed", "pod-b": "withdrawn", "pod-c": "withdrawn"}


def test_race_two_pods_place_at_once_one_wins(bench, admin_conn):
    cid = engineer_id(admin_conn, "ERP-ENG-136")
    a = Open(cid)
    t, out = in_thread("silico_pod_b", place, cid)
    time.sleep(0.5)
    a.commit()
    t.join(timeout=10)
    assert out["response"].status_code == 409
    assert admin_conn.execute("select status from hires where candidate_id = %s", (cid,)).fetchall() == [("queued",)]
    assert admin_conn.execute(
        "select count(*) from submittals where candidate_id = %s and status = 'placed'", (cid,)).fetchone()[0] == 1


def test_race_cancel_while_the_worker_sends_the_same_placement(bench, client, admin_conn, monkeypatch):
    """Lock order (CLAUDE.md: outbox row → candidate row → hire row → submittals). Pod A's Cancel of a placement arrives
    while the worker is in the middle of sending that same placement (holding its outbox row and the hire). Both finish,
    with no deadlock and no error, and the end state is one consistent story: the placement was handed off, so it is
    `sent` and still placed, and the Cancel is refused ("Sent to Bench ERP, contact HR to reverse")."""
    from app.adapters.silico import bench_erp

    cid, hid = place_136(client, admin_conn)
    sending, go_on = threading.Event(), threading.Event()
    real_send = bench_erp.BenchErpEvents.send

    def paused_send(self, *args):
        sending.set()  # the worker's transaction now holds the outbox row and the hire
        go_on.wait(10)
        return real_send(self, *args)

    monkeypatch.setattr(bench_erp.BenchErpEvents, "send", paused_send)
    worker_errors = []

    def work():
        try:
            run_worker()
        except Exception as exc:  # a deadlock would surface here or as a failed try below
            worker_errors.append(type(exc).__name__)

    worker = threading.Thread(target=work)
    worker.start()
    assert sending.wait(10), "the worker never reached the send"
    canceller, out = in_thread("silico_pod_a", lambda c, _: c.post(f"/hires/{hid}/cancel"), cid)
    time.sleep(0.5)  # Cancel runs while the send is still paused
    go_on.set()
    worker.join(timeout=15)
    canceller.join(timeout=15)
    assert not worker.is_alive() and not canceller.is_alive(), "something is still waiting: a lock cycle"
    assert worker_errors == []

    assert out["response"].status_code == 409
    assert "Sent to Bench ERP, contact HR to reverse" in html.unescape(out["response"].text)
    assert hire(admin_conn, hid)["status"] == "sent"
    row = admin_conn.execute(
        "select status, attempts, last_error from outbox where kind = 'hire.handoff' and payload->>'hire_id' = %s",
        (hid,)).fetchone()
    assert row == ("done", 1, None), row  # one try, no DeadlockDetected recorded as a failure
    assert candidate_row(admin_conn, cid)["availability"] == "placed"
    assert submittals_of(admin_conn, cid) == {"pod-a": "placed", "pod-b": "withdrawn"}
    assert admin_conn.execute(
        "select count(*) from sim_webhook_log where hire_ref::text = %s and status_code = 201", (hid,)).fetchone()[0] == 1
    assert len(events_named(admin_conn, "webhook_delivered", hire_id=hid)) == 1
    assert events_named(admin_conn, "hire_cancelled", hire_id=hid) == []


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
