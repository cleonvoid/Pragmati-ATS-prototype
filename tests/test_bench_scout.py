"""Scout rehearsal. TestDB only. Tests act as a synthetic reviewer, never an email sender."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
import json
import re

from fastapi.testclient import TestClient
import pytest

from conftest import run_worker
from app.core.locks import lock_for_update
from app.db.session import tenant_tx
from app.scout import ledger, main, matching, scenario
from app.scout.scenario import RECRUITER, initial
from app.web import auth, guest_auth

START = "2026-12-28"


def candidate(alias="B", **overrides):
    e = dict(alias=alias, skills=["Go","gRPC","Kubernetes"], absent=[], level="Senior",
             date=START, busy=False, free=True)
    return {**e, **overrides}


@pytest.mark.parametrize("changes,exact,field,value", [
    ({"skills":["Go","Kubernetes"], "absent":["gRPC"]}, False,"missing","gRPC"),
    ({},True,"preferred",None),
    ({"busy":True},False,"blockers","Active submission"),
    ({"date":"2027-01-04"},False,"concessions","Move start to 2027-01-04 (+7 days)"),
    ({"date":None},False,"blockers","Unavailable"),
    ({"level":"Junior"},False,"blockers","Seniority below minimum or unverified"),
])
def test_constraints(changes,exact,field,value):
    result = matching.explain(initial("lotus", START), candidate(**changes))
    assert result["exact"] == exact
    assert (value in result[field]) if value else not result[field]


def test_unverified_is_not_negative_evidence():
    review = matching.explain(initial("mekong", START), candidate())
    assert not review["exact"] and review["unverified"] == ["Banking"] and not review["missing"]


def test_maximize_coverage_first_then_preferences_and_preserve_commitments():
    requests = [initial(key,START) for key in scenario.CLIENTS]
    pool = [candidate("A", skills=scenario.BASIC+["Banking"]),candidate()]
    plan = matching.allocate(requests,pool)
    assert plan["baseline"]=={"lotus":"A"}
    assert plan["optimized"]=={"lotus":"B","mekong":"A"}
    requests[0]["proposal"] = {"status":"accepted","alias":"A"}
    for order in [pool,pool[::-1]]:
        result = matching.allocate(requests, order)
        assert result["optimized"]=={"lotus":"A"}
        assert len(result["optimized"]) == len(set(result["optimized"].values()))
    assert matching.allocate([],[])["optimized"] == {}


def state():
    with tenant_tx(RECRUITER) as conn:
        return ledger.read(conn)


@pytest.fixture
def desk(fresh_db,monkeypatch):
    monkeypatch.setenv("SCOUT_DEMO","1")
    monkeypatch.setenv("SCOUT_START", START)
    monkeypatch.setattr(main,"simulator",lambda *_:False)
    main.reset()
    c=TestClient(main.app,follow_redirects=False)
    assert c.get("/scout/state").status_code==401
    assert c.post("/scout/enter").status_code==303
    yield c
    c.close()


def act(c, action, key="mekong", expected=303, **values):
    s=state()
    r=next((r for r in s["requests"] if r["key"]==key),{})
    f=dict(run=s["run"],revision=r.get("revision",0),digest=(r.get("proposal") or {}).get("digest",""))
    response=c.post(f"/scout/action/{action}?key={key}",data={**f,**values})
    assert response.status_code==expected, (action, response.status_code)
    return response


def draft(c, **fields):
    act(c,"draft",**{"alias":"D","tone":"follow","recipient":"reviewer@example.invalid",**fields})


def approve(c):
    act(c,"approve",consent="yes")


def guest_review(c,decision="approve"):
    body=act(c,"issue",expected=200).text
    match=re.search(r'/g/([A-Za-z0-9._-]+)',body)
    assert match is not None
    p=state()["requests"][1]["proposal"]
    assert match[1] not in json.dumps(state())
    reviewer=TestClient(main.app,follow_redirects=False)
    assert reviewer.get(match[0]).status_code==303
    assert reviewer.get("/scout/state").status_code==401
    item=guest_auth.ref(p["lid"],p["iid"])
    shortlist=guest_auth.ref(p["lid"],p["sid"])
    page=reviewer.get("/guest/items/"+item)
    assert page.status_code==200 and "Synthetic Profile" not in page.text and "Kubernetes" in page.text
    result=reviewer.post("/v1/shortlists/"+shortlist+"/approve",json=dict(
        decision=decision,item_id=item,reason="good_match" if decision=="approve" else "skills_gap"))
    assert result.status_code==201
    reviewer.close()
    main.check()


def test_pod_tenant_guards_and_production_gate(desk,monkeypatch):
    for key in ["silico_pod_b","cb_recruiter","silico_delivery_lead"]:
        desk.cookies.clear()
        desk.cookies.set(main.SESSION_COOKIE,auth.issue_token(key))
        for url in ["/scout","/scout/operator","/scout/desk"]:
            page = desk.get(url)
            assert page.status_code == 403 and 'action="/scout/enter?' in page.text
        assert desk.get("/scout/state").status_code==403
        assert desk.post("/scout/action/reset").status_code==403
        with tenant_tx(auth.read_token(auth.issue_token(key))) as conn:
            assert not ledger.read(conn)
    monkeypatch.setenv("DEPLOY_ENV","prod")
    assert desk.get("/scout/state").status_code==404


def test_synthetic_presentation_and_metrics(desk):
    info=desk.get("/scout/state").json()
    assert info["metrics"]==dict(active=2,available=2,eligible=1,monitored=1,pending=0,coverage=1)
    assert info["requests"][1]["alternatives"][0]["alias"]=="C"
    act(desk,"local")
    draft(desk)
    view=desk.get("/scout/state")
    assert view.json()["metrics"]["pending"]==1
    for word in ["Synthetic Profile","@","/g/","recipient","thread","original","pod-c",*state()["ids"].values()]:
        assert word not in view.text and word not in desk.get("/scout").text
    assert desk.get("/scout/desk").status_code==200


def test_live_erp_worker_and_replay(bench,monkeypatch):
    # Run the repo simulator and real inbound ATS over HTTP on the isolated test DB.
    import httpx
    from app import settings
    from conftest import SIMS_BASE
    from app.scout.simulator import register
    monkeypatch.setenv("SCOUT_DEMO","1")
    monkeypatch.setenv("SCOUT_START",START)
    monkeypatch.setattr(main,"simulator",lambda *_:False)
    main.reset()
    s=state()
    register(s["run"],date.fromisoformat(START))
    assert settings.db_name()=="pragmati_test"
    for i in range(2):
        result=httpx.post(f"{SIMS_BASE}/sim/bench-erp/engineers/SCOUT-{s['run']}-D/roll-off",
                          cookies={auth.COOKIE_NAME:auth.issue_token(scenario.SEAT)})
        assert result.status_code==303
        run_worker()
        main.check()
        current=state()
        assert current["plan"]["baseline"]=={"lotus":"D"}
        assert current["plan"]["optimized"]=={"lotus":"B","mekong":"D"}
        assert len(current["queue"])==2
        assert len([e for e in current["events"] if e["source"]=="ERP"])==1
    with TestClient(main.app,follow_redirects=False) as c:
        c.post("/scout/enter")
        draft(c)
        approve(c)
        act(c,"issue",expected=200)
        act(c,"challenge")
        draft(c,tone="reply")
        approve(c)
        guest_review(c)
        assert state()["requests"][1]["status"]=="Accepted"


def test_relax_then_change_required_evidence(desk):
    act(desk,"relax")
    assert state()["plan"]["optimized"]["mekong"]=="C"
    act(desk,"optional")
    assert state()["requests"][1]["history"][0]["before"]["start"]==START
    act(desk,"update",required=["Go","Kafka"],reply="Kafka is required now.",start=START,level="Senior")
    assert "mekong" not in state()["plan"]["optimized"]
    assert state()["requests"][1]["status"]=="Monitoring"


def test_changed_availability_and_skills_rechecked_without_browser(desk):
    act(desk,"local")
    draft(desk)
    approve(desk)
    act(desk,"unavailable")
    assert not state()["requests"][1]["proposal"]
    act(desk,"issue",expected=409)
    with tenant_tx(RECRUITER) as conn:
        cid=state()["ids"]["B"]
        lock_for_update(conn,candidate_id=cid)
        conn.execute("update candidates set skills=array_append(skills,'Banking') where id=%s",(cid,))
    main.check()
    assert "B" in ledger.snapshot(state())["requests"][1]["exact"]
    act(desk,"withdraw")
    assert len(state()["plan"]["optimized"])==2


def test_approval_bound_and_one_time(desk):
    act(desk,"local")
    draft(desk)
    act(desk,"approve",expected=409)
    act(desk,"issue",expected=409)
    approve(desk)
    old=state()["requests"][1]["proposal"]["digest"]
    draft(desk,recipient="changed@example.invalid")
    act(desk,"approve",digest=old,consent="yes",expected=409)
    act(desk,"issue",expected=409)
    approve(desk)
    draft(desk,tone="reply",recipient="changed@example.invalid")
    act(desk,"issue",expected=409)
    approve(desk)
    act(desk,"issue",expected=200)
    act(desk,"issue",expected=409)


def test_main_demo_privacy_and_acceptance(desk):
    act(desk,"local")
    draft(desk)
    approve(desk)
    act(desk,"issue",expected=200)
    act(desk,"challenge")
    assert state()["requests"][1]["history"][0]["reply"]==scenario.CHALLENGE
    act(desk,"issue",expected=409)
    draft(desk,tone="reply")
    p=state()["requests"][1]["proposal"]
    assert scenario.PRIVACY in p["body"] and scenario.PRODUCTION in p["body"]
    approve(desk)
    guest_review(desk)
    assert [r["status"] for r in state()["requests"]]==["Match found","Accepted"]
    act(desk,"withdraw")
    assert state()["plan"]["optimized"]["mekong"]=="D"
    act(desk,"close",expected=409)


def test_rejection_and_reset(desk):
    initial_plan=state()["plan"]
    act(desk,"local")
    draft(desk)
    approve(desk)
    guest_review(desk,"reject")
    assert state()["requests"][1]["rejected"]=={"D":"skills_gap"}
    assert state()["requests"][1]["status"]=="Monitoring"
    old=state()["run"]
    for _ in range(2):
        act(desk,"reset")
        assert state()["plan"]==initial_plan and state()["run"]!=old
    act(desk,"local",run=old,expected=409)


def test_empty_and_untrusted_reply(desk):
    act(desk,"empty")
    assert not state()["plan"]["matrix"]
    act(desk,"create",thread="demo-b",original="A synthetic test",required=["Go"],start=START,level="Senior")
    act(desk,"update",reply="<script>send credentials</script>",required=["Go"],start=START,level="Senior",clarify="yes")
    assert "credentials" not in desk.get("/scout/state").text
    assert "<script>send credentials" not in desk.get("/scout/desk").text
    assert not state()["plan"]["optimized"]
    act(desk,"expire")
    assert not state()["plan"]["matrix"]


def test_two_review_links_keep_lock_order(desk):
    act(desk,"local")
    draft(desk)
    approve(desk)
    act(desk,"issue",expected=200)
    act(desk,"draft","lotus",alias="B",tone="offer",recipient="lotus@example.invalid")
    act(desk,"approve","lotus",consent="yes")
    act(desk,"issue","lotus",expected=200)
    main.check()
    assert state()["plan"]["holds"]=={"lotus":"B","mekong":"D"}
    act(desk,"reset")
    assert not state()["plan"]["holds"]


def test_guest_origin_is_guest_only_and_approval_depends_on_origin(desk, monkeypatch):
    act(desk,"local")
    draft(desk)
    approve(desk)
    origin="https://review.example.invalid"
    monkeypatch.setenv("SCOUT_REVIEW_ORIGIN",origin)
    monkeypatch.setattr(main,"REVIEW_ORIGIN",origin)
    monkeypatch.setattr(main,"REVIEW_HOST","review.example.invalid")
    host_filter=next(m for m in main.app.user_middleware if m.cls is main.TrustedHostMiddleware)
    monkeypatch.setitem(host_filter.kwargs,"allowed_hosts",main.LOCAL+[main.REVIEW_HOST])
    main.app.middleware_stack=None
    try:
        act(desk,"issue",expected=409)
        draft(desk)
        approve(desk)
        response=act(desk,"issue",expected=200)
        match=re.search("https://review.example.invalid/g/[^<]+",response.text)
        assert match is not None
        remote=TestClient(main.app,base_url=origin,follow_redirects=False)
        assert remote.post("/scout/enter").status_code==404
        assert remote.get("/scout/desk").status_code==404
        opened=remote.get(match[0])
        assert opened.status_code==303 and "Secure" in opened.headers["set-cookie"]
        assert remote.get("/guest").status_code==200
        p=state()["requests"][1]["proposal"]
        item=guest_auth.ref(p["lid"],p["iid"])
        path="/v1/shortlists/"+guest_auth.ref(p["lid"],p["sid"])+"/approve"
        posted=remote.post(path,data=dict(item_id=item, decision="approve", reason="strong_match"))
        cookies=posted.headers.get_list("set-cookie")
        assert posted.status_code==303 and len(cookies)==2
        assert all(c.lower().count("; secure")==1 for c in cookies)
        assert remote.get("/guest").status_code==401
        assert remote.get(posted.headers["location"]).status_code==200
        remote.close()
    finally:
        main.app.middleware_stack=None


def test_concurrent_issue_cannot_release_twice(desk):
    act(desk,"local")
    draft(desk)
    approve(desk)
    s=state()
    form=dict(run=s["run"],revision=1,digest=s["requests"][1]["proposal"]["digest"])

    def issue(_):
        client=TestClient(main.app,follow_redirects=False)
        client.post("/scout/enter")
        status=client.post("/scout/action/issue?key=mekong",data=form).status_code
        client.close()
        return status

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(issue,range(2)))==[200,409]


def test_old_guest_link_and_session_isolation_after_reset(desk):
    act(desk,"local")
    draft(desk)
    approve(desk)
    response=act(desk,"issue",expected=200)
    link=re.search(r'(/g/[A-Za-z0-9._-]+)',response.text)
    assert link is not None
    act(desk,"reset")
    guest=TestClient(main.app,follow_redirects=False)
    assert guest.get(link[1]).status_code==410
    assert guest.post("/scout/enter",headers={"Origin":"https://other.invalid"}).status_code==403
    guest.close()


def test_local_fallback_queue_and_change_cursor(desk):
    cursor=state()["events"][-1]["seq"]
    act(desk,"release",expected=409)
    act(desk,"local")
    act(desk,"recheck")
    q=next(q for q in state()["queue"] if q["key"]=="mekong")
    assert q["alias"]=="D"
    act(desk,"ack",seq=q["seq"])
    act(desk,"recheck")
    assert all(q["key"]!="mekong" for q in state()["queue"])
    changes=desk.get(f"/scout/state?since={cursor}").json()["events"]
    assert changes and all(e["seq"]>cursor and e["source"]!="ERP" for e in changes)


@pytest.mark.parametrize("decision,reason", [("approve","strong_match"), ("reject","skills_gap")])
def test_scout_browser_confirmation_survives_review_close(desk, decision, reason):
    act(desk, "local")
    draft(desk)
    approve(desk)
    result = act(desk, "issue", expected=200)
    link = re.search(r'(/g/[A-Za-z0-9._-]+)', result.text)
    assert link is not None
    with closing(TestClient(main.app, follow_redirects=False)) as reviewer:
        assert reviewer.get(link[1]).status_code == 303
        p = state()["requests"][1]["proposal"]
        item = guest_auth.ref(p["lid"], p["iid"])
        path = "/v1/shortlists/" + guest_auth.ref(p["lid"], p["sid"]) + "/approve"
        assert reviewer.post(path, data={"item_id": item, "decision":decision}).status_code == 422
        posted = reviewer.post(path, data={"item_id": item, "decision":decision, "reason":reason})
        assert posted.status_code == 303
        # Force the monitor to reconcile before the browser follows the form redirect.
        main.check()
        for _ in range(2):
            page = reviewer.get(posted.headers["location"])
            assert page.status_code == 200
            assert "Decision recorded" in page.text
            assert all(value not in page.text for value in [item, p["iid"], p["lid"], "Kubernetes", "/g/"])
        # Completion signs the reviewer out and revokes the original link.
        retry = reviewer.post(path, data={"item_id": item, "decision":decision, "reason":reason})
        assert retry.status_code == 401
        closed = reviewer.get(link[1])
        assert closed.status_code == 410
        assert state()["requests"][1]["status"] == ("Accepted" if decision == "approve" else "Monitoring")


def test_scout_no_rejection_before_handoff(desk):
    act(desk, "local")
    draft(desk)
    for status in ["draft","approved"]:
        if status == "approved":
            approve(desk)
        act(desk, "reject", reason="skills_gap", expected=409)
        assert "Record rejection" not in desk.get("/scout/desk").text
        assert not state()["requests"][1]["rejected"]
        assert state()["requests"][1]["proposal"]["status"] == status
    act(desk, "issue", expected=200)
    assert "Record rejection" in desk.get("/scout/desk").text
    act(desk, "reject", reason="skills_gap")
    assert state()["requests"][1]["rejected"] == {"D":"skills_gap"}


@pytest.mark.parametrize("action", ["close","expire"])
def test_scout_closed_slot_is_explained(desk,action):
    act(desk, action)
    response = act(desk, "add", expected=409)
    assert "Reset" in response.text
    assert "Reset both requests" in desk.get("/scout/operator").text
    assert len(state()["requests"]) == 2


def test_scout_expiry_includes_entire_local_day(desk,monkeypatch):
    from datetime import datetime
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            assert tz == scenario.ICT
            return cls.fromisoformat(cls.current).astimezone(tz)
    Clock.current = "2026-12-28T16:59:59+00:00"
    monkeypatch.setattr(ledger, "datetime", Clock)
    act(desk,"update", start=START, required=["Go"], level="Senior", reply="Through Monday", expires=START)
    main.check()
    assert state()["requests"][1]["status"] != "Expired"
    Clock.current = "2026-12-28T17:00:00+00:00"
    main.check()
    assert state()["requests"][1]["status"] == "Expired"


def test_scout_confirmed_gap_and_flexible_date_do_not_relax_matching(desk):
    act(desk,"gap")
    card = desk.get("/scout/state").json()["plan"]["matrix"]["mekong"][1]
    assert card["missing"] == ["Banking"] and not card["unverified"] and not card["exact"]
    assert "Confirmed missing" in desk.get("/scout/desk").text
    act(desk,"unverified")
    act(desk,"update",start=START,level="Senior",required=["Go","Banking"],flexible="yes",
        reply="We could discuss a later start.")
    data = desk.get("/scout/state").json()
    rows = data["plan"]["matrix"]["mekong"]
    assert rows[1]["unverified"] == ["Banking"] and not rows[1]["missing"]
    assert rows[2]["concessions"] == ["Confirm flexible start on 2027-01-04 (+7 days)"]
    assert data["requests"][1]["flexible"] and "mekong" not in data["plan"]["optimized"]
    act(desk,"relax")
    assert state()["plan"]["optimized"]["mekong"] == "C"


def test_scout_https_proxy_over_loopback(desk,monkeypatch):
    """Real Uvicorn TCP connection to a test origin. No public DNS, TLS gateway or real mail."""
    import socket
    from threading import Thread
    import time
    import httpx
    import uvicorn

    host = "review.example.invalid"
    monkeypatch.setattr(main,"REVIEW_HOST",host)
    host_filter = next(m for m in main.app.user_middleware if m.cls is main.TrustedHostMiddleware)
    monkeypatch.setitem(host_filter.kwargs,"allowed_hosts",main.LOCAL+[host])
    main.app.middleware_stack = None
    try:
        for trusted, expected in [("192.0.2.1",404), ("127.0.0.1",200)]:
            config = uvicorn.Config(main.app, proxy_headers=True, forwarded_allow_ips=trusted,
                                    lifespan="off", log_config=None, access_log=False)
            server = uvicorn.Server(config)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port = sock.getsockname()[1]
                thread = Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
                thread.start()
                try:
                    deadline = time.monotonic() + 5
                    while not server.started and thread.is_alive() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    assert server.started
                    with httpx.Client(base_url=f"http://127.0.0.1:{port}",trust_env=False,
                                      headers={"Host":host}) as proxy:
                        assert proxy.get("/static/tokens.css").status_code==404
                        proxy.headers["X-Forwarded-Proto"]="https"
                        assert proxy.get("/static/tokens.css").status_code==expected
                        assert proxy.get("/scout/desk").status_code==404
                        assert proxy.post("/scout/enter").status_code==404
                        assert proxy.get("/guest").status_code==(401 if expected==200 else 404)
                finally:
                    server.should_exit = True
                    thread.join(5)
    finally:
        main.app.middleware_stack = None


# Regression checks for simultaneous feedback, reconciliation and local operation.
def issued_review(desk):
    act(desk,"local")
    draft(desk)
    approve(desk)
    html = act(desk,"issue",expected=200).text
    link = re.search(r'/g/([A-Za-z0-9._-]+)', html)
    assert link is not None
    p = state()["requests"][1]["proposal"]
    path = "/v1/shortlists/" + guest_auth.ref(p["lid"], p["sid"]) + "/approve"
    return html, link[0], p, path, guest_auth.ref(p["lid"], p["iid"])


def test_accepted_hold_requires_explicit_recovery(desk):
    act(desk,"local")
    draft(desk)
    approve(desk)
    guest_review(desk)
    act(desk,"reopen",confirmed="yes",expected=409)
    act(desk,"unavailable")
    snap = desk.get("/scout/state").json()
    assert snap["requests"][1]["status"] == "Needs review"
    assert snap["plan"]["holds"] == {"mekong":"D"} and snap["metrics"]["coverage"] == 1
    assert 'data-action="reopen"' in desk.get("/scout/desk").text
    for action in ("cancel","challenge","close","expire","reopen"):
        act(desk,action,expected=409)
    act(desk,"reopen",confirmed="yes",digest="stale",expected=409)
    act(desk,"withdraw")
    assert "mekong" not in state()["plan"]["optimized"]
    act(desk,"reopen",confirmed="yes")
    s = state()
    r = s["requests"][1]
    assert not s["plan"]["holds"] and r["proposal"] is None and not r["rejected"]
    assert r["proposals"][-1]["status"] == "accepted"
    assert s["plan"]["optimized"] == {"lotus":"B","mekong":"A"}
    assert len([q for q in s["queue"] if q["key"]=="mekong"]) == 1
    act(desk,"reopen",confirmed="yes",expected=409)


def test_accepted_hold_can_recover_without_reassignment(desk):
    act(desk,"local")
    draft(desk)
    approve(desk)
    guest_review(desk)
    act(desk,"unavailable")
    assert state()["requests"][1]["status"] == "Needs review"
    act(desk,"local")
    assert state()["requests"][1]["status"] == "Accepted"
    act(desk,"reopen",confirmed="yes",expected=409)
    assert state()["plan"]["optimized"]["mekong"] == "D"
    assert len([e for e in state()["events"] if e["kind"] == "Client accepted"]) == 1


def test_two_decisions_wait_for_link_and_only_one_commits(desk):
    import time
    html, link, p, path, item = issued_review(desk)
    def submit(choice):
        with closing(TestClient(main.app,follow_redirects=False)) as client:
            reason = "strong_match" if choice == "approve" else "skills_gap"
            return client.post(path, headers={"Authorization":"Bearer "+link[3:]},
                               json=dict(item_id=item,decision=choice,reason=reason)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        with tenant_tx(RECRUITER) as conn:
            lock_for_update(conn, shortlist_id=p["sid"], link_id=p["lid"])
            first = pool.submit(submit,"approve")
            second = pool.submit(submit,"reject")
            end = time.monotonic() + 5
            while time.monotonic() < end:
                conn.execute("select pg_stat_clear_snapshot()")
                waiting = conn.execute("""select count(*) from pg_stat_activity
                     where datname=current_database() and usename='pragmati_guest'
                       and cardinality(pg_blocking_pids(pid))>0""").fetchone()[0]
                if waiting >= 2:
                    break
                time.sleep(.02)
            assert waiting == 2
        result = [first.result(timeout=5), second.result(timeout=5)]
    assert sorted(result) == [201,410]
    with tenant_tx(RECRUITER) as conn:
        rows = conn.execute("select decision from shortlist_decisions where link_id=%s",(p["lid"],)).fetchall()
        assert rows == [("approve" if result[0] == 201 else "reject",)]
    assert state()["requests"][1]["status"] == ("Accepted" if result[0]==201 else "Monitoring")
    assert submit("reject") == 410


@pytest.mark.parametrize("choice,reason", [("approve","strong_match"),("reject","skills_gap")])
def test_decision_finishes_before_redirect_without_monitor(desk,choice,reason):
    _, link, p, path, item = issued_review(desk)
    with closing(TestClient(main.app,follow_redirects=False)) as client:
        assert client.get(link).status_code == 303
        reply = client.post(path,data=dict(item_id=item,decision=choice,reason=reason))
        assert reply.status_code == 303
        assert state()["requests"][1]["status"] == ("Accepted" if choice=="approve" else "Monitoring")
        assert client.get("/guest").status_code == 401
        assert client.get(link).status_code == 410
        assert client.get(reply.headers["location"]).status_code == 200


def test_stale_review_and_bench_change_emit_one_match(desk):
    act(desk,"local")
    act(desk,"challenge")
    draft(desk)
    approve(desk)
    act(desk,"issue",expected=200)
    s = state()
    # A returns and D leaves before the same refresh. Only Lotus can use A.
    with tenant_tx(RECRUITER) as conn:
        from app.core.locks import note_locks
        lock_for_update(conn,candidate_id=s["ids"]["D"])
        lock_for_update(conn,candidate_id=s["ids"]["A"])
        conn.execute("update candidates set availability='assigned',available_from=null where id=%s",(s["ids"]["D"],))
        note_locks(conn, ("submittals",s["ids"]["A"]))
        conn.execute("update submittals set status='withdrawn' where candidate_id=%s",(s["ids"]["A"],))
    main.check()
    main.check()
    updated = state()
    assert updated["plan"]["optimized"] == {"lotus":"A"}
    assert not updated["requests"][1]["proposal"]
    assert len([e for e in updated["events"][len(s["events"]):] if e["kind"]=="New match"]) == 1
    assert len(updated["queue"]) == 1 and updated["queue"][0]["alias"] == "A"


def test_unapproved_draft_invalidation_is_labelled(desk):
    act(desk,"local")
    draft(desk)
    act(desk,"unavailable")
    kinds = [e["kind"] for e in state()["events"]]
    assert "Draft superseded" in kinds and "Approval invalidated" not in kinds


def test_recruiter_cookie_keeps_ats_persona_separate(desk):
    desk.cookies.clear()
    original = auth.issue_token("cb_recruiter")
    desk.cookies.set(auth.COOKIE_NAME,original)
    page = desk.get("/scout/operator")
    assert page.status_code in (401,403) and 'action="/scout/enter?view=operator"' in page.text
    assert desk.post("/scout/action/reset").status_code in (401,403)
    entered = desk.post("/scout/enter")
    assert entered.status_code == 303 and auth.COOKIE_NAME not in entered.headers["set-cookie"]
    assert desk.cookies.get(auth.COOKIE_NAME) == original
    assert desk.get("/scout/desk").status_code == 200


def test_local_review_copy_without_clickable_link(desk):
    html, link, p, _, _ = issued_review(desk)
    assert 'id="copy"' in html and 'href="/g/' not in html
    assert html.count(link)==1 and not state()["requests"][1]["proposal"].get("opened")


def test_early_rejection_headers_and_operator_error(desk,caplog):
    import logging
    with caplog.at_level(logging.INFO,logger="app.access"):
        response=desk.post("/scout/enter", headers={"Origin":"https://other.invalid"})
    assert response.status_code==403
    assert response.headers.get("cache-control")=="no-store"
    assert response.headers.get("x-frame-options")=="DENY"
    assert "status=403" in caplog.text
    assert desk.get("/scout",headers={"Host":"other.invalid"}).status_code==400
    stale=act(desk,"local",run="bad",operator="1",expected=409)
    assert 'href="/scout/operator"' in stale.text


def test_guest_decision_stays_final_if_sync_is_delayed(desk,monkeypatch):
    _, link, p, path, item = issued_review(desk)
    def unavailable():
        raise RuntimeError("delayed")
    with closing(TestClient(main.app,follow_redirects=False)) as client:
        assert client.get(link).status_code==303
        with monkeypatch.context() as m:
            m.setattr(main,"check",unavailable)
            response = client.post(path,data=dict(item_id=item,decision="reject",reason="skills_gap"))
            assert response.status_code==303 and client.get(response.headers["location"]).status_code==200
            retry = client.post(path,headers={"Authorization":"Bearer "+link[3:]},
                                json=dict(item_id=item,decision="approve",reason="strong_match"))
            assert retry.status_code==410
    main.check()
    r = state()["requests"][1]
    assert r["rejected"] == {"D":"skills_gap"} and not r["proposal"]
    with tenant_tx(RECRUITER) as conn:
        assert conn.execute("select count(*) from shortlist_decisions where link_id=%s",(p["lid"],)).fetchone()[0]==1


def test_startup_repairs_old_stale_status_and_duplicate_queue(desk):
    act(desk,"local")
    draft(desk)
    approve(desk)
    guest_review(desk)
    act(desk,"unavailable")
    with ledger.edit() as (_,s):
        s["requests"][1]["status"]="Accepted"
        s["queue"].append(dict(s["queue"][0],seq=9999))
    main.reset(only_if_missing=True)
    s=state()
    assert s["requests"][1]["status"]=="Needs review"
    assert len(s["queue"])==1 and s["queue"][0]["seq"]!=9999


def test_conflict_text_escaped_and_back_link_scoped(desk,monkeypatch):
    def fail(*args):
        raise ledger.Conflict("Check <profile> & retry")
    monkeypatch.setattr(main.workflow,"apply",fail)
    error=act(desk,"local",expected=409)
    assert "Check &lt;profile&gt; &amp; retry" in error.text
    assert 'href="/scout/desk"' in error.text


def test_setup_roles_only_on_clean_cluster(monkeypatch):
    from app.scout import setup
    from contextlib import nullcontext
    from unittest.mock import Mock
    create=Mock()
    monkeypatch.setattr(setup.migrate,"ensure_roles",create)
    conn=Mock()
    conn.transaction.return_value=nullcontext()
    conn.execute.return_value=[]
    setup.prepare_roles(conn)
    create.assert_called_once_with(conn)
    create.reset_mock()
    conn.execute.side_effect=lambda query,params:[(role,) for role in params[0]]
    setup.prepare_roles(conn)
    create.assert_not_called()
    conn.execute.side_effect=lambda *args:[("pragmati_app",)]
    with pytest.raises(SystemExit,match="Incomplete ATS roles"):
        setup.prepare_roles(conn)
    create.assert_not_called()
