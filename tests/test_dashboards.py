"""SPEC-14 AC-14-09 and the dashboard part of AC-14-13: live pipeline and pool tiles on /impact (FR-14-13, 14).

The contract these tests pin for C-14-008:
- `/impact` has a section `data-dashboard` whose element polls `hx-get="/impact/pipeline"` with
  `hx-trigger="every 10s"`; `GET /impact/pipeline` returns that section alone.
- Each tile: `data-tile="<key>" data-value="<n>"`. Keys: `pool_size`, `availability:<value>` (Silico), `active_submittals`,
  `open_shortlists` (shortlists with an item not removed), `requisitions:<status>`, `hires:<status>`,
  `screening_runs_7d`; tenant-wide personas (hr_exec, delivery_lead) also `erasures_30d`, `retention_due_30d`.
  A status with no rows may be left out (it counts 0).
- Tenant-wide personas: every figure for the tenant. Recruiters: every figure for their own pod, except `pool_size`
  and `availability:*` (the tenant pool they can read).
- `dashboard_counts()` (security definer): rows (tile text, n bigint) for an erasure role of the session's tenant;
  no rows for anyone else.
Every expected figure here is computed with its own SQL as the DB admin (FR-14-14), never by calling the app's code.
"""

import re

import psycopg
import pytest

from conftest import (FIXTURES, PERSONAS, admin_dsn, app_dsn, login, make_shortlist, open_requisition, run_worker,
                      set_persona, upload_ok)

PERSONAS = {**PERSONAS, "silico_delivery_lead": ("silico", "", "delivery_lead")}  # local: conftest gains it with C-14-006
TILE = re.compile(r'data-tile="([^"]+)"[^>]*data-value="(\d+)"')
TENANT_WIDE = {"cb_hr_exec", "silico_delivery_lead"}
L9_ROLES = {"hr_exec"}


def tiles(client, persona: str) -> dict[str, int]:
    login(client, persona)
    page = client.get("/impact")
    assert page.status_code == 200
    assert "data-dashboard" in page.text, "the Pipeline and pool section is missing"
    fragment = client.get("/impact/pipeline")
    assert fragment.status_code == 200
    return {k: int(v) for k, v in TILE.findall(fragment.text)}


def expected(admin, persona: str) -> dict[str, int]:
    tenant, pod, role = PERSONAS[persona]
    wide = persona in TENANT_WIDE
    scope = {"t": tenant, "p": pod, "wide": wide, "l9": role in L9_ROLES}
    one = lambda q: admin.execute(q, scope).fetchone()[0]  # noqa: E731
    pod_filter = "(%(wide)s or pod_id = %(p)s)"
    readable = "tenant_id = %(t)s and erased_at is null and (%(l9)s or confidentiality_tier <> 'exec_band_L9')"
    out = {
        "pool_size": one(f"select count(*) from candidates where {readable}"),
        "active_submittals": one(f"select count(*) from submittals s join candidates c on c.id = s.candidate_id "
                                 f"where s.tenant_id = %(t)s and s.status = 'active' and c.erased_at is null "
                                 f"and (%(wide)s or s.pod_id = %(p)s)"),
        "open_shortlists": one(f"select count(*) from shortlists sl where tenant_id = %(t)s and {pod_filter} "
                               f"and exists (select 1 from shortlist_items i where i.shortlist_id = sl.id "
                               f"and i.removed_at is null)"),
        "screening_runs_7d": one(f"select count(*) from screening_runs where tenant_id = %(t)s and {pod_filter} "
                                 f"and created_at > now() - interval '7 days'"),
    }
    for table, prefix in (("requisitions", "requisitions"), ("hires", "hires")):
        for status, n in admin.execute(f"select status, count(*) from {table} where tenant_id = %(t)s "
                                       f"and {pod_filter} group by status", scope):
            out[f"{prefix}:{status}"] = n
    if tenant == "silico":
        for value, n in admin.execute(f"select coalesce(availability, 'none'), count(*) from candidates "
                                      f"where {readable} group by 1", scope):
            out[f"availability:{value}"] = n
    if wide:
        out["erasures_30d"] = one("select count(*) from events where tenant_id = %(t)s "
                                  "and event_name = 'candidate_erased' and ts > now() - interval '30 days'")
        out["retention_due_30d"] = one(
            """select count(*) from candidates c where c.tenant_id = %(t)s and c.erased_at is null
                 and greatest(c.created_at, c.updated_at,
                      (select max(seen_at) from candidate_sources where candidate_id = c.id),
                      (select max(created_at) from pod_notes where candidate_id = c.id),
                      (select max(greatest(created_at, contacted_at, updated_at)) from submittals where candidate_id = c.id),
                      (select max(added_at) from shortlist_items where candidate_id = c.id),
                      (select max(updated_at) from screening_results where candidate_id = c.id),
                      (select max(updated_at) from hires where candidate_id = c.id))
                     + case when c.consent_at is null then interval '365 days' else interval '730 days' end
                   <= now() + interval '30 days'""")
    return out


def compare(got: dict[str, int], want: dict[str, int]) -> None:
    for key in set(got) | set(want):
        assert got.get(key, 0) == want.get(key, 0), f"tile {key}: page {got.get(key)}, SQL {want.get(key)}"
    assert {"pool_size", "active_submittals", "open_shortlists", "screening_runs_7d"} <= set(got)


def activity(client, admin) -> None:
    """Imports, a shortlist, a requisition, a hire and an erasure, so every tile has something to count."""
    login(client, "silico_pod_a")
    upload_ok(client, "topdev", (FIXTURES / "silico_topdev_demo.csv").read_bytes(), "silico_topdev_demo.csv")
    run_worker()
    alpha, beta = [str(c) for (c,) in admin.execute(
        "select candidate_id from import_rows r join import_jobs j on j.id = r.job_id "
        "where j.file_name = 'silico_topdev_demo.csv' order by r.row_no")]
    make_shortlist(admin, "silico", "pod-b", [beta])
    open_requisition(admin, "silico", "pod-a")
    admin.execute("insert into hires (tenant_id, candidate_id, pod_id, start_date, status) "
                  "values ('silico', %s, 'pod-a', '2027-01-04', 'accepted')", (beta,))
    login(client, "silico_delivery_lead")
    assert client.delete(f"/v1/candidates/{alpha}").status_code == 200


@pytest.mark.parametrize("persona", ["cb_hr_exec", "cb_recruiter", "silico_delivery_lead", "silico_pod_a",
                                     "silico_pod_b"])
def test_every_tile_matches_its_own_sql(fresh_db, client, admin_conn, persona):
    activity(client, admin_conn)
    got = tiles(client, persona)
    compare(got, expected(admin_conn, persona))
    if persona not in TENANT_WIDE:
        assert "erasures_30d" not in got and "retention_due_30d" not in got


def test_a_silico_recruiter_never_sees_another_pod(fresh_db, client, admin_conn):
    activity(client, admin_conn)
    login(client, "silico_pod_a")
    text = client.get("/impact/pipeline").text.lower()  # the section only: the header's persona picker names every pod
    for other in ("pod-b", "pod-c", "pod b", "pod c"):
        assert other not in text, f"the dashboard names {other}"


def test_the_section_refreshes_every_10_seconds(seeded_db, client):
    login(client, "cb_hr_exec")
    page = client.get("/impact").text
    section = page[page.index("data-dashboard") - 400: page.index("data-dashboard") + 400]
    assert 'hx-get="/impact/pipeline"' in section and 'hx-trigger="every 10s"' in section


@pytest.mark.parametrize("persona,rows", [("cb_hr_exec", True), ("silico_delivery_lead", True),
                                          ("cb_recruiter", False), ("silico_pod_a", False)])
def test_dashboard_counts_only_for_erasure_roles(seeded_db, persona, rows):
    tenant, pod, role = PERSONAS[persona]
    with psycopg.connect(app_dsn()) as conn:
        set_persona(conn, tenant, pod, role)
        got = conn.execute("select tile, n from dashboard_counts()").fetchall()
    assert bool(got) is rows, got
    assert all(":" not in tile or not tile.split(":", 1)[1].startswith("pod-") for tile, _ in got), "no per-pod rows"


def test_dashboard_counts_is_not_executable_by_other_roles(seeded_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        grantees = {g for (g,) in conn.execute(
            "select grantee from information_schema.routine_privileges where routine_name = 'dashboard_counts' "
            "and privilege_type = 'EXECUTE' and grantee <> 'pragmati_owner'")}
        definer = conn.execute("select prosecdef, proconfig from pg_proc where proname = 'dashboard_counts'").fetchone()
    assert grantees == {"pragmati_app"}
    assert definer and definer[0] is True and any(c.startswith("search_path=") for c in (definer[1] or []))
