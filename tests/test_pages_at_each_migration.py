"""Every page proofs 01–09 open answers 200, with the database at the migration ceiling docker-compose.yml sets (if it
sets one) and with every migration. A page that reads a table a later migration adds would 500 on the demo DB until that
feature's PROOF; C-10-005's simulator page did (Hoang, C-10-005 approval).

Each case builds a scratch database as `init` does (seed.run() with MIGRATIONS_MAX), starts the app and the sims as
real processes against it, and walks the pages as the personas the proofs use. pragmati_test and the demo DB are not
touched; the scratch database is dropped before and after.

Name keywords for `pytest -k`: pages_at_each_migration.
"""

import re
from pathlib import Path

import httpx
import psycopg
import pytest

from conftest import COOKIE, _start_server, make_link, make_shortlist, run_worker, standard_candidates, topdev_csv

APP_PORT, SIMS_PORT = 8102, 8103
APP, SIMS = f"http://127.0.0.1:{APP_PORT}", f"http://127.0.0.1:{SIMS_PORT}"


def drop(db: str) -> None:
    from app import settings

    with psycopg.connect(settings.admin_dsn("postgres"), autocommit=True) as conn:
        conn.execute(f'drop database if exists "{db}" with (force)')


def cookie(persona: str) -> dict:
    from app.web.auth import issue_token

    return {COOKIE: issue_token(persona)}


def compose_ceiling() -> str | None:
    """MIGRATIONS_MAX as docker-compose.yml sets it for the demo services (a commented-out line doesn't count), or None."""
    found = re.search(r'^\s*MIGRATIONS_MAX:\s*"?(\d+)"?\s*(?:#.*)?$', (Path(__file__).parent.parent / "docker-compose.yml").read_text(),
                      re.MULTILINE)
    return found.group(1) if found else None


# Every row with a migration runs one level behind until its PROOF (the demo DB sits at the ceiling), so while the compose
# file sets one, its level is a state the demo really runs in: test it as well as the latest. With none, the latest only.
LEVELS = [compose_ceiling(), None] if compose_ceiling() else [None]


@pytest.fixture(params=LEVELS, ids=lambda level: f"ceiling_{level}" if level else "all_migrations")
def scratch(request, seeded_db, monkeypatch):
    """(admin connection, ceiling) on a seeded scratch DB with the app and sims processes running against it."""
    from app import seed, settings

    db = f"pragmati_pages_{request.param or 'all'}"
    drop(db)
    monkeypatch.setenv("DB_NAME", db)  # seed.run() and run_worker() below read it at call time
    if request.param:
        monkeypatch.setenv("MIGRATIONS_MAX", request.param)
    procs = []
    try:
        seed.run()
        monkeypatch.delenv("MIGRATIONS_MAX", raising=False)  # the processes only read the DB; they never migrate
        for module, port, name in (("app.main:app", APP_PORT, "pages-app"), ("app.sims.main:app", SIMS_PORT, "pages-sims")):
            procs.append(_start_server(module, port, name, db_name=db)[0])
        with psycopg.connect(settings.admin_dsn(db), autocommit=True) as admin:
            yield admin, request.param
    finally:
        for proc in procs:
            proc.kill()
            proc.wait()
        monkeypatch.undo()
        drop(db)


def an_import_row_being_fixed(admin) -> tuple[str, str]:
    """(job id, row id): a TopDev upload whose one row needs review, parsed by the worker, then fixed (fix_queued)."""
    upload = httpx.post(f"{APP}/v1/candidates/import", cookies=cookie("cb_recruiter"), timeout=10,
                        headers={"Idempotency-Key": "pages-at-each-migration-1"}, data={"board": "topdev"},
                        files={"file": ("x.csv", topdev_csv([{"name": "", "email": "", "phone": ""}]), "text/csv")})
    assert upload.status_code == 202, upload.text
    job = upload.json()["job_id"]
    run_worker()
    (row,) = admin.execute("select id::text from import_rows where job_id = %s and status = 'needs_review'", (job,)).fetchone()
    fixed = httpx.post(f"{APP}/imports/{job}/rows/{row}/fix", cookies=cookie("cb_recruiter"), timeout=10,
                       data={"full_name": "Pages Fix", "email": "test.pages.fix@example.vn"})
    assert fixed.status_code < 400, fixed.status_code
    return job, row


def test_pages_at_each_migration_answer_200(scratch):
    admin, ceiling = scratch
    applied = {n for (n,) in admin.execute("select name from schema_migrations")}
    # the case is what it says: at a ceiling that level is the last one applied; without one, the newest file is
    from app.db import migrate

    newest = max(migrate.migration_number(p) for p in migrate.MIGRATIONS_DIR.glob("*.sql"))
    assert max(int(n[:3]) for n in applied) == (int(ceiling) if ceiling else newest), sorted(applied)[-2:]

    (cb,) = standard_candidates(admin, "carbon_bank", 1)
    (si,) = standard_candidates(admin, "silico", 1)
    (l9,) = admin.execute("select id::text from candidates where confidentiality_tier = 'exec_band_L9'").fetchone()
    (hire,) = admin.execute("select id::text from hires where tenant_id = 'carbon_bank' limit 1").fetchone()
    job, row = an_import_row_being_fixed(admin)
    shortlist = make_shortlist(admin, "carbon_bank", "cb-ta", standard_candidates(admin, "carbon_bank", 2))
    link = make_link(admin, shortlist)

    pages = {  # persona -> the pages proofs 01–09 open as that persona
        "cb_recruiter": ["/", "/pool", "/pool/results", "/pool/withdrawn", f"/candidates/{cb}", f"/candidates/{cb}/blind",
                         "/hires", f"/hires/{hire}/status", "/impact", "/imports", f"/imports/{job}",
                         f"/imports/{job}/rows/{row}/status", "/shortlists", f"/shortlists/{shortlist['shortlist_id']}",
                         "/events/recent", f"/v1/hires/{hire}", f"/v1/imports/{job}",
                         f"{SIMS}/sim/peoplecore", f"{SIMS}/sim/bench-erp"],
        "cb_hr_exec": ["/", f"/candidates/{l9}", "/events/recent"],
        "silico_pod_a": ["/", "/pool", "/pool/results", "/pool/withdrawn", f"/candidates/{si}", "/hires", "/impact",
                         "/shortlists", "/events/recent", f"{SIMS}/sim/bench-erp"],
    }
    bad = []
    for persona, paths in pages.items():
        for path in paths:
            r = httpx.get(path if path.startswith("http") else APP + path, cookies=cookie(persona), timeout=10)
            if r.status_code != 200:
                bad.append((persona, path, r.status_code))
    for url, kw in [(f"{APP}/login", {}), (f"{SIMS}/sim/peoplecore/api/lock",
                                           {"headers": {"Authorization": f"Bearer {__import__('os').environ['PEOPLECORE_API_KEY']}"}})]:
        if (r := httpx.get(url, timeout=10, **kw)).status_code != 200:
            bad.append(("-", url, r.status_code))

    with httpx.Client(base_url=APP, timeout=10, follow_redirects=True) as guest:  # the guest's pages (proof_09)
        opened = guest.get(f"/g/{link['token']}")
        refs = re.findall(r'/guest/items/([A-Za-z0-9_-]+)', opened.text)
        assert refs, "the guest page lists its items"
        for path, r in [("/g/{token}", opened), ("/guest", guest.get("/guest")),
                        ("/guest/items/{ref}", guest.get(f"/guest/items/{refs[0]}"))]:
            if r.status_code != 200:
                bad.append(("guest", path, r.status_code))
    assert bad == []
