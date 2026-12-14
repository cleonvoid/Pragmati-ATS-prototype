"""FIX-12: a screening call that outlives an erasure must not write the erased candidate's CV quotes to scoring_cache.

The model call runs outside any transaction. Its claim can go stale; another worker then finishes the row, and the
erasure (which refuses only pending or running rows) goes ahead and deletes it. The first worker's store is then
refused (False), but the cache insert after it still ran, and kept the quotes of an erased person.
"""

from conftest import add_candidates, admin_dsn, live, run_page, run_worker, start_run, new_requisition  # noqa: F401
from test_screening_worker import admin


def test_fix12_erasure_during_the_model_call_leaves_nothing_in_scoring_cache(client, live):
    from app.adapters import scoring
    from app.core import erasure

    rid = new_requisition(client, "silico_pod_a")
    with admin() as a:
        cid = add_candidates(a, "silico", 1)[0]
    scorer = scoring.select()
    send = scorer.send

    def send_then_erase(body):
        raw = send(body)  # the model answers ...
        with admin() as a:  # ... meanwhile another worker took over the stale claim and finished the row ...
            a.execute("update screening_results set status = 'failed' where candidate_id = %s", (cid,))
        erasure.erase("silico", cid, trigger="retention", actor_pod="", actor_role="system")  # ... and then the person is erased
        return raw

    scorer.send = send_then_erase
    start_run(client, rid)
    run_worker()
    with admin() as a:
        assert a.execute("select erased_at is not null from candidates where id = %s", (cid,)).fetchone()[0], \
            "set-up: the candidate was not erased during the call"
        left = a.execute("select count(*) from scoring_cache where candidate_id = %s", (cid,)).fetchone()[0]
    assert left == 0, "the erased candidate's result (CV quotes) is in scoring_cache"
