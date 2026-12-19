"""SPEC-14 AC-14-13 (FR-14-16): "Silico · Delivery lead", a persona with no pod.

The contract these tests pin for C-14-006:
- Persona `silico_delivery_lead` in `app/config/tenants.py` (tenant silico, pod_id "", role delivery_lead).
- Every route that writes, except the ones in NOT_POD_ACTIONS, is a pod action: for a pod-less persona it answers 403
  with "Pick a pod persona for this." before any query, and nothing is written. T-7: the list comes from the app's
  route table, so a new pod action without the guard fails here.
- Its connection sees the tenant's pool and zero rows of every pod-scoped table.
- Its candidate page says "in process with N pods" (never "your pod" or "other pod") and offers no pod action.
- Its events carry no pod_id property and an empty pod in tenant_context.
"""

import re
import uuid

import psycopg
import pytest

from conftest import admin_dsn, app_dsn, login, search, set_persona

LEAD = "silico_delivery_lead"
MESSAGE = "Pick a pod persona for this."
NOT_POD_ACTIONS = {  # writes a pod-less persona may reach (or that aren't persona routes at all)
    ("POST", "/login"), ("POST", "/logout"),
    ("POST", "/v1/erp/events"),  # signed Bench ERP events, no persona
    ("POST", "/v1/shortlists/{shortlist_id}/approve"),  # guest token only
    ("POST", "/guest/items/{item_id}/slots/{slot_id}/pick"),  # row 11: guest token only
    ("POST", "/guest/items/{item_id}/reschedule"),            # row 11: guest token only
    ("POST", "/guest/items/{item_id}/feedback"),              # row 11: guest token only
    ("DELETE", "/v1/candidates/{candidate_id}"), ("POST", "/candidates/{candidate_id}/erase"),  # row 14: erasure
    ("POST", "/signin"),  # the hosted demo's password form, before any persona
    ("POST", "/settings/ai-screening"),  # row 16: the AI switch is tenant-wide; the delivery lead is Silico's switch role
    ("POST", "/inspector/faults"),  # row 16: the sims fault plan is global (Inspector drawer)
}
POD_TABLES = ["pod_notes", "submittal_acknowledgements", "screening_advances", "shortlists", "shortlist_items", "guest_links", "shortlist_decisions", "hires",
              "requisitions", "requisition_decisions", "job_postings", "screening_runs", "screening_results",
              "screening_disagreements", "import_row_status",
              "interviews", "interview_panelists", "interview_slots", "panelist_bookings",
              "interview_scorecards", "interview_client_feedback",
              "offers", "offer_versions", "offer_decisions"]


def write_routes() -> list[tuple[str, str]]:
    from app.main import app

    def flat(routes):
        for r in routes:
            inner = getattr(r, "original_router", None)
            if inner is not None:
                yield from flat(inner.routes)
            elif getattr(r, "methods", None):
                yield r

    return sorted({(m, r.path) for r in flat(app.routes) for m in r.methods if m in {"POST", "PUT", "PATCH", "DELETE"}})


def pod_actions() -> list[tuple[str, str]]:
    return [route for route in write_routes() if route not in NOT_POD_ACTIONS]


def table_counts(admin) -> dict[str, int]:
    tables = POD_TABLES + ["submittals", "candidates", "candidate_sources", "import_jobs", "import_rows", "outbox",
                           "events"]
    return {t: admin.execute(f"select count(*) from {t}").fetchone()[0] for t in tables}


def test_the_persona_exists_and_logs_in(seeded_db, client):
    from app.config.tenants import PERSONAS as ISSUED

    assert {k: ISSUED[LEAD][k] for k in ("tenant_id", "pod_id", "role")} == \
        {"tenant_id": "silico", "pod_id": "", "role": "delivery_lead"}
    assert ISSUED[LEAD]["label"] == "Silico · Delivery lead"
    r = login(client, LEAD)
    assert r.status_code in (302, 303) and client.cookies.get("pragmati_session")


def test_the_route_walk_finds_the_pod_actions(seeded_db):
    found = set(pod_actions())
    assert {("POST", "/candidates/{candidate_id}/notes"), ("POST", "/shortlists"), ("POST", "/v1/candidates/import"),
            ("POST", "/requisitions/{requisition_id}/screenings")} <= found, found
    assert len(found) >= 19


@pytest.mark.parametrize("route", pod_actions(), ids=lambda r: f"{r[0]} {r[1]}")
def test_every_pod_action_is_refused_with_nothing_written(seeded_db, client, admin_conn, route):
    method, path = route
    concrete = re.sub(r"\{[a-z_]+\}", lambda _: str(uuid.uuid4()), path)
    before = table_counts(admin_conn)
    login(client, LEAD)
    r = client.request(method, concrete, data={"note": "x"}, headers={"Idempotency-Key": str(uuid.uuid4())},
                       follow_redirects=False)
    assert r.status_code == 403, (route, r.status_code, r.text[:200])
    assert MESSAGE in r.text
    after = table_counts(admin_conn)
    assert after == before, {t: (before[t], after[t]) for t in before if before[t] != after[t]}


def test_its_connection_sees_the_pool_and_no_pod_rows(seeded_db):
    with psycopg.connect(app_dsn()) as conn:
        set_persona(conn, "silico", "", "delivery_lead")
        assert conn.execute("select count(*) from candidates").fetchone()[0] > 0
        for table in POD_TABLES:
            assert conn.execute(f"select count(*) from {table}").fetchone()[0] == 0, table


def test_pool_and_candidate_page_never_name_a_pod(fresh_db, client, admin_conn):
    cid = str(admin_conn.execute(
        "select candidate_id from submittals where tenant_id = 'silico' and status = 'active' "
        "group by candidate_id order by count(*) desc limit 1").fetchone()[0])
    login(client, LEAD)
    assert client.get("/pool").status_code == 200
    assert search(client), "the Delivery lead sees the Silico pool"
    page = client.get(f"/candidates/{cid}")
    assert page.status_code == 200
    text = page.text.lower()
    assert re.search(r"in process with \d+ pods?\b", text), "a pod-less persona reads 'in process with N pods'"
    assert "your pod" not in text and "other pod" not in text
    for pod in ("pod-a", "pod-b", "pod-c"):
        assert pod not in text
    for action in ("add-to-shortlist", "log-contact", "record-placement", "add-note"):
        assert f'data-action="{action}"' not in page.text
    assert "data-erase-button" not in page.text, "Bench ERP engineers can't be erased, so no button"


def test_its_events_carry_no_pod(fresh_db, client, admin_conn):
    first = admin_conn.execute("select coalesce(max(id), 0) from events").fetchone()[0]
    login(client, LEAD)
    search(client, skill="React")
    rows = admin_conn.execute("select tenant_context, properties from events where id > %s", (first,)).fetchall()
    assert rows, "the pool search emits an event"
    for context, props in rows:
        assert "pod_id" not in props
        assert context.get("pod_id", "") in ("", None)
        assert context.get("role") == "delivery_lead"
