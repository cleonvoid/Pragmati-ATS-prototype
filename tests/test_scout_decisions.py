"""Synthetic Bench Scout 2.1 decision support."""
from contextlib import closing
from copy import deepcopy

from fastapi.testclient import TestClient
import pytest

from test_bench_scout import desk, state, act, draft, approve, issued_review
from app.db.session import tenant_tx
from app.scout import challenges, decisions as ds, main, matching
from app.scout.ledger import Conflict
from app.scout.scenario import BASIC, CLIENTS, PRODUCTION, RECRUITER, initial

START = "2026-12-28"


def scene(released=False, late="2027-01-04"):
    pool = [dict(alias=a, skills=BASIC + (["Banking"] if a != "B" else []) + ([PRODUCTION] if a in "CD" else []),
                 level="Senior", absent=[], busy=a == "A", free=a != "D" or released,
                 date=late if a == "C" else None if a == "D" and not released else START) for a in "ABCD"]
    return [initial(k, START) for k in CLIENTS], pool


@pytest.mark.parametrize("skill", ["Banking", PRODUCTION])
def test_allocation_explains_verified_swap(skill):
    rs, pool = scene(True)
    rs[0]["preferred"] = [skill]
    rs[1]["required"] = BASIC + [skill]
    x = matching.impact(rs, matching.allocate(rs, pool))
    assert (x["before"]["percent"], x["after"]["percent"], x["percentage_points"]) == (50, 100, 50)
    assert x["changed"] == [dict(key="lotus", before="D", after="B"), dict(key="mekong", before=None, after="D")]
    assert x["decisive"][0]["skill"] == skill and skill in x["explanation"]
    rs[1]["required"].append("AWS")
    pool[3]["skills"].append("AWS")
    assert not matching.impact(rs, matching.allocate(rs, pool))["decisive"]


def test_neutral_and_empty():
    rs, pool = scene()
    for requests in (rs, []):
        x = matching.impact(requests, matching.allocate(requests, pool))
        assert not x["gain"] and not x["changed"] and not x["decisive"]
    assert x["after"]["percent"] is None


def test_delays_are_pure_and_minimum_is_exact():
    rs, pool = scene()
    before = deepcopy((rs, pool))
    rows = ds.presets(rs, pool, "mekong")
    assert [r["coverage"]["matched"] for r in rows] == [1, 1, 1, 1, 2, 2]
    assert rows[4]["alias"] == "C"
    result = ds.preview(rs, pool, ds.Patch(key="mekong", days=5))
    assert result["options"][0]["delay"] == 2 and result["options"][0]["start"] == "2027-01-04"
    assert before == (rs, pool)
    pool[2]["date"] = "2027-01-03"
    result = ds.preview(rs, pool, ds.Patch(key="mekong"))
    assert result["options"][0]["delay"] == 6


def test_skills_competition_and_commitments():
    rs, pool = scene()
    patch = ds.Patch(key="mekong", skills={"Banking": "preferred"})
    result = ds.preview(rs, pool, patch)
    assert result["newly_eligible"]["mekong"] == ["B"] and not result["improved"]
    result = ds.preview(rs, pool, ds.Patch(key="mekong", start="2027-01-04", skills={PRODUCTION: "required"}))
    assert result["improved"] and result["becomes_fulfillable"] and not result["other_requests"]
    rs[0]["proposal"] = dict(status="accepted", alias="B")
    assert not ds.preview(rs, pool, patch)["newly_eligible"]["mekong"]
    with pytest.raises(Conflict):
        ds.preview(rs, pool, ds.Patch(key="other"))
    with pytest.raises(Conflict):
        ds.Patch(key="mekong", skills={"fiction": "required"})


def test_readonly_operations_and_projection(desk):
    before = state()
    assert desk.post("/scout/preview", json={"key":"other"}).status_code == 409
    assert desk.post("/scout/preview", json={"key":"lotus","owner":1}).status_code == 422
    result = desk.post("/scout/preview", json={"key":"mekong","days":5}).json()
    assert result["options"][0]["delay"] == 2
    send = dict(action="start", version=before["version"], question=dict(kind="compare", key="mekong"))
    view = desk.post("/scout/challenge", json=send).json()
    assert view["recovery"]["delay"] == 7 and len(view["presets"]) == 6
    assert desk.get("/scout/state").json()["presentation"] == view
    assert desk.post("/scout/challenge", json=dict(action="clear", version=before["version"])).json() is None
    assert desk.get("/scout/state").json()["presentation"] is None
    assert before == state()


def proposal(**updates):
    s = state()
    return dict(dict(run=s["run"], revision=s["requests"][1]["revision"], source="Dot-guided",
                     patch=dict(key="mekong", skills={"Kubernetes":"required", PRODUCTION:"required"},
                                start="2027-01-04"), protected=["Phone"]), **updates)


def submit(desk, operation, body, expected=200):
    response = desk.post("/scout/"+operation, json=body)
    assert response.status_code == expected, response.status_code
    return response.json()


def confirm(desk, response, expected=200):
    return submit(desk, "requirements/confirm", dict(review=response["review"], confirmed=True), expected)


def test_propose_confirm_once_and_privacy(desk):
    before = state()
    preview = submit(desk, "requirements/preview", proposal())
    assert [d["field"] for d in preview["diff"]] == ["Start date", PRODUCTION]
    assert "Kubernetes" in preview["unchanged"] and preview["protected"] == ["Phone"]
    assert preview["projected"]["assignments"]["mekong"] == "C"
    assert before == state()
    submit(desk, "requirements/confirm", dict(review=preview["review"], confirmed=False), 409)
    result = confirm(desk, preview)
    after = state()
    assert result == {"revision":2, "assigned":"C"}
    assert confirm(desk, preview) == result and state() == after
    r = after["requests"][1]
    assert r["history"][0]["before"]["start"] == START and r["privacy"] and not r["proposal"]
    assert r["required"] == BASIC+["Banking",PRODUCTION]
    assert not any(e["kind"] in ("Recruiter approval","Delivery reported") for e in after["events"])


def test_unsupported_ambiguous_discard_and_revision(desk):
    before = state()
    for field in ("policy", "owner", "contact", "recipient", "permissions", "status", "pod", "history"):
        response = submit(desk, "requirements/preview", proposal(**{field:"private input"}), 422)
        assert "private input" not in str(response)
    submit(desk, "requirements/preview", proposal(patch={"key":"mekong", "free":True}), 422)
    submit(desk, "requirements/preview", proposal(revision=0), 409)
    q = submit(desk, "requirements/preview", proposal(ambiguous=["Start date"]))
    assert not q["confirmable"]
    confirm(desk, q, 409)
    q = submit(desk, "requirements/preview", proposal(patch={"key":"mekong", "skills":{"Go":"required"}}))
    assert not q["diff"] and not q["confirmable"]
    q = submit(desk, "requirements/preview", proposal())
    submit(desk, "requirements/discard", dict(review=q["review"]))
    confirm(desk, q, 409)
    assert state() == before
    q = submit(desk, "requirements/preview", proposal())
    act(desk,"optional")
    confirm(desk, q, 409)


def test_stale_impact_even_before_monitor_refresh(desk):
    q = submit(desk, "requirements/preview", proposal())
    before = state()
    with tenant_tx(RECRUITER) as conn:
        conn.execute("update candidates set available_from='2027-01-10' where id=%s", (before["ids"]["C"],))
    confirm(desk, q, 409)
    assert state() == before


@pytest.mark.parametrize("issued", [True, False])
def test_preview_respects_reviews_then_confirmation_supersedes(desk, issued):
    act(desk, "local")
    draft(desk)
    approve(desk)
    if issued:
        act(desk, "issue", expected=200)
    before = state()
    p = before["requests"][1]["proposal"]

    def revoked():
        with tenant_tx(RECRUITER) as conn:
            return conn.execute("select revoked_at is not null from guest_links where id=%s",(p["lid"],)).fetchone()[0]

    submit(desk,"preview",dict(key="mekong",days=7))
    q = submit(desk, "requirements/preview", proposal())
    assert q["supersedes"] and state() == before
    if issued:
        assert not revoked()
    confirm(desk, q)
    r = state()["requests"][1]
    assert r["proposal"] is None and r["proposals"][-1]["status"] == "superseded"
    if issued:
        assert revoked()


def test_challenge_chain_recovery_staleness_and_isolation(desk):
    act(desk,"local")
    live = state()
    def run(action, q=None, expected=200):
        return submit(desk, "challenge",dict(version=state()["version"],action=action,question=q),expected)
    first = run("start",dict(kind="unavailable", alias="D"))
    assert first["gain"] == -1 and first["recovery"]["alias"] == "C" and first["recovery"]["delay"] == 7
    combined = run("follow",dict(kind="change", patch={"key":"mekong", "days":7}))
    assert combined["gain"] == 0 and combined["previous"]["matched"] == 1
    assert combined["projected"]["assignments"] == {"lotus":"B", "mekong":"C"}
    short = run("follow",dict(kind="change",patch={"key":"mekong","days":5}))
    assert short["gain"] == -1 and short["recovery"]["delay"] == 2
    assert run("undo") == combined
    with closing(TestClient(main.app, follow_redirects=False)) as other:
        for path, body in [("preview", {"key":"lotus"}), ("challenge",dict(action="clear",version=live["version"])),
                           ("requirements/preview",proposal())]:
            assert other.post("/scout/"+path,json=body).status_code == 401
        other.post("/scout/enter")
        assert other.get("/scout/state").json()["presentation"] is None
        review = submit(desk, "requirements/preview", proposal())
        confirm(other, review, 409)
        submit(other, "challenge", dict(action="clear",version=live["version"]))
        assert desk.get("/scout/state").json()["presentation"] == combined
    assert live == state()
    act(desk,"gap")
    assert desk.get("/scout/state").json()["presentation"] == {"stale": True}
    run("follow",dict(kind="minimum"),409)
    assert run("recalculate")["gain"] == 0
    assert run("clear") is None


def test_questions_and_unsafe_input(desk):
    act(desk,"local")
    before = state()
    def ask(expected=200, **q):
        return submit(desk,"challenge",dict(action="start",question=q,version=before["version"]),expected)
    for guard in challenges.PROTECTION:
        result = ask(kind="privacy",protection=guard)
        assert "projected" not in result and result["explanation"]
    for key in ("identity", "question", "send", "contact"):
        assert "private input" not in str(ask(422, kind="privacy",**{key:"private input"}))
    assert "evidence" in ask(kind="unsupported")["title"]
    assert ask(kind="change",patch=dict(key="both",skills={"Banking":"required"}))["gain"] == -1
    assert ask(kind="change",patch=dict(key="both",skills={"Kubernetes":"required"}))["gain"] == 0
    assert ask(kind="priority",key="lotus")["gain"] == -1
    assert "Banking" in ask(kind="reverse")["explanation"]
    assert "Banking" in ask(kind="bottleneck")["explanation"]
    assert "Active submission" in ask(kind="why",alias="A",key="lotus")["explanation"]
    assert ask(kind="optimize")["first"]["matched"] == 1
    assert "Engineer D" in ask(kind="critical")["explanation"]
    ask(409,kind="earlier",alias="A",date=START)
    assert state() == before


def test_earlier_deadline_hold_and_en_vi_normalized():
    rs,pool = scene()
    def ask(**q):
        return challenges.simulate(rs,pool,[challenges.Question(**q)])
    assert ask(kind="earlier",alias="C",date=START)["gain"] == 1
    assert ask(kind="change",patch=dict(key="lotus",days=-1))["gain"] == -1
    english = ds.Patch(key="mekong",start="2027-01-04",skills={"Banking":"required"})
    vietnamese = ds.Patch(key="mekong",start="2027-01-04")
    assert ds.preview(rs,pool,english) == ds.preview(rs,pool,vietnamese)
    rs[0]["proposal"] = dict(alias="B",status="accepted")
    disruption = ask(kind="unavailable",alias="B")
    assert not disruption["projected"]["assignments"] and not disruption["recovery"]


def test_secondary_preference_improvement_and_earliest_tradeoff():
    rs, pool = scene(True)
    rs[0]["preferred"] = []
    rs[1]["required"] = BASIC
    rs[1]["preferred"] = ["Banking"]
    pool[1]["skills"] = BASIC + ["Banking"]
    pool[3]["skills"] = BASIC
    x = matching.impact(rs, matching.allocate(rs, pool))
    assert x["gain"] == 0 and x["preference_gain"] == 1 and x["decisive"] == []
    rs, pool = scene()
    pool[3].update(free=True, date="2026-12-30", skills=BASIC)
    options = ds.preview(rs, pool, ds.Patch(key="mekong"))["options"]
    assert [(o["delay"], o["skill"]) for o in options] == [(7, None), (2, "Banking")]


def test_challenge_guards_expiry_and_reset(desk, monkeypatch):
    from app.scout import presentation
    s = state()
    send = dict(action="start", version=s["version"], question=dict(kind="compare", key="mekong"))
    for question in [dict(kind="change",patch=dict(key="both",skills={"Go":"invalid"})),
                     dict(kind="why",alias="B",key="lotus",send=True)]:
        submit(desk,"challenge",dict(send,question=question),422)
    for question in [dict(kind="why",key="lotus",alias="private input"),
                     dict(kind="unavailable",alias="D",protection="send")]:
        assert "private input" not in str(submit(desk,"challenge",dict(send,question=question),409))
    submit(desk,"challenge",send)
    q = submit(desk,"requirements/preview",proposal())
    view = desk.get("/scout/state").text
    for forbidden in ["Synthetic Profile", "recipient", "thread", "@", "/g/", q["review"], *s["ids"].values()]:
        assert forbidden not in view
    with monkeypatch.context() as m:
        m.setattr(presentation, "monotonic", lambda: 10**14)
        assert desk.get("/scout/state").json()["presentation"] is None
        confirm(desk,q,409)
    assert s == state()
    submit(desk,"challenge",send)
    q = submit(desk,"requirements/preview",proposal())
    act(desk,"reset")
    assert desk.get("/scout/state").json()["presentation"] is None
    confirm(desk,q,409)
    assert state()["run"] != s["run"]


def test_protected_review_cannot_be_rewritten_by_challenge(desk):
    act(desk,"local")
    draft(desk)
    approve(desk)
    before = state()
    x = submit(desk,"challenge",dict(action="start", version=before["version"],
                                    question=dict(kind="unavailable",alias="D")))
    assert x["projected"]["assignments"] == {"lotus":"B"}
    assert not x["recovery"] and "reservation" in x["explanation"]
    assert state() == before


@pytest.mark.parametrize("decision,reason", [("approve", "strong_match"), ("reject", "skills_gap")])
def test_confirm_respects_guest_decision_before_monitor_sync(desk, monkeypatch, decision, reason):
    _, link, _, path, item = issued_review(desk)
    preview = submit(desk, "requirements/preview", proposal())
    before = state()
    assert before["requests"][1]["proposal"]["status"] == "released"
    # Commit a synthetic guest decision, deferring only the post-commit sync.
    with monkeypatch.context() as m, closing(TestClient(main.app, follow_redirects=False)) as guest:
        m.setattr(main, "check", lambda: None)
        response = guest.post(path, headers={"Authorization": "Bearer " + link[3:]},
                              json=dict(item_id=item, decision=decision, reason=reason))
        assert response.status_code == 201
    assert state() == before
    confirm(desk, preview, 409)
    main.check()
    after = state()
    r = after["requests"][1]
    assert r["revision"] == before["requests"][1]["revision"]
    assert r["history"] == before["requests"][1]["history"]
    if decision == "approve":
        assert r["status"] == "Accepted" and r["proposal"]["status"] == "accepted"
        assert after["plan"]["holds"]["mekong"] == "D"
    else:
        assert r["rejected"] == {"D": reason} and r["proposal"] is None
        assert r["proposals"][-1]["status"] == "rejected"


def test_return_to_live_between_polls(desk):
    version = state()["version"]
    start = dict(action="start", version=version, question=dict(kind="minimum", key="mekong"))
    submit(desk, "challenge", start)
    act(desk, "recheck")
    updated = state()
    assert updated["version"] > version
    submit(desk, "challenge", dict(action="undo", version=version), 409)
    clear = dict(action="clear", version=version)
    assert submit(desk, "challenge", clear) is None
    assert desk.get("/scout/state").json()["presentation"] is None
    fresh = submit(desk, "challenge", dict(start, version=updated["version"]))
    submit(desk, "challenge", clear, 409)
    assert desk.get("/scout/state").json()["presentation"] == fresh
    assert state() == updated
