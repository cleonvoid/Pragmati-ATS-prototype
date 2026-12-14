"""SPEC-14 AC-14-06, AC-14-12 and FR-14-08: pragmati_eraser, the one DB login that erases (migrations 018, 019).

- Its grants are exactly the set erasure needs; the app and worker roles gain no delete on personal tables.
- Nobody can switch into it: no role is a member of it, `SET ROLE` is refused, it has no superuser, createrole or
  bypassrls, and only app/core/erasure.py imports eraser_tx.
- Its password is given only to the services that need it (app, worker, and init, which creates the login).
- An erased row (erased_at set) is invisible to every role but the eraser.
"""

import os
import re
from pathlib import Path

import psycopg
import pytest
from psycopg import errors

from conftest import _dsn, admin_dsn, app_dsn, set_persona, worker_dsn

ROOT = Path(__file__).resolve().parents[1]
ERASER = "pragmati_eraser"


def eraser_dsn() -> str:
    # .get(): until C-14-003 creates the role and its env var this fails as "password authentication failed".
    return _dsn(ERASER, os.environ.get("ERASER_DB_PASSWORD", ""))


# table -> privileges granted on the whole table (SPEC-14 Data, 018)
TABLE_GRANTS = {
    "candidates": {"SELECT"},
    "candidate_sources": {"SELECT", "DELETE"},
    "pod_notes": {"SELECT", "DELETE"},
    "submittal_acknowledgements": {"SELECT", "DELETE"},
    "screening_advances": {"SELECT", "DELETE"},
    "shortlist_decisions": {"SELECT", "DELETE"},
    "shortlist_items": {"SELECT", "DELETE"},
    "screening_disagreements": {"SELECT", "DELETE"},
    "screening_results": {"SELECT", "DELETE"},
    "scoring_cache": {"SELECT", "DELETE"},
    "import_rows": {"SELECT"},
    "screening_runs": {"SELECT"},
    "hires": {"SELECT"},
    "submittals": {"SELECT"},
    "shortlists": {"SELECT"},
    "events": {"INSERT"},
    "import_row_status": {"DELETE"},  # 019: a fix_queued row's poll status goes with it (C-14-004)
    # 024 (row 11): candidate erasure deletes all six interview tables' rows
    "interviews": {"SELECT", "DELETE"},
    "interview_panelists": {"SELECT", "DELETE"},
    "interview_slots": {"SELECT", "DELETE"},
    "panelist_bookings": {"SELECT", "DELETE"},
    "interview_scorecards": {"SELECT", "DELETE"},
    "interview_client_feedback": {"SELECT", "DELETE"},
    # 024 (row 12): scrub unhired candidates' offer compensation terms
    "offers": {"SELECT"},
    "offer_versions": {"SELECT"},
}
# (table, privilege) -> the only columns granted (018). shortlists/screening_results.updated_at: FOR UPDATE needs an UPDATE grant on some
# column (as 012 gives the app); events.id: emit() inserts with RETURNING id.
COLUMN_GRANTS = {
    ("candidates", "UPDATE"): {"full_name", "email", "phone", "email_norm", "phone_norm", "seniority", "available_from",
                               "availability", "cv_text", "skills", "erased_at"},
    ("import_rows", "UPDATE"): {"raw", "edited", "status", "discarded_at"},  # 019: fix_queued → discarded
    ("screening_runs", "UPDATE"): {"candidate_ids", "candidates"},
    ("hires", "UPDATE"): {"national_id"},
    ("shortlists", "UPDATE"): {"updated_at"},
    ("screening_results", "UPDATE"): {"updated_at"},  # the same, for the running-screening refusal (C-14-003)
    ("events", "SELECT"): {"id"},
    # 019 (C-14-004): lock the guest links (rank 2); read each import row's board; find a row's poll status
    ("guest_links", "SELECT"): {"id", "shortlist_id"},
    ("guest_links", "UPDATE"): {"last_used_at"},
    ("import_jobs", "SELECT"): {"id", "board", "status", "started_at"},  # status: FIX-06, started_at: FIX-08 (034)
    ("import_jobs", "UPDATE"): {"status", "error_code", "file_bytes", "finished_at"},  # 035 (FIX-09): cancel a stale import
    ("import_row_status", "SELECT"): {"row_id"},
    ("tenants", "SELECT"): {"id"},  # 020 (C-14-007): the retention sweep lists every tenant
    ("offer_decisions", "SELECT"): {"tenant_id", "offer_id", "decided_at"},  # 041 (FIX-15): a sign-off is activity
    ("interviews", "UPDATE"): {"status", "scheduled_slot_id", "updated_at"},  # 024 (row 11): FOR UPDATE + clear scheduled_slot_id before slot delete
    ("offers", "UPDATE"): {"status", "closed_at", "updated_at"},  # 024/025 (row 12): rank-1 lock + withdraw open offers on erasure
    ("offer_versions", "UPDATE"): {"base_salary", "allowance", "clauses", "erased_at"},  # 024: scrub unhired comp terms
}


def _grants(conn, role: str) -> tuple[dict, dict]:
    tables: dict[str, set[str]] = {}
    for table, privilege in conn.execute(
        "select c.relname, x.privilege_type from pg_class c cross join aclexplode(c.relacl) x "
        "where c.relnamespace = 'public'::regnamespace and x.grantee = to_regrole(%s)", (role,)
    ):
        tables.setdefault(table, set()).add(privilege)
    columns: dict[tuple[str, str], set[str]] = {}
    for table, column, privilege in conn.execute(
        "select c.relname, a.attname, x.privilege_type from pg_attribute a join pg_class c on c.oid = a.attrelid "
        "cross join aclexplode(a.attacl) x where c.relnamespace = 'public'::regnamespace and x.grantee = to_regrole(%s)",
        (role,),
    ):
        columns.setdefault((table, privilege), set()).add(column)
    return tables, columns


def test_eraser_grants_are_exactly_the_listed_set(seeded_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        assert conn.execute("select to_regrole(%s)", (ERASER,)).fetchone()[0], "pragmati_eraser does not exist (018)"
        tables, columns = _grants(conn, ERASER)
    assert tables == TABLE_GRANTS
    assert columns == COLUMN_GRANTS


@pytest.mark.parametrize("role", ["pragmati_app", "pragmati_worker"])
def test_app_and_worker_have_no_delete_on_personal_tables(seeded_db, role):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        tables, _ = _grants(conn, role)
    for table in ("candidates", "candidate_sources", "pod_notes", "submittal_acknowledgements", "screening_advances", "import_rows"):
        assert "DELETE" not in tables.get(table, set()), f"{role} may delete from {table}"


def test_eraser_login_works_and_is_tenant_bound(seeded_db):
    with psycopg.connect(eraser_dsn()) as conn:
        set_persona(conn, "silico", "", "eraser")
        tenants = {t for (t,) in conn.execute("select distinct tenant_id from candidates")}
        assert tenants == {"silico"}
        conn.rollback()  # every pod's rows are readable too: test_erasure.py erases notes from two pods
    with psycopg.connect(eraser_dsn()) as conn:  # no tenant: zero rows, never a default tenant
        assert conn.execute("select count(*) from candidates").fetchone()[0] == 0


@pytest.mark.parametrize("who", ["app", "worker"])
def test_set_role_eraser_is_refused(seeded_db, who):
    dsn = app_dsn() if who == "app" else worker_dsn()
    with psycopg.connect(dsn) as conn:
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("set role pragmati_eraser")


def test_no_role_is_a_member_of_the_eraser_and_it_has_no_power_flags(seeded_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        members = conn.execute(
            "select r.rolname from pg_roles r where r.rolname not in ('postgres', %s) "
            "and pg_has_role(r.oid, to_regrole(%s), 'MEMBER')", (ERASER, ERASER)
        ).fetchall()
        flags = conn.execute(
            "select rolsuper, rolcreaterole, rolbypassrls, rolcanlogin from pg_roles where rolname = %s", (ERASER,)
        ).fetchone()
        member_of = conn.execute(
            "select count(*) from pg_auth_members where member = to_regrole(%s)", (ERASER,)).fetchone()[0]
    assert members == [], f"roles that can SET ROLE into the eraser: {members}"
    assert flags == (False, False, False, True)
    assert member_of == 0, "the eraser is a member of another role"


def test_only_the_erasure_core_uses_eraser_tx(seeded_db):
    users = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "app").rglob("*.py")
                   if re.search(r"\beraser_tx\b", p.read_text(encoding="utf-8")))
    assert users == ["app/core/erasure.py", "app/db/session.py"]


# The password reaches only app, worker and init (SPEC-14 FR-14-07, Hoang Dec 9) --------------------------------------


def _compose_blocks() -> dict[str, list[str]]:
    """docker-compose.yml split into blocks: each top-level key (e.g. "x-app-env"), and each service as
    "services.<name>". Plain text, by indentation: the file has no YAML parser dependency in the stack."""
    blocks: dict[str, list[str]] = {}
    top = service = None
    for line in (ROOT / "docker-compose.yml").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            top, service = line.split(":", 1)[0], None
        elif top == "services" and re.match(r"^  [a-z][\w-]*:", line):
            service = line.strip().split(":", 1)[0]
        blocks.setdefault(f"services.{service}" if top == "services" and service else top, []).append(line)
    return blocks


def test_eraser_password_is_only_in_app_worker_and_init():
    holders = {name for name, lines in _compose_blocks().items() if any("ERASER_DB_PASSWORD" in l for l in lines)}
    assert holders == {"services.app", "services.worker", "services.init"}, holders


def test_eraser_password_has_a_dummy_in_env_example():
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^ERASER_DB_PASSWORD=\S+", example, re.MULTILINE), ".env.example needs a dummy value"


# FR-14-08: an erased row is gone for every role but the eraser ----------------------------------------------------------


def _erased_candidate(admin) -> str:
    from conftest import add_candidates

    cid = add_candidates(admin, "carbon_bank", 1, skill="Erasedrow14")[0]
    has = admin.execute("select 1 from information_schema.columns where table_name = 'candidates' "
                        "and column_name = 'erased_at'").fetchone()
    if not has:
        pytest.fail("candidates.erased_at missing: migration 018 (C-14-003)", pytrace=False)
    admin.execute("update candidates set erased_at = now() where id = %s", (cid,))
    return cid


@pytest.mark.parametrize("who", ["app_hr_exec", "worker_system"])
def test_erased_row_is_hidden_from_app_and_worker(fresh_db, admin_conn, who):
    cid = _erased_candidate(admin_conn)
    dsn, role = (app_dsn(), "hr_exec") if who == "app_hr_exec" else (worker_dsn(), "system")
    with psycopg.connect(dsn) as conn:
        set_persona(conn, "carbon_bank", "cb-ta", role)
        assert conn.execute("select count(*) from candidates where id = %s", (cid,)).fetchone()[0] == 0


def test_erased_row_is_visible_to_the_eraser(fresh_db, admin_conn):
    cid = _erased_candidate(admin_conn)
    with psycopg.connect(eraser_dsn()) as conn:
        set_persona(conn, "carbon_bank", "", "eraser")
        assert conn.execute("select count(*) from candidates where id = %s", (cid,)).fetchone()[0] == 1
