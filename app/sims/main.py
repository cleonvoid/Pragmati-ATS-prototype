"""The simulators' own FastAPI app: the `sims` Compose service (CLAUDE.md, decided Dec 4, SPEC-02).

Same image as the ATS, `uvicorn app.sims.main:app` on port 8001. It serves only the simulator routers and connects to
Postgres as `sim_role`, so it can touch only sim_* tables. The ATS reaches it over HTTP, never through the database.
Row 03 adds the Bench ERP router (app/sims/bench_erp.py).
"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.sims import bench_erp, openrouter, peoplecore
from app.web.access_log import add_access_log

app = FastAPI(title="Pragmati simulators", version="0.1.0")
add_access_log(app)
app.include_router(peoplecore.router)
app.include_router(bench_erp.router)
app.include_router(openrouter.router)
app.include_router(openrouter.faults_router)


@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, exc: RequestValidationError):
    """FastAPI's default 422 echoes the input it rejected. The simulators' bodies hold a code, never a value sent."""
    fields = [str(part) for e in exc.errors() for part in e["loc"][-1:]]
    return JSONResponse({"error": "invalid_request", "fields": fields}, status_code=422)


@app.get("/healthz", summary="Liveness: 200 once the sims process is up", tags=["sims"])
def healthz():
    return {"status": "ok"}
