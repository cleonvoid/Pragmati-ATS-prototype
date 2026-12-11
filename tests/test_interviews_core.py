"""Row 11 (SPEC-11 AC-11-01..04, AC-11-06, AC-11-09): core interview scheduling, double-booking race,
reschedule/no-show history, UTC/zoneinfo conversion, scorecards, and candidate erasure.

Name keywords for `pytest -k`: interviews_core.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import psycopg
import pytest
from psycopg import errors

from conftest import PERSONAS, app_dsn, events_named, panelist_dsn, set_persona, standard_candidates


def _app_conn(persona_key: str):
    conn = psycopg.connect(app_dsn())
    set_persona(conn, *PERSONAS[persona_key])
    return conn


def _panelist_conn(persona_key: str, role: str):
    conn = psycopg.connect(panelist_dsn(persona_key))
    set_persona(conn, "carbon_bank", "cb-ta", role)
    return conn


# AC-11-01 & AC-11-02: offer-and-pick + double-booking guard (sequential & concurrent) ---------------------------------


def test_offer_and_pick_and_double_booking_prevented(fresh_db, admin_conn):
    from app.core import interviews

    c1, c2 = standard_candidates(admin_conn, "carbon_bank", 2)
    with _app_conn("cb_recruiter") as conn:
        i1 = interviews.create_interview(conn, tenant_id="carbon_bank", pod_id="cb-ta", candidate_id=c1,
                                         title="Round 1 Core", panelist_keys=["panelist_1", "panelist_2"])
        i2 = interviews.create_interview(conn, tenant_id="carbon_bank", pod_id="cb-ta", candidate_id=c2,
                                         title="Round 1 Overlap", panelist_keys=["panelist_1"])
        s1a = interviews.offer_slot(conn, tenant_id="carbon_bank", interview_id=i1["id"],
                                    starts_at="2026-12-20T09:00", ends_at="2026-12-20T10:00",
                                    tz_name="Asia/Ho_Chi_Minh", offered_by_role="recruiter")
        s1b = interviews.offer_slot(conn, tenant_id="carbon_bank", interview_id=i1["id"],
                                    starts_at="2026-12-20T11:00", ends_at="2026-12-20T12:00",
                                    tz_name="Asia/Ho_Chi_Minh", offered_by_role="recruiter")
        s2a = interviews.offer_slot(conn, tenant_id="carbon_bank", interview_id=i2["id"],
                                    starts_at="2026-12-20T09:30", ends_at="2026-12-20T10:30",
                                    tz_name="Asia/Ho_Chi_Minh", offered_by_role="recruiter")
        conn.commit()

    # Before pick: 0 bookings (CL-1: offer-and-pick never auto-books)
    assert admin_conn.execute("select count(*) from panelist_bookings where active").fetchone()[0] == 0

    # Pick s1a -> schedules i1, supersedes s1b, books panelist_1 & panelist_2
    with _app_conn("cb_recruiter") as conn:
        interviews.pick_slot(conn, tenant_id="carbon_bank", interview_id=i1["id"], slot_id=s1a["id"], actor="recruiter")
        conn.commit()

    assert admin_conn.execute("select status from interview_slots where id = %s", (s1b["id"],)).fetchone()[0] == "superseded"
    assert admin_conn.execute("select count(*) from panelist_bookings where active").fetchone()[0] == 2

    # Overlapping pick on i2 for panelist_1 -> SlotConflict + interview_slot_conflict event
    with _app_conn("cb_recruiter") as conn:
        with pytest.raises(interviews.SlotConflict):
            interviews.pick_slot(conn, tenant_id="carbon_bank", interview_id=i2["id"], slot_id=s2a["id"], actor="recruiter")
        conn.commit()

    assert admin_conn.execute("select status from interviews where id = %s", (i2["id"],)).fetchone()[0] == "offered"
    conflicts = events_named(admin_conn, "interview_slot_conflict")
    assert len(conflicts) >= 1 and conflicts[-1]["properties"]["reason_code"] == "panelist_double_booked"


def test_concurrent_double_booking_race_allows_exactly_one(fresh_db, admin_conn):
    from app.core import interviews

    c1, c2 = standard_candidates(admin_conn, "carbon_bank", 2)
    with _app_conn("cb_recruiter") as conn:
        i1 = interviews.create_interview(conn, tenant_id="carbon_bank", pod_id="cb-ta", candidate_id=c1,
                                         title="Race A", panelist_keys=["panelist_1"])
        i2 = interviews.create_interview(conn, tenant_id="carbon_bank", pod_id="cb-ta", candidate_id=c2,
                                         title="Race B", panelist_keys=["panelist_1"])
        s1 = interviews.offer_slot(conn, tenant_id="carbon_bank", interview_id=i1["id"],
                                   starts_at="2026-12-21T14:00", ends_at="2026-12-21T15:00",
                                   tz_name="Asia/Ho_Chi_Minh", offered_by_role="recruiter")
        s2 = interviews.offer_slot(conn, tenant_id="carbon_bank", interview_id=i2["id"],
                                   starts_at="2026-12-21T14:30", ends_at="2026-12-21T15:30",
                                   tz_name="Asia/Ho_Chi_Minh", offered_by_role="recruiter")
        conn.commit()

    def attempt(iid, sid):
        with _app_conn("cb_recruiter") as conn:
            try:
                interviews.pick_slot(conn, tenant_id="carbon_bank", interview_id=iid, slot_id=sid, actor="recruiter")
                conn.commit()
                return "ok"
            except interviews.SlotConflict:
                conn.commit()
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(attempt, i1["id"], s1["id"])
        f2 = pool.submit(attempt, i2["id"], s2["id"])
        results = sorted([f1.result(), f2.result()])

    assert results == ["conflict", "ok"], results
    assert admin_conn.execute("select count(*) from panelist_bookings where active and panelist_key = 'panelist_1'").fetchone()[0] == 1


# AC-11-03: reschedule & no-show keep full history and release bookings ------------------------------------------------


def test_reschedule_and_no_show_history_immutable_and_frees_window(fresh_db, admin_conn):
    from app.core import interviews

    c1, c2 = standard_candidates(admin_conn, "carbon_bank", 2)
    with _app_conn("cb_recruiter") as conn:
        i1 = interviews.create_interview(conn, tenant_id="carbon_bank", pod_id="cb-ta", candidate_id=c1,
                                         title="History Loop", panelist_keys=["panelist_1"])
        i2 = interviews.create_interview(conn, tenant_id="carbon_bank", pod_id="cb-ta", candidate_id=c2,
                                         title="Rebook Loop", panelist_keys=["panelist_1"])
        s1 = interviews.offer_slot(conn, tenant_id="carbon_bank", interview_id=i1["id"],
                                   starts_at="2026-12-22T09:00", ends_at="2026-12-22T10:00",
                                   tz_name="Asia/Ho_Chi_Minh", offered_by_role="recruiter")
        interviews.pick_slot(conn, tenant_id="carbon_bank", interview_id=i1["id"], slot_id=s1["id"], actor="recruiter")
        interviews.reschedule(conn, tenant_id="carbon_bank", interview_id=i1["id"],
                              reason_code="panelist_cancelled", actor="recruiter")
        # Freed window is now bookable by i2!
        s2_same = interviews.offer_slot(conn, tenant_id="carbon_bank", interview_id=i2["id"],
                                        starts_at="2026-12-22T09:00", ends_at="2026-12-22T10:00",
                                        tz_name="Asia/Ho_Chi_Minh", offered_by_role="recruiter")
        interviews.pick_slot(conn, tenant_id="carbon_bank", interview_id=i2["id"], slot_id=s2_same["id"], actor="recruiter")

        # Offer a second slot on i1, pick it, then mark no_show
        s1_next = interviews.offer_slot(conn, tenant_id="carbon_bank", interview_id=i1["id"],
                                        starts_at="2026-12-22T14:00", ends_at="2026-12-22T15:00",
                                        tz_name="Asia/Ho_Chi_Minh", offered_by_role="recruiter")
        interviews.pick_slot(conn, tenant_id="carbon_bank", interview_id=i1["id"], slot_id=s1_next["id"], actor="recruiter")
        interviews.set_status(conn, tenant_id="carbon_bank", interview_id=i1["id"],
                              status="no_show", reason_code="candidate_no_show", actor="recruiter")
        conn.commit()

    slots = admin_conn.execute(
        "select status, reason_code from interview_slots where interview_id = %s order by created_at", (i1["id"],)
    ).fetchall()
    assert slots == [("rescheduled", "panelist_cancelled"), ("no_show", "candidate_no_show")]

    # DB trigger refuses editing timestamps or terminal status
    with _app_conn("cb_recruiter") as conn:
        with pytest.raises(psycopg.Error):
            conn.execute("update interview_slots set status = 'offered' where id = %s", (s1["id"],))
        conn.rollback()


# AC-11-04: UTC storage & DST-safe zoneinfo rendering ------------------------------------------------------------------


def test_utc_storage_and_dst_timezone_formatting(fresh_db, admin_conn):
    from app.core import interviews

    c1 = standard_candidates(admin_conn, "silico", 1)[0]
    with _app_conn("silico_pod_a") as conn:
        iv = interviews.create_interview(conn, tenant_id="silico", pod_id="pod-a", candidate_id=c1,
                                         title="TZ Check", default_timezone="America/New_York")
        # Winter date (EST = UTC-5, ICT = UTC+7): 2026-12-15 20:00 ICT = 13:00 UTC = 08:00 EST / 14:00 CET
        s_winter = interviews.offer_slot(conn, tenant_id="silico", interview_id=iv["id"],
                                         starts_at="2026-12-15T20:00", ends_at="2026-12-15T21:00",
                                         tz_name="Asia/Ho_Chi_Minh", offered_by_role="recruiter")
        # Summer DST date (EDT = UTC-4, CEST = UTC+2): 2026-07-15 20:00 ICT = 13:00 UTC = 09:00 EDT / 15:00 CEST
        s_summer = interviews.offer_slot(conn, tenant_id="silico", interview_id=iv["id"],
                                         starts_at="2026-07-15T20:00", ends_at="2026-07-15T21:00",
                                         tz_name="Asia/Ho_Chi_Minh", offered_by_role="recruiter")
        conn.commit()

    w_utc = admin_conn.execute("select starts_at at time zone 'UTC' from interview_slots where id = %s", (s_winter["id"],)).fetchone()[0]
    assert w_utc == datetime(2026, 12, 15, 13, 0, 0)

    ny_winter = interviews.format_slot(s_winter["starts_at"], s_winter["ends_at"], "America/New_York")
    de_winter = interviews.format_slot(s_winter["starts_at"], s_winter["ends_at"], "Europe/Berlin")
    ny_summer = interviews.format_slot(s_summer["starts_at"], s_summer["ends_at"], "America/New_York")
    de_summer = interviews.format_slot(s_summer["starts_at"], s_summer["ends_at"], "Europe/Berlin")
    assert "08:00" in ny_winter and "EST" in ny_winter
    assert "14:00" in de_winter and "CET" in de_winter
    assert "09:00" in ny_summer and "EDT" in ny_summer
    assert "15:00" in de_summer and "CEST" in de_summer


# AC-11-09: candidate erasure removes all 6 interview tables & PII scan finds 0 hits -----------------------------------


def test_erasure_removes_interviews_scorecards_and_client_feedback(fresh_db, admin_conn):
    import pii_scan
    from app.core import erasure, interviews
    from conftest import make_link, make_shortlist

    cid = str(admin_conn.execute(
        "insert into candidates (tenant_id, full_name, email, email_norm, phone, phone_norm, cv_text) "
        "values ('carbon_bank', 'Đặng Quỳnh Anh', 'dang.quynh.anh@example.vn', 'dang.quynh.anh@example.vn', "
        "'+84900001199', '+84900001199', 'CV of Đặng Quỳnh Anh') returning id"
    ).fetchone()[0])
    sl = make_shortlist(admin_conn, "carbon_bank", "cb-ta", [cid])
    link = make_link(admin_conn, sl, mint=False)

    with _app_conn("cb_recruiter") as conn:
        iv = interviews.create_interview(conn, tenant_id="carbon_bank", pod_id="cb-ta", candidate_id=cid,
                                         title="Erase Check", shortlist_item_id=sl["item_ids"][0],
                                         panelist_keys=["panelist_1"])
        slot = interviews.offer_slot(conn, tenant_id="carbon_bank", interview_id=iv["id"],
                                     starts_at="2026-12-23T09:00", ends_at="2026-12-23T10:00",
                                     tz_name="Asia/Ho_Chi_Minh", offered_by_role="recruiter")
        interviews.pick_slot(conn, tenant_id="carbon_bank", interview_id=iv["id"], slot_id=slot["id"], actor="recruiter")
        conn.commit()

    with _panelist_conn("cb_panelist_1", "panelist_1") as pconn:
        interviews.submit_scorecard(pconn, tenant_id="carbon_bank", pod_id="cb-ta", interview_id=iv["id"],
                                    panelist_key="panelist_1", role_fit=4, problem_solving=4, communication=4,
                                    recommendation="yes", comment="Strong match for Đặng Quỳnh Anh")
        pconn.commit()

    admin_conn.execute(
        "insert into interview_client_feedback (tenant_id, pod_id, interview_id, link_id, role_fit, problem_solving, "
        "communication, recommendation, comment) values ('carbon_bank', 'cb-ta', %s, %s, 5, 4, 5, 'strong_yes', "
        "'Call +84900001199 back')",
        (iv["id"], link["link_id"]),
    )

    out = erasure.erase("carbon_bank", cid, trigger="erase_api", actor_pod="cb-ta", actor_role="hr_exec")
    assert out["rows"]["interviews"] == 1
    assert out["rows"]["interview_scorecards"] == 1
    assert out["rows"]["interview_client_feedback"] == 1

    for tbl in ("interviews", "interview_panelists", "interview_slots", "panelist_bookings",
                "interview_scorecards", "interview_client_feedback"):
        assert admin_conn.execute(f"select count(*) from {tbl} where tenant_id = 'carbon_bank'").fetchone()[0] == 0, tbl

    # Events remain intact and carry 0 PII
    assert admin_conn.execute("select count(*) from events where event_name = 'interview_scorecard_submitted'").fetchone()[0] >= 1
    hits = pii_scan.scan_tables(admin_conn, ["interview_scorecards", "interview_client_feedback", "events"],
                                ["Đặng Quỳnh Anh", "dang.quynh.anh@example.vn", "+84900001199"])
    assert hits == [], hits
