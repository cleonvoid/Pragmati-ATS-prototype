"""FIX-11: a pod note on an exec_band_L9 candidate is visible only to who can see that candidate.

The pod_notes policy checks tenant and pod only. The HR exec shares Carbon Bank's pod with the recruiter, so the
HR exec's note on the executive showed to the recruiter on the home page (candidate_sources already joins candidates).
"""

import psycopg
from conftest import app_dsn, l9_record, login, set_persona

NOTE = "fix11-exec-note-unique-7f3a"


def _clean(admin_conn):
    admin_conn.execute("delete from pod_notes where body = %s", (NOTE,))
    admin_conn.commit()


def test_recruiter_home_does_not_show_the_hr_execs_note_on_an_exec_candidate(client, admin_conn):
    cid = str(l9_record(admin_conn)[0])
    try:
        login(client, "cb_hr_exec")
        r = client.post(f"/candidates/{cid}/notes", data={"body": NOTE}, follow_redirects=False)
        assert r.status_code == 303, "the HR exec could not add the note: the test set-up is wrong"
        login(client, "cb_recruiter")
        assert NOTE not in client.get("/").text
    finally:
        _clean(admin_conn)


def test_pod_notes_of_a_hidden_candidate_are_zero_rows_for_the_recruiter_role(admin_conn):
    cid = str(l9_record(admin_conn)[0])
    admin_conn.execute(
        "insert into pod_notes (tenant_id, pod_id, candidate_id, body) values ('carbon_bank', 'cb-ta', %s, %s)",
        (cid, NOTE),
    )
    admin_conn.commit()
    try:
        with psycopg.connect(app_dsn()) as conn:
            set_persona(conn, "carbon_bank", "cb-ta", "recruiter")
            assert conn.execute("select count(*) from pod_notes where candidate_id = %s", (cid,)).fetchone()[0] == 0
            assert conn.execute("select count(*) from candidates where id = %s", (cid,)).fetchone()[0] == 0  # control
    finally:
        _clean(admin_conn)
