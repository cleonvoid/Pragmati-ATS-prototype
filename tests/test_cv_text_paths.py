"""Row 08 (SPEC-08 FR-08-12, AC-08-01): CV text reaches a response only as its route's class allows.

Every route of the app and the simulators has a class:
  RAW_INTERNAL  internal views that show the raw CV today by design (Q4: unchanged)
  MASKED        the output of masking.mask() only (the guest view stub)
  MASKED_QUOTES excerpts of mask()'s output only, never a planted personal value (row 15's run page: validated quotes)
  NONE          never any CV text
A new route without a class fails test_every_route_is_classified, naming it, so rows 09 and 15 must classify theirs.
The crawl calls every route as every persona with a planted candidate whose CV holds a non-personal sentinel phrase.
"""

import html
import re
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from conftest import (COOKIE, PERSONAS, SIMS_BASE, admin_dsn, login, run_worker, seeded_hire_id, topdev_csv, upload_ok)

APP = Path(__file__).resolve().parent.parent / "app"
SENTINEL = "Sentinel phrase quartz lantern meadow"
PLANTED = {"name": "Kiều Phương Thảo", "email": "test.cvpii.crawl@example.vn", "phone": "0977000199"}
CV = f"{SENTINEL}.\nHọ tên / Name: {PLANTED['name']}\nEmail: {PLANTED['email']}\nPhone: {PLANTED['phone']}\n"

RAW, MASKED, NONE = "RAW_INTERNAL", "MASKED", "NONE"
QUOTES = "MASKED_QUOTES"
ROUTE_CLASS = {
    # the app
    ("GET", "/candidates/{candidate_id}"): RAW,  # the CV tab
    ("GET", "/imports/{job_id}"): RAW,  # review rows show raw fields, cut to 200 characters
    ("POST", "/imports/{job_id}/rows/{row_id}/fix"): RAW,  # re-renders that row
    ("POST", "/imports/{job_id}/rows/{row_id}/discard"): RAW,  # re-renders that row
    ("GET", "/candidates/{candidate_id}/blind"): MASKED,  # the guest view stub (row 08)
    ("GET", "/"): NONE, ("GET", "/healthz"): NONE, ("GET", "/login"): NONE, ("POST", "/login"): NONE,
    ("POST", "/logout"): NONE, ("GET", "/events/recent"): NONE, ("GET", "/impact"): NONE,
    ("GET", "/pool"): NONE, ("GET", "/pool/results"): NONE, ("GET", "/pool/withdrawn"): NONE,
    ("POST", "/candidates/{candidate_id}/notes"): NONE, ("POST", "/candidates/{candidate_id}/contact"): NONE,
    ("POST", "/candidates/{candidate_id}/hires"): NONE, ("GET", "/hires"): NONE,
    ("GET", "/hires/{hire_id}/status"): NONE, ("POST", "/hires/{hire_id}/confirm"): NONE,
    ("POST", "/hires/{hire_id}/retry"): NONE, ("POST", "/hires/{hire_id}/cancel"): NONE,
    ("GET", "/imports"): NONE, ("GET", "/imports/{job_id}/status"): NONE,
    ("GET", "/imports/{job_id}/rows/{row_id}/status"): NONE,
    ("POST", "/v1/candidates/import"): NONE, ("GET", "/v1/imports/{job_id}"): NONE,
    ("GET", "/v1/hires/{hire_id}"): NONE, ("POST", "/v1/erp/events"): NONE,
    ("GET", "/openapi.json"): NONE, ("GET", "/docs"): NONE, ("GET", "/docs/oauth2-redirect"): NONE, ("GET", "/redoc"): NONE,
    # row 09 (SPEC-09 FR-09-13): the guest's CV page is mask()'s text only; every other new route carries no CV text
    ("GET", "/guest/items/{item_id}"): MASKED,
    ("GET", "/g/{token}"): NONE, ("GET", "/guest"): NONE, ("POST", "/v1/shortlists/{shortlist_id}/approve"): NONE,
    ("GET", "/shortlists"): NONE, ("POST", "/shortlists"): NONE, ("GET", "/shortlists/{shortlist_id}"): NONE,
    ("POST", "/shortlists/{shortlist_id}/items"): NONE, ("POST", "/shortlists/{shortlist_id}/items/{item_id}/remove"): NONE,
    ("POST", "/shortlists/{shortlist_id}/links"): NONE, ("POST", "/shortlists/{shortlist_id}/links/{link_id}/revoke"): NONE,
    # row 10: requisitions carry no CV text
    ("GET", "/requisitions"): NONE, ("POST", "/requisitions"): NONE, ("GET", "/requisitions/{requisition_id}"): NONE,
    ("POST", "/requisitions/{requisition_id}/decisions"): NONE,
    # row 15: the run page shows validated quotes of mask(purpose="model")'s text only; the forms show no CV text
    ("GET", "/requisitions/{requisition_id}/screenings/{run_id}"): QUOTES,
    # row 21: single-candidate evidence side panel renders the same validated masked quotes only
    ("GET", "/requisitions/{requisition_id}/screenings/{run_id}/results/{candidate_id}"): QUOTES,
    ("POST", "/requisitions/{requisition_id}/criteria"): NONE,
    ("POST", "/requisitions/{requisition_id}/screenings/preview"): NONE,
    ("POST", "/requisitions/{requisition_id}/screenings"): NONE,
    # row 14: ids, counts and fixed messages only
    ("GET", "/candidates/{candidate_id}/erase"): NONE, ("POST", "/candidates/{candidate_id}/erase"): NONE,
    ("DELETE", "/v1/candidates/{candidate_id}"): NONE,
    ("POST", "/settings/ai-screening"): NONE,  # row 16: the AI switch, a bool and a fixed message
    ("GET", "/inspector/faults"): NONE, ("POST", "/inspector/faults"): NONE,  # row 16: a fault kind and a count
    ("POST", "/imports/sample/tricky"): NONE,  # row 16: the upload panel with the job's counts
    ("POST", "/requisitions/{requisition_id}/screenings/{run_id}/retry"): NONE,  # row 16: Retry failed CVs, ids only
    ("POST", "/requisitions/{requisition_id}/screenings/{run_id}/results/{candidate_id}/disagree"): NONE,  # row 17: fixed reason code only
    # row 11: interviews carry no raw CV text (panelists see only non-PII skills/seniority; guest CV stays on GET /guest/items/{item_id})
    ("GET", "/interviews"): NONE,
    ("POST", "/interviews"): NONE,
    ("GET", "/interviews/{interview_id}"): NONE,
    ("POST", "/interviews/{interview_id}/slots"): NONE,
    ("POST", "/interviews/{interview_id}/slots/{slot_id}/pick"): NONE,
    ("POST", "/interviews/{interview_id}/reschedule"): NONE,
    ("POST", "/interviews/{interview_id}/status"): NONE,
    ("POST", "/interviews/{interview_id}/scorecards"): NONE,
    ("POST", "/guest/items/{item_id}/slots/{slot_id}/pick"): NONE,
    ("POST", "/guest/items/{item_id}/reschedule"): NONE,
    ("POST", "/guest/items/{item_id}/feedback"): NONE,
    # row 12: offers carry no CV text
    ("GET", "/offers"): NONE,
    ("POST", "/offers"): NONE,
    ("GET", "/offers/{offer_id}"): NONE,
    ("POST", "/offers/{offer_id}/versions"): NONE,
    ("POST", "/offers/{offer_id}/decisions"): NONE,
    ("POST", "/offers/{offer_id}/send"): NONE,
    ("POST", "/offers/{offer_id}/accept"): NONE,
    ("POST", "/offers/{offer_id}/close"): NONE,
    # row 13: job board postings and public careers page carry no CV text
    ("POST", "/requisitions/{requisition_id}/postings"): NONE,
    ("POST", "/requisitions/{requisition_id}/postings/{posting_id}/retry"): NONE,
    ("POST", "/requisitions/{requisition_id}/close"): NONE,
    ("GET", "/careers/{tenant_id}"): NONE,
    # CHORE-hackathon: the hosted demo's sign-in form and Caddy's check, no candidate data
    ("GET", "/signin"): NONE, ("POST", "/signin"): NONE, ("GET", "/signin/check"): NONE,
}
# Crawled with a random candidate id (404), so the crawl never erases the planted candidate the later routes still read.
ERASING = {("POST", "/candidates/{candidate_id}/erase"), ("DELETE", "/v1/candidates/{candidate_id}")}
GUEST_ROUTES = {(m, p) for m, p in ROUTE_CLASS if p.startswith(("/g/", "/guest", "/v1/shortlists/"))}  # the guest cookie's
SIMS_CLASS = {
    ("GET", "/healthz"): NONE, ("GET", "/"): NONE,  # row 16 (B-44): the landing page, two links
    ("GET", "/sim/bench-erp"): NONE, ("POST", "/sim/bench-erp/fail-next"): NONE,
    ("POST", "/sim/bench-erp/engineers/{erp_id}/roll-off"): NONE, ("POST", "/sim/bench-erp/api/placements"): NONE,
    ("POST", "/sim/bench-erp/seats"): NONE, ("POST", "/sim/bench-erp/seats/{seat_id}/send"): NONE,  # row 10
    ("POST", "/sim/openrouter/api/v1/chat/completions"): NONE,  # row 15: echoes only the request it got; reads no CV column
    ("GET", "/sim/openrouter/faults"): NONE, ("POST", "/sim/openrouter/faults"): NONE,  # row 16: a kind and a count
    # row 13: job board simulators carry only requisition titles/source tags, never CV text
    ("GET", "/sim/boards"): NONE,
    ("POST", "/sim/boards/{channel}/jobs"): NONE,
    ("DELETE", "/sim/boards/{channel}/jobs/{external_id}"): NONE,
    ("GET", "/sim/boards/careers/{tenant_id}"): NONE,
    ("POST", "/sim/boards/{channel}/fail-next"): NONE,
    ("GET", "/sim/boards/{channel}/jobs/{external_id}/sample-export"): NONE,
    ("GET", "/sim/peoplecore"): NONE, ("POST", "/sim/peoplecore/lock"): NONE, ("GET", "/sim/peoplecore/api/lock"): NONE,
    ("POST", "/sim/peoplecore/api/directory/check"): NONE, ("POST", "/sim/peoplecore/api/hires"): NONE,
    ("GET", "/openapi.json"): NONE, ("GET", "/docs"): NONE, ("GET", "/docs/oauth2-redirect"): NONE, ("GET", "/redoc"): NONE,
}
# Sample form bodies for the POST routes (a route with none fails the crawl). The status code doesn't matter, only the body.
SAMPLE_FORMS = {
    "/login": lambda p: {"persona": p},
    "/logout": lambda p: {},
    "/signin": lambda p: {},  # 404 here: the crawl runs without SITE_LOGIN_HASH
    "/candidates/{candidate_id}/notes": lambda p: {"body": "crawl note"},
    "/candidates/{candidate_id}/erase": lambda p: {},
    "/candidates/{candidate_id}/contact": lambda p: {},
    "/candidates/{candidate_id}/hires": lambda p: {"national_id": "001299000199", "branch_code": "CB-HN-01", "start_date": "2027-01-04"},
    "/hires/{hire_id}/confirm": lambda p: {"national_id": "001299000198", "branch_code": "CB-HN-01", "start_date": "2027-01-04"},
    "/hires/{hire_id}/retry": lambda p: {},
    "/hires/{hire_id}/cancel": lambda p: {},
    "/imports/{job_id}/rows/{row_id}/fix": lambda p: {"full_name": "Crawl Fix", "email": "test.cvpii.fix@example.vn"},
    "/imports/{job_id}/rows/{row_id}/discard": lambda p: {},
    "/v1/erp/events": lambda p: {},
    "/sim/bench-erp/fail-next": lambda p: {"mode": "off"},
    "/sim/bench-erp/engineers/{erp_id}/roll-off": lambda p: {},
    "/sim/bench-erp/api/placements": lambda p: {},
    "/sim/bench-erp/seats": lambda p: {},
    "/sim/bench-erp/seats/{seat_id}/send": lambda p: {},
    "/sim/openrouter/api/v1/chat/completions": lambda p: {},  # row 15: an empty body; the fake answers with no criteria
    "/sim/openrouter/faults": lambda p: {},  # row 16: a form, not JSON: 422, the plan is not changed
    "/settings/ai-screening": lambda p: {"enabled": "1"},  # row 16: on while on: no change, no event
    "/inspector/faults": lambda p: {"kind": "none"},  # row 16: clear (404 here: the crawl runs without DEMO_INSPECTOR)
    "/imports/sample/tricky": lambda p: {},  # row 16: 404 here too
    "/requisitions/{requisition_id}/screenings/{run_id}/retry": lambda p: {},  # row 16: no form fields
    "/requisitions/{requisition_id}/screenings/{run_id}/results/{candidate_id}/disagree": lambda p: {"reason": "other"},  # row 17
    "/sim/peoplecore/lock": lambda p: {"mode": "auto"},
    "/sim/peoplecore/api/directory/check": lambda p: {},
    "/sim/peoplecore/api/hires": lambda p: {},
    "/v1/shortlists/{shortlist_id}/approve": lambda p: {"item_id": str(uuid.uuid4()), "decision": "approve", "reason": "no_reason"},
    "/requisitions": lambda p: {"title": "Crawl requisition", "headcount": "1", "branch_code": "CB-HN-01"},
    "/requisitions/{requisition_id}/decisions": lambda p: {"decision": "approve"},
    "/requisitions/{requisition_id}/criteria": lambda p: {"lines": ["Crawl criterion"]},
    "/requisitions/{requisition_id}/screenings/preview": lambda p: {"skill": ""},
    "/requisitions/{requisition_id}/screenings": lambda p: {"skill": "", "confirm": "1"},
    "/shortlists": lambda p: {"title": "Crawl shortlist"},
    "/shortlists/{shortlist_id}/items": lambda p: {"candidate_id": str(uuid.uuid4())},
    "/shortlists/{shortlist_id}/items/{item_id}/remove": lambda p: {},
    "/shortlists/{shortlist_id}/links": lambda p: {"reviewer_label": "Crawl reviewer", "lifetime": "24h"},
    "/shortlists/{shortlist_id}/links/{link_id}/revoke": lambda p: {},
    "/interviews": lambda p: {"candidate_id": str(uuid.uuid4()), "title": "Crawl interview"},
    "/interviews/{interview_id}/slots": lambda p: {"starts_at": "2026-12-20T09:00", "ends_at": "2026-12-20T10:00", "timezone": "Asia/Ho_Chi_Minh"},
    "/interviews/{interview_id}/slots/{slot_id}/pick": lambda p: {},
    "/interviews/{interview_id}/reschedule": lambda p: {"reason_code": "other"},
    "/interviews/{interview_id}/status": lambda p: {"status": "cancelled", "reason_code": "other"},
    "/interviews/{interview_id}/scorecards": lambda p: {"role_fit": "4", "problem_solving": "4", "communication": "4", "recommendation": "yes"},
    "/guest/items/{item_id}/slots/{slot_id}/pick": lambda p: {"tz": "America/New_York"},
    "/guest/items/{item_id}/reschedule": lambda p: {"tz": "America/New_York"},
    "/guest/items/{item_id}/feedback": lambda p: {"role_fit": "4", "problem_solving": "4", "communication": "4", "recommendation": "yes"},
    "/offers": lambda p: {"candidate_id": str(uuid.uuid4()), "template_code": "cb_g6_engineer", "base_salary": "45000000", "start_date": "2027-02-01"},
    "/offers/{offer_id}/versions": lambda p: {"base_salary": "50000000", "start_date": "2027-02-01", "change_reason": "candidate_counter"},
    "/offers/{offer_id}/decisions": lambda p: {"decision": "approve"},
    "/offers/{offer_id}/send": lambda p: {},
    "/offers/{offer_id}/accept": lambda p: {"national_id": "001299000199"},
    "/offers/{offer_id}/close": lambda p: {"status": "withdrawn"},
    # row 13: job board postings and simulators
    "/requisitions/{requisition_id}/postings": lambda p: {"channels": ["careers"]},
    "/requisitions/{requisition_id}/postings/{posting_id}/retry": lambda p: {},
    "/requisitions/{requisition_id}/close": lambda p: {},
    "/sim/boards/{channel}/jobs": lambda p: {},
    "/sim/boards/{channel}/fail-next": lambda p: {"count": "0", "status_code": "503"},
}


def _flat(routes):
    """Every route, with included routers opened up (FastAPI 0.165 wraps each include_router in an _IncludedRouter whose
    original_router holds the routes, paths already prefixed; no include_router here adds a prefix of its own)."""
    for r in routes:
        inner = getattr(r, "original_router", None)
        if inner is not None:
            yield from _flat(inner.routes)
        else:
            yield r


def _routes(app) -> set[tuple[str, str]]:
    found = {(m, r.path) for r in _flat(app.routes) if getattr(r, "methods", None) for m in r.methods if m != "HEAD"}
    in_schema = {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops}
    assert in_schema <= found, f"the route walk missed {sorted(in_schema - found)}"  # a cross-check on _flat itself
    return found


# The route walk must find these, so an unwrap that silently finds nothing can't pass (Hoang, C-08-002): the CV tab,
# the import review rows, every htmx partial the templates call today, and FastAPI's include_in_schema=False routes.
PINNED_APP_ROUTES = {
    ("GET", "/candidates/{candidate_id}"),  # the CV tab
    ("GET", "/imports/{job_id}"), ("POST", "/imports/{job_id}/rows/{row_id}/fix"),  # the review rows
    ("POST", "/imports/{job_id}/rows/{row_id}/discard"), ("GET", "/imports/{job_id}/rows/{row_id}/status"),
    ("GET", "/events/recent"), ("GET", "/pool/results"), ("GET", "/imports/{job_id}/status"),  # htmx partials
    ("GET", "/hires/{hire_id}/status"), ("POST", "/hires/{hire_id}/confirm"), ("POST", "/hires/{hire_id}/retry"),
    ("POST", "/hires/{hire_id}/cancel"), ("POST", "/candidates/{candidate_id}/hires"), ("POST", "/v1/candidates/import"),
    ("GET", "/openapi.json"), ("GET", "/docs"), ("GET", "/docs/oauth2-redirect"), ("GET", "/redoc"),  # not in the schema
}
PINNED_APP_COUNT, PINNED_SIMS_COUNT = 33, 14  # routes found on Dec 7, before row 08's blind route


def test_route_walk_finds_pinned_routes():
    from app.main import app
    from app.sims.main import app as sims_app

    found, sims_found = _routes(app), _routes(sims_app)
    assert PINNED_APP_ROUTES <= found, f"the route walk missed {sorted(PINNED_APP_ROUTES - found)}"
    assert len(found) >= PINNED_APP_COUNT, f"the route walk found {len(found)} app routes, fewer than {PINNED_APP_COUNT}"
    assert len(sims_found) >= PINNED_SIMS_COUNT, f"found {len(sims_found)} sims routes, fewer than {PINNED_SIMS_COUNT}"


def test_every_route_is_classified():
    from app.main import app
    from app.sims.main import app as sims_app

    assert _routes(app) == set(ROUTE_CLASS), (
        f"unclassified app routes: {sorted(_routes(app) - set(ROUTE_CLASS))}; "
        f"classified but missing: {sorted(set(ROUTE_CLASS) - _routes(app))}"
    )
    assert _routes(sims_app) == set(SIMS_CLASS), (
        f"unclassified sims routes: {sorted(_routes(sims_app) - set(SIMS_CLASS))}; "
        f"classified but missing: {sorted(set(SIMS_CLASS) - _routes(sims_app))}"
    )
    mounts = {r.path for r in _flat(app.routes) if not getattr(r, "methods", None)}
    assert mounts == {"/static"}, f"a mount serves files: {mounts}"


@pytest.fixture
def planted(fresh_db, client, sims_server, ats_server):
    """In each tenant: a candidate whose CV holds the sentinel and planted contacts, and a needs-review row with the same CV
    in its raw fields. Returns path parameters per tenant."""
    params = {}
    for tenant, persona in (("carbon_bank", "cb_recruiter"), ("silico", "silico_pod_a")):
        login(client, persona)
        people = [{**PLANTED, "email": f"{tenant}.{PLANTED['email']}"}, {"name": "", "email": "", "phone": ""}]
        content = topdev_csv(people).replace(b"CV text (test data)", CV.encode("utf-8").replace(b"\n", b" | "))
        job = upload_ok(client, "topdev", content, f"crawl_{tenant}.csv")
        run_worker()
        with psycopg.connect(admin_dsn(), autocommit=True) as admin:
            cid = admin.execute("select id::text from candidates where email_norm = %s", (people[0]["email"],)).fetchone()[0]
            row = admin.execute(
                "select id::text from import_rows where job_id = %s and status = 'needs_review'", (job,)
            ).fetchone()[0]
            hire = seeded_hire_id(admin, "valid") if tenant == "carbon_bank" else str(uuid.uuid4())
        # Row 09's path parameters: ids no one owns and a token that isn't one, so the persona crawl gets 401/404 there; the
        # guest crawl (below) builds a real link.
        params[tenant] = {"candidate_id": cid, "job_id": job, "row_id": row, "hire_id": hire, "erp_id": "ERP-ENG-137", "seat_id": "ERP-SEAT-0001",
                          "requisition_id": str(uuid.uuid4()), "offer_id": str(uuid.uuid4()), "run_id": str(uuid.uuid4()), "shortlist_id": str(uuid.uuid4()), "item_id": str(uuid.uuid4()), "link_id": str(uuid.uuid4()),
                          "interview_id": str(uuid.uuid4()), "slot_id": str(uuid.uuid4()),
                          "posting_id": str(uuid.uuid4()), "tenant_id": tenant, "channel": "topdev", "external_id": str(uuid.uuid4()),
                          "token": "not-a-guest-token"}
    return params


def _fill(path: str, values: dict) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: values[m.group(1)], path)


def test_responses_carry_cv_text_only_as_classified(planted, client):
    seen_raw_sentinel = False
    problems = []
    for persona, (tenant, _, _) in PERSONAS.items():
        values = planted[tenant]
        for (method, path), cls in [*ROUTE_CLASS.items(), *SIMS_CLASS.items()]:
            if path == "/logout":
                continue  # called last, below
            login(client, persona)
            is_sim = (method, path) in SIMS_CLASS and (method, path) not in ROUTE_CLASS or path.startswith("/sim/")
            url = _fill(path, {**values, "candidate_id": str(uuid.uuid4())} if (method, path) in ERASING else values)
            if method == "DELETE":
                r = (httpx.delete(SIMS_BASE + url, cookies={COOKIE: client.cookies.get(COOKIE)}) if is_sim
                     else client.delete(url))
            elif method == "GET":
                r = (httpx.get(SIMS_BASE + url, cookies={COOKIE: client.cookies.get(COOKIE)}) if is_sim
                     else client.get(url, follow_redirects=False))
            else:
                assert path in SAMPLE_FORMS or path == "/v1/candidates/import", f"no sample body for POST {path}"
                if path == "/v1/candidates/import":
                    r = client.post(url, data={"board": "topdev"}, headers={"Idempotency-Key": str(uuid.uuid4())},
                                    files={"file": ("x.csv", topdev_csv([]), "text/csv")})
                elif is_sim:
                    r = httpx.post(SIMS_BASE + url, data=SAMPLE_FORMS[path](persona), cookies={COOKIE: client.cookies.get(COOKIE)})
                else:
                    r = client.post(url, data=SAMPLE_FORMS[path](persona), follow_redirects=False)
            body = r.text
            has = SENTINEL in body or html.escape(SENTINEL) in body
            if r.status_code >= 500:
                problems.append(f"{persona} {method} {path}: {r.status_code}")
            if cls == NONE and has:
                problems.append(f"{persona} {method} {path}: CV text in a NONE route")
            if cls in (MASKED, QUOTES) and any(v in body for v in PLANTED.values()):
                problems.append(f"{persona} {method} {path}: a MASKED route returned a planted value")
            seen_raw_sentinel |= cls == RAW and has
    login(client, "cb_recruiter")
    assert SENTINEL not in client.post("/logout", follow_redirects=False).text
    assert seen_raw_sentinel, "the planted CV never showed in a RAW_INTERNAL route, so the crawl proves nothing"
    assert problems == [], problems


def test_masked_routes_return_mask_output(planted, client):
    from markupsafe import escape

    from app.config.tenants import masking_profile
    from app.core import masking
    from app.db.session import tenant_tx
    from app.web.auth import Persona

    for persona, tenant in (("cb_recruiter", "carbon_bank"), ("silico_pod_a", "silico")):
        login(client, persona)
        cid = planted[tenant]["candidate_id"]
        tenant_id, pod_id, role = PERSONAS[persona]
        with tenant_tx(Persona(key=persona, tenant_id=tenant_id, pod_id=pod_id, role=role)) as conn:
            expected = masking.mask(conn, cid, purpose="preview", profile=masking_profile(tenant))
        assert isinstance(expected, masking.Masked)
        for (method, path), cls in ROUTE_CLASS.items():
            if cls == MASKED and (method, path) not in GUEST_ROUTES:  # the guest's MASKED route: test_guest_crawl
                r = client.get(_fill(path, planted[tenant]))
                assert r.status_code == 200 and str(escape(expected.text)) in r.text, f"{path} is not mask()'s text"


def test_guest_crawl_finds_no_raw_cv_text(planted, client):
    """Row 09 (FR-09-13, AC-09-14): the planted candidate on a shortlist, a real guest link opened in a cookie-only client.
    Every guest route: NONE routes carry no CV text; the MASKED route carries mask(purpose="guest")'s text and no planted
    value. Then the same guest cookie on every internal route: 401, nothing from the CV."""
    from markupsafe import escape

    from app.config.tenants import masking_profile
    from app.core import masking
    from app.core import shortlists
    from app.db.session import guest_tx
    from conftest import guest_client, make_link, make_shortlist

    problems = []
    for tenant, pod in (("carbon_bank", "cb-ta"), ("silico", "pod-a")):
        cid = planted[tenant]["candidate_id"]
        with psycopg.connect(admin_dsn(), autocommit=True) as admin:
            link = make_link(admin, make_shortlist(admin, tenant, pod, [cid]))
        with guest_tx(tenant, link["link_id"]) as conn:
            assert shortlists.check_link(conn, link["sha256"]) == "ok"  # sets the pod from the link row
            expected = masking.mask(conn, cid, purpose="guest", profile=masking_profile(tenant))
        assert isinstance(expected, masking.Masked)
        from app.web.guest_auth import ref
        values = {**planted[tenant], "shortlist_id": ref(link["link_id"], link["shortlist_id"]),
                  "item_id": ref(link["link_id"], link["item_ids"][0]),
                  "link_id": link["link_id"], "token": link["token"]}
        g = guest_client(link["token"])
        try:
            for (method, path), cls in ROUTE_CLASS.items():
                if path in ("/logout", "/login", "/g/{token}"):  # /login would give this client a persona cookie
                    continue
                url = _fill(path, values)
                r = (g.get(url, follow_redirects=False) if method == "GET"
                     else g.post(url, data=SAMPLE_FORMS.get(path, lambda p: {})(None), follow_redirects=False))
                body = r.text
                has = SENTINEL in body or html.escape(SENTINEL) in body
                if r.status_code >= 500:
                    problems.append(f"{tenant} {method} {path}: {r.status_code}")
                if cls != MASKED and has:  # a RAW_INTERNAL route too: a guest cookie never reaches raw text
                    problems.append(f"{tenant} {method} {path}: CV text with a guest cookie")
                if cls == NONE and has:
                    problems.append(f"{tenant} {method} {path}: CV text on a NONE route")
                if cls == MASKED and (method, path) in GUEST_ROUTES:
                    if r.status_code != 200 or str(escape(expected.text)) not in body:
                        problems.append(f"{tenant} {path}: not mask()'s text ({r.status_code})")
                    if any(v in body for v in PLANTED.values()):
                        problems.append(f"{tenant} {path}: a planted value on the guest page")
        finally:
            g.__exit__(None, None, None)
    assert problems == [], problems


ALLOWED_CV_FILES = {
    "core/masking.py", "core/pool.py", "adapters/inbound/boards.py", "web/imports.py", "seed.py", "web/templates/candidate.html",
    "core/screening.py",  # row 15: octet_length(cv_text) only, for the confirm step's estimate (SPEC-15 FR-15-03)
    "core/erasure.py",  # row 14: writes cv_text = '' and names the raw key to null; never reads the text (FR-14-03/04)
    "sims/boards.py",  # row 13: writes fake sample board export column headers ('cv_text'/'Summary'); never reads any CV
}
CV_READ = re.compile(r"cv_text|[\"']Summary[\"']|\[[\"']cv[\"']\]|get\([\"']cv[\"']")


def test_cv_text_read_only_in_allowlisted_files():
    hits = {str(p.relative_to(APP)) for p in APP.rglob("*") if p.suffix in (".py", ".html")
            and CV_READ.search(p.read_text(encoding="utf-8"))}
    assert hits <= ALLOWED_CV_FILES, f"CV text read outside the allowlist: {sorted(hits - ALLOWED_CV_FILES)}"


def test_only_masking_calls_private_rules():
    private = re.compile(r"\b(_mask_text|_known_values|_strip_boilerplate)\b")
    hits = [str(p.relative_to(APP)) for p in APP.rglob("*.py")
            if p.name != "masking.py" and private.search(p.read_text(encoding="utf-8"))]
    assert hits == [], f"private masking rules used outside masking.py: {hits}"
