"""Settings from the environment. Read at call time, so tests can point DB_NAME at pragmati_test."""

import os


def db_name() -> str:
    return os.environ.get("DB_NAME", "pragmati")


def _dsn(user: str, password: str, dbname: str | None = None) -> str:
    host = os.environ.get("DB_HOST", "db")
    return f"host={host} dbname={dbname or db_name()} user={user} password={password}"


def admin_dsn(dbname: str | None = None) -> str:
    """Superuser. Only migrations and the seed use this; nothing that serves a request does."""
    return _dsn("postgres", os.environ["POSTGRES_PASSWORD"], dbname)


def app_dsn() -> str:
    """The ATS: not superuser, no BYPASSRLS, owns nothing, so RLS always applies."""
    return _dsn("pragmati_app", app_db_password())


def sim_dsn() -> str:
    """The simulators: may touch only sim_* tables."""
    return _dsn("sim_role", sim_db_password())


def app_db_password() -> str:
    return os.environ["APP_DB_PASSWORD"]


def sim_db_password() -> str:
    return os.environ["SIM_DB_PASSWORD"]


def jwt_secret() -> str:
    return os.environ["DEV_JWT_SECRET"]
