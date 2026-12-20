"""Local-only fixture loader beside the existing signed roll-off simulator."""

from datetime import date
import re

from fastapi import Depends, FastAPI, HTTPException

from app.web.access_log import add_access_log
from app.sims.bench_erp import connect, router
from app.sims.peoplecore import require_persona
from app.scout.scenario import enabled


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
add_access_log(app)
app.include_router(router)


@app.get("/healthz")
def health():
    with connect() as conn:
        return {"ok":conn.execute("select 1").fetchone()[0] == 1}


@app.post("/sim/scout/{run}/{start}", dependencies=[Depends(require_persona)])
def register(run: str, start: date):
    if not enabled() or not re.fullmatch("[A-F0-9]{16}", run):
        raise HTTPException(404)
    with connect() as conn:
        conn.execute("""insert into sim_bench_engineers(erp_id,full_name,seniority,rolloff_date)
                        values (%s,'Synthetic Profile D','senior',%s) on conflict do nothing""",
                     (f"SCOUT-{run}-D", start))
    return {"ok": True}
