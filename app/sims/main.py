"""The simulators' own FastAPI app: the `sims` Compose service (CLAUDE.md, decided Dec 4, SPEC-02).

Same image as the ATS, `uvicorn app.sims.main:app` on port 8001. It serves only the simulator routers and connects to
Postgres as `sim_role`, so it can touch only sim_* tables. The ATS reaches it over HTTP, never through the database.
Row 03 adds the Bench ERP router (app/sims/bench_erp.py).
"""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.sims import bench_erp, boards, openrouter, peoplecore
from app.web.access_log import add_access_log

app = FastAPI(title="Pragmati simulators", version="0.1.0")
add_access_log(app)
app.include_router(peoplecore.router)
app.include_router(bench_erp.router)
app.include_router(boards.router)
app.include_router(openrouter.router)
app.include_router(openrouter.faults_router)
# The ATS's stylesheets and fonts, so a simulator page can follow the design system (Bench ERP does).
app.mount("/static", StaticFiles(directory=Path(__file__).parent.parent / "web" / "static"), name="static")


@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, exc: RequestValidationError):
    """FastAPI's default 422 echoes the input it rejected. The simulators' bodies hold a code, never a value sent."""
    fields = [str(part) for e in exc.errors() for part in e["loc"][-1:]]
    return JSONResponse({"error": "invalid_request", "fields": fields}, status_code=422)


# B-44: the bare sims host used to answer raw JSON 404. No link to /sim/openrouter/faults: Caddy blocks it from outside,
# and fault controls live in the ATS's Inspector drawer (SPEC-16 FR-16-15).
LANDING = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Pragmati simulators</title></head>
<body><h1>Pragmati simulators</h1>
<p>Stand-ins for the client systems the ATS talks to. Test data only.</p>
<ul>
  <li><a href="/sim/peoplecore">PeopleCore</a>: Carbon Bank's HR and payroll system (hand-offs, payroll lock)</li>
  <li><a href="/sim/bench-erp">Bench ERP</a>: Silico's bench and placements (roll-offs)</li>
  <li><a href="/sim/boards">Job Boards</a>: ITviec, TopDev, LinkedIn and Careers posting simulators</li>
</ul></body></html>
"""


@app.get("/", response_class=HTMLResponse, summary="Landing page: links to the simulators", tags=["sims"])
def landing():
    return LANDING


@app.get("/healthz", summary="Liveness: 200 once the sims process is up", tags=["sims"])
def healthz():
    return {"status": "ok"}
