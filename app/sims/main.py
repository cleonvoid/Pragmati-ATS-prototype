"""The simulators' own FastAPI app: the `sims` Compose service (CLAUDE.md, decided Dec 4, SPEC-02).

Same image as the ATS, `uvicorn app.sims.main:app` on port 8001. It serves only the simulator routers and connects to
Postgres as `sim_role`, so it can touch only sim_* tables. The ATS reaches it over HTTP, never through the database.
Row 03 adds the Bench ERP router here.
"""

from fastapi import FastAPI

from app.sims import peoplecore
from app.web.access_log import add_access_log

app = FastAPI(title="Pragmati simulators", version="0.1.0")
add_access_log(app)
app.include_router(peoplecore.router)


@app.get("/healthz", summary="Liveness: 200 once the sims process is up", tags=["sims"])
def healthz():
    return {"status": "ok"}
