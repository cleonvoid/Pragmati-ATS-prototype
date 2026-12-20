"""Prepare only the separate rehearsal database using the installed ATS roles and migrations."""

import psycopg

from app import settings
from app.db import migrate
from app.scout.scenario import enabled

def prepare_roles(conn):
    # Roles live on the shared Postgres cluster. Re-running ensure_roles on an
    # initialized cluster would also change existing ATS credentials and grants.
    expected = {
        "pragmati_owner", "pragmati_app", "sim_role", "pragmati_worker", "pragmati_integration",
        "pragmati_guest", "pragmati_masker", "pragmati_approver", "pragmati_branch_approver",
        "pragmati_risk_approver", "pragmati_panelist", "pragmati_panelist_1", "pragmati_panelist_2",
        "pragmati_eraser",
    }
    present = {row[0] for row in conn.execute("select rolname from pg_roles where rolname=any(%s)",
                                             (list(expected),))}
    if not present:
        with conn.transaction():
            migrate.ensure_roles(conn)
    elif present != expected:
        raise SystemExit("Incomplete ATS roles. Run the repository's normal local init before starting Scout.")


if __name__ == "__main__":
    if not enabled() or settings.db_name() != "pragmati_scout":
        raise SystemExit("Refusing to prepare a non-demo database")
    migrate.wait_for_db()
    migrate.ensure_database()
    with psycopg.connect(settings.admin_dsn(), autocommit=True) as conn:
        prepare_roles(conn)
        migrate.prepare_schema(conn)
        migrate.apply_migrations(conn)
    print("Scout database ready")
