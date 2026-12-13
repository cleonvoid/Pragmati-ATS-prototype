"""FIX-15: the retention sweep must count every activity on a candidate, not only the tables of 020 and 032 (review H-5).

A client decision on a shortlist, a scorecard, client feedback, a slot, an offer sign-off, a disagreement, a pod's
acknowledgement or an advance writes its own row and leaves its parent's timestamps alone. candidates_last_activity()
did not read those rows, so a candidate idle for 400 days by the old sources was erased the week a client approved them.

Each case: a candidate and every parent row 400 days old, one recent row in the table under test, then the sweep.
Triggers are off while the rows are planted (session_replication_role), so only the function decides.

Name keyword for `pytest -k`: fix15.
"""

from datetime import timedelta

import pytest

from test_retention import NOW, erased, planted, sweep

PARENTS = """
with sl as (insert into shortlists (tenant_id, pod_id, title) values ('silico', 'pod-a', 'Fix 15') returning id),
     it as (insert into shortlist_items (tenant_id, pod_id, shortlist_id, candidate_id, position, added_at)
            select 'silico', 'pod-a', sl.id, %(c)s, 1, %(old)s from sl returning id, shortlist_id),
     gl as (insert into guest_links (tenant_id, pod_id, shortlist_id, token_sha256, reviewer_label, created_at, expires_at)
            select 'silico', 'pod-a', sl.id, sha256(gen_random_uuid()::text::bytea), 'Reviewer', %(old)s, %(old)s + interval '72 hours' from sl returning id),
     iv as (insert into interviews (tenant_id, pod_id, candidate_id, title, created_at, updated_at)
            values ('silico', 'pod-a', %(c)s, 'Technical interview', %(old)s, %(old)s) returning id),
     of as (insert into offers (tenant_id, pod_id, candidate_id, template_code, status, created_at, updated_at)
            values ('silico', 'pod-a', %(c)s, 'si_contractor', 'pending_approval', %(old)s, %(old)s) returning id),
     rq as (insert into requisitions (tenant_id, pod_id, title, headcount, source, status)
            values ('silico', 'pod-a', 'Fix 15', 1, 'app', 'open') returning id),
     rn as (insert into screening_runs (tenant_id, pod_id, requisition_id, candidate_ids, criteria, criteria_sha256,
                                        model_code, prompt_version, candidates, started_by_role)
            select 'silico', 'pod-a', rq.id, array[%(c)s::uuid], '{Go experience}', 'x', 'standin-v1', 'v1', 1, 'recruiter' from rq
            returning id),
     rs as (insert into screening_results (run_id, tenant_id, pod_id, candidate_id, status, updated_at)
            select rn.id, 'silico', 'pod-a', %(c)s, 'failed', %(old)s from rn returning id, run_id)
select (select id from it), (select shortlist_id from it), (select id from gl), (select id from iv), (select id from of),
       (select id from rs), (select run_id from rs)
"""

RECENT = {
    "shortlist_decision": "insert into shortlist_decisions (tenant_id, pod_id, link_id, item_id, decision, reason, decided_at) "
                          "values ('silico', 'pod-a', %(link)s, %(item)s, 'approve', 'strong_match', %(t)s)",
    "interview_scorecard": "insert into interview_scorecards (tenant_id, pod_id, interview_id, panelist_key, role_fit, "
                           "problem_solving, communication, recommendation, submitted_at) "
                           "values ('silico', 'pod-a', %(iv)s, 'p1', 4, 4, 4, 'yes', %(t)s)",
    "interview_client_feedback": "insert into interview_client_feedback (tenant_id, pod_id, interview_id, link_id, role_fit, "
                                 "problem_solving, communication, recommendation, submitted_at) "
                                 "values ('silico', 'pod-a', %(iv)s, %(link)s, 4, 4, 4, 'yes', %(t)s)",
    "interview_slot": "insert into interview_slots (tenant_id, pod_id, interview_id, starts_at, ends_at, created_at) "
                      "values ('silico', 'pod-a', %(iv)s, %(t)s, %(t)s + interval '1 hour', %(t)s)",
    "offer_decision": "insert into offer_decisions (tenant_id, pod_id, offer_id, version_id, step, decision, decided_at) "
                      "values ('silico', 'pod-a', %(offer)s, gen_random_uuid(), 'client', 'approve', %(t)s)",
    "screening_disagreement": "insert into screening_disagreements (result_id, run_id, tenant_id, pod_id, candidate_id, "
                              "reason, disagreed_by_role, created_at) "
                              "values (%(result)s, %(run)s, 'silico', 'pod-a', %(c)s, 'underrated', 'recruiter', %(t)s)",
    "submittal_acknowledgement": "insert into submittal_acknowledgements (tenant_id, pod_id, candidate_id, action, reason, "
                                 "other_pods, created_at) values ('silico', 'pod-a', %(c)s, 'log_contact', "
                                 "'Client asked for this engineer again', 1, %(t)s)",
    "screening_advance": "insert into screening_advances (tenant_id, pod_id, run_id, candidate_id, shortlist_id, band, "
                         "reason, actor_role, created_at) values ('silico', 'pod-a', %(run)s, %(c)s, %(shortlist)s, 'C', "
                         "'Strong references from the last client', 'recruiter', %(t)s)",
}


@pytest.mark.parametrize("kind", RECENT)
def test_fix15_recent_activity_keeps_an_old_candidate(fresh_db, admin_conn, kind):
    cid = planted(admin_conn, days=400, consent=False)
    old, recent = NOW - timedelta(days=400), NOW - timedelta(days=10)
    admin_conn.execute("set session_replication_role = replica")
    try:
        item, shortlist, link, iv, offer, result, run = admin_conn.execute(PARENTS, {"c": cid, "old": old}).fetchone()
        admin_conn.execute(RECENT[kind], {"c": cid, "t": recent, "item": item, "shortlist": shortlist, "link": link,
                                          "iv": iv, "offer": offer, "result": result, "run": run})
    finally:
        admin_conn.execute("set session_replication_role = origin")
    assert sweep()["silico"]["erased"] == 0
    assert not erased(admin_conn, cid), f"a {kind} 10 days ago must keep the candidate"


def test_fix15_parents_alone_leave_the_candidate_due(fresh_db, admin_conn):
    """The control: the same old parents and no recent row, so the case above is decided by its one recent row."""
    cid = planted(admin_conn, days=400, consent=False)
    admin_conn.execute("set session_replication_role = replica")
    try:
        admin_conn.execute(PARENTS, {"c": cid, "old": NOW - timedelta(days=400)})
    finally:
        admin_conn.execute("set session_replication_role = origin")
    assert sweep()["silico"]["erased"] == 1
    assert erased(admin_conn, cid)
