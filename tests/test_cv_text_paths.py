"""Row 08 (SPEC-08 FR-08-12, AC-08-01): CV text reaches a response only as its route's class allows.

Every route of the app and the simulators has a class:
  RAW_INTERNAL  internal views that show the raw CV today by design (Q4: unchanged)
  MASKED        the output of masking.mask() only (the guest view stub)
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
}
SIMS_CLASS = {
    ("GET", "/healthz"): NONE,
    ("GET", "/sim/bench-erp"): NONE, ("POST", "/sim/bench-erp/fail-next"): NONE,
    ("POST", "/sim/bench-erp/engineers/{erp_id}/roll-off"): NONE, ("POST", "/sim/bench-erp/api/placements"): NONE,
    ("GET", "/sim/peoplecore"): NONE, ("POST", "/sim/peoplecore/lock"): NONE, ("GET", "/sim/peoplecore/api/lock"): NONE,
    ("POST", "/sim/peoplecore/api/directory/check"): NONE, ("POST", "/sim/peoplecore/api/hires"): NONE,
    ("GET", "/openapi.json"): NONE, ("GET", "/docs"): NONE, ("GET", "/docs/oauth2-redirect"): NONE, ("GET", "/redoc"): NONE,
}
# Sample form bodies for the POST routes (a route with none fails the crawl). The status code doesn't matter, only the body.
SAMPLE_FORMS = {
    "/login": lambda p: {"persona": p},
    "/logout": lambda p: {},
    "/candidates/{candidate_id}/notes": lambda p: {"body": "crawl note"},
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
    "/sim/peoplecore/lock": lambda p: {"mode": "auto"},
    "/sim/peoplecore/api/directory/check": lambda p: {},
    "/sim/peoplecore/api/hires": lambda p: {},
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
        params[tenant] = {"candidate_id": cid, "job_id": job, "row_id": row, "hire_id": hire, "erp_id": "ERP-ENG-137"}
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
            url = _fill(path, values)
            if method == "GET":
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
            if cls == MASKED and has and any(v in body for v in PLANTED.values()):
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
            if cls == MASKED:
                r = client.get(_fill(path, planted[tenant]))
                assert r.status_code == 200 and str(escape(expected.text)) in r.text, f"{path} is not mask()'s text"


ALLOWED_CV_FILES = {
    "core/masking.py", "core/pool.py", "adapters/inbound/boards.py", "web/imports.py", "seed.py", "web/templates/candidate.html",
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
