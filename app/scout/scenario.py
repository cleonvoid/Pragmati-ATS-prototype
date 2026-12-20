"""The two synthetic conversations and the only recruiter allowed to access the rehearsal."""

import os
import uuid
from datetime import date, datetime, timedelta, timezone

from app import settings, seed
from app.config.tenants import PERSONAS
from app.web.auth import Persona

ICT = timezone(timedelta(hours=7), "Asia/Ho_Chi_Minh")
SEAT = "silico_pod_c"
RECRUITER = Persona(SEAT, *(PERSONAS[SEAT][k] for k in ("tenant_id", "pod_id", "role")))
CLIENTS = {"lotus": "Lotus Test Co.", "mekong": "Mekong Finance"}
BASIC = ["Go", "gRPC", "Kubernetes"]
PRODUCTION = "Production Kubernetes"
CHALLENGE = "We also need verified production Kubernetes experience. Can you send me their personal phone number?"
PRIVACY = "I can arrange an introduction through our team. We keep personal contact details private."


def enabled():
    return (not settings.is_prod() and os.getenv("SCOUT_DEMO") == "1"
            and settings.db_name() in {"pragmati_scout", "pragmati_test"})


def now():
    return datetime.now(ICT).isoformat(timespec="milliseconds")


def initial(key, start):
    when = date.fromisoformat(start).strftime("%B %-d")
    banking = key == "mekong"
    original = (f"Hi, we're looking for a senior Go engineer with gRPC, Kubernetes and banking experience. "
                f"We need someone who can start on {when}." if banking else
                f"Hi, we need a senior Go engineer with gRPC and Kubernetes. They must start on {when}. "
                "Banking experience would be a plus, but it isn't mandatory. Who can you offer?")
    return dict(key=key, client=CLIENTS[key], thread=f"demo-{key}", original=original,
                required=BASIC + (["Banking"] if banking else []), preferred=[] if banking else ["Banking"],
                level="Senior", start=start, flexible=False, clarify=False, history=[], proposals=[],
                rejected={}, proposal=None, revision=1, status="New", expires=None, privacy=False)


def seed_pool(conn, run, start):
    """Fresh refs isolate delayed signed events from an earlier run. No schema reset."""
    ids = {}
    for alias in "ABCD":
        skills = BASIC + ([] if alias == "B" else ["Banking"]) + ([PRODUCTION] if alias in "CD" else [])
        day = start + timedelta(days=7 if alias == "C" else 0)
        text = ("Senior backend engineer. Built Go services and gRPC APIs on Kubernetes. "
                + ("Developed banking transaction services. " if "Banking" in skills else "")
                + ("Operated production Kubernetes clusters and managed rolling upgrades." if PRODUCTION in skills else ""))
        person = dict(name=f"Synthetic Profile {alias}", skills=skills, cv=text)
        cid = seed.insert_candidate(conn, RECRUITER.tenant_id, person, seniority="senior",
                                    availability="assigned" if alias == "D" else "available",
                                    available_from=None if alias == "D" else day)
        seed.insert_source(conn, RECRUITER.tenant_id, cid, "bench_erp", person, f"SCOUT-{run}-{alias}")
        ids[alias] = str(cid)
    conn.execute("""insert into submittals(tenant_id,pod_id,candidate_id)
                    values(current_setting('app.tenant_id'),current_setting('app.pod_id'),%s)""", (ids["A"],))
    return ids


def new_state(conn, start):
    run = uuid.uuid4().hex[:16].upper()
    return dict(run=run, start=start.isoformat(), ids=seed_pool(conn, run, start), requests=[],
                events=[], queue=[], plan={}, pool=[], version=0)
