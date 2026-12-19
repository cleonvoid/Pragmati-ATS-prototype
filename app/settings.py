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


def worker_dsn() -> str:
    """The worker: not superuser, no BYPASSRLS, owns nothing. Only app/worker.py calls this."""
    return _dsn("pragmati_worker", worker_db_password())


def integration_dsn() -> str:
    """POST /v1/erp/events only: may insert and read outbox rows and insert events, nothing else (migration 009)."""
    return _dsn("pragmati_integration", integration_db_password())


def guest_dsn() -> str:
    """Guest review links only (app/web/guest.py, row 09): its own link, shortlist, items and events; no raw CV text or
    contact column (migration 012)."""
    return _dsn("pragmati_guest", guest_db_password())


def masker_dsn() -> str:
    """mask(purpose="guest") only (app/core/masking.py): reads raw values, only for a valid link's candidates (migration 012)."""
    return _dsn("pragmati_masker", masker_db_password())


def eraser_dsn() -> str:
    """erasure.erase() only (app/core/erasure.py, row 14): tenant-wide, sees erased rows, deletes personal rows (migration 018)."""
    return _dsn("pragmati_eraser", eraser_db_password())


def app_db_password() -> str:
    return os.environ["APP_DB_PASSWORD"]


def sim_db_password() -> str:
    return os.environ["SIM_DB_PASSWORD"]


def worker_db_password() -> str:
    return os.environ["WORKER_DB_PASSWORD"]


def integration_db_password() -> str:
    return os.environ["INTEGRATION_DB_PASSWORD"]


def guest_db_password() -> str:
    return os.environ["GUEST_DB_PASSWORD"]


def masker_db_password() -> str:
    return os.environ["MASKER_DB_PASSWORD"]


def eraser_db_password() -> str:
    return os.environ["ERASER_DB_PASSWORD"]  # only app, worker and init have it (docker-compose.yml, SPEC-14 FR-14-07)


def branch_approver_db_password() -> str:
    return os.environ["BRANCH_APPROVER_DB_PASSWORD"]


def risk_approver_db_password() -> str:
    return os.environ["RISK_APPROVER_DB_PASSWORD"]


APPROVER_PASSWORDS = {"pragmati_branch_approver": branch_approver_db_password,
                      "pragmati_risk_approver": risk_approver_db_password}


def approver_dsn(login_role: str) -> str:
    """An approver persona's own login role (row 10, migration 013): requisitions, decisions, requisition events only.
    A KeyError for any other name: this never connects as a role it doesn't know."""
    return _dsn(login_role, APPROVER_PASSWORDS[login_role]())


def panelist_1_db_password() -> str:
    return os.environ["PANELIST_1_DB_PASSWORD"]


def panelist_2_db_password() -> str:
    return os.environ["PANELIST_2_DB_PASSWORD"]


PANELIST_PASSWORDS = {
    "pragmati_panelist_1": panelist_1_db_password,
    "pragmati_panelist_2": panelist_2_db_password,
}


def panelist_dsn(login_role: str) -> str:
    """A panelist persona's own login role (row 11, migration 024): assigned interviews, blind scorecards, interview events."""
    return _dsn(login_role, PANELIST_PASSWORDS[login_role]())


def guest_jwt_secret() -> str:
    """Signs guest link tokens. Separate from DEV_JWT_SECRET, so a persona token is never a guest token (FR-09-03)."""
    return os.environ["GUEST_JWT_SECRET"]


def jwt_secret() -> str:
    return os.environ["DEV_JWT_SECRET"]


def peoplecore_url() -> str:
    """Base URL of the PeopleCore simulator, e.g. http://sims:8001/sim/peoplecore. Read at call time, so tests can repoint it."""
    return os.environ["PEOPLECORE_URL"]


def peoplecore_api_key() -> str:
    return os.environ["PEOPLECORE_API_KEY"]


def migrations_max() -> int | None:
    """The highest migration number the runner may apply (MIGRATIONS_MAX, e.g. "010"), or None for no ceiling.

    Set for every service in docker-compose.yml while a feature's migrations are unproven: they run on the test DB only
    until its PROOF, where deleting the ceiling is the step that applies them to the demo DB (CLAUDE.md Rules, Dec 5).
    tests/conftest.py removes it, so the test DB never has one."""
    value = os.environ.get("MIGRATIONS_MAX", "").strip()
    if not value:
        return None
    if not value.isdigit():
        raise ValueError("MIGRATIONS_MAX must be a migration number such as 010")
    return int(value)


def held_retry_seconds() -> float:
    """How long a held hand-off waits before the worker rechecks the payroll lock."""
    return float(os.environ.get("HELD_RETRY_SECONDS", "2"))


def bench_erp_url() -> str:
    """Base URL of the Bench ERP simulator, e.g. http://sims:8001/sim/bench-erp. Read at call time (tests repoint it)."""
    return os.environ["BENCH_ERP_URL"]


def ats_url() -> str:
    """Where the Bench ERP simulator sends roll-off events: the ATS, e.g. http://app:8000."""
    return os.environ["ATS_URL"]


def bench_erp_webhook_secret() -> str:
    """Signs placements, ATS → Bench ERP (the ERP verifies with the same secret)."""
    return os.environ["BENCH_ERP_WEBHOOK_SECRET"]


def bench_erp_events_secret() -> str:
    """Signs roll-off events, Bench ERP → ATS (the ATS verifies with the same secret)."""
    return os.environ["BENCH_ERP_EVENTS_SECRET"]


def site_login_user() -> str:
    return os.environ.get("SITE_LOGIN_USER") or "demo"


def site_login_hash() -> str:
    """Hosted demo only (app/web/site_login.py): the sign-in password's scrypt hash, never the password. "" = no sign-in page."""
    return os.environ.get("SITE_LOGIN_HASH", "")


def app_host() -> str:
    return os.environ.get("APP_HOST") or "prats.uspark.space"


def sims_host() -> str:
    return os.environ.get("SIMS_HOST") or "sims.prats.uspark.space"


def ai_scoring_live() -> bool:
    """Real model calls only when exactly "1" (ADR-2026-002); anything else is the stand-in."""
    return os.environ.get("AI_SCORING_LIVE", "0") == "1"


def ai_scoring() -> str:
    """The non-live scorer: "standin" (default) or "sim" (SimScorer, the sims fake model; SPEC-16 FR-16-01). Anything else
    raises, so the app and the worker refuse to start."""
    mode = os.environ.get("AI_SCORING") or "standin"
    if mode not in ("standin", "sim"):
        raise ValueError("AI_SCORING must be standin or sim")
    return mode


def demo_inspector() -> bool:
    """The FDE Inspector drawer and its /inspector/* routes, only when exactly "1" (SPEC-16 FR-16-11); unset = today's pages."""
    return os.environ.get("DEMO_INSPECTOR") == "1"


def sims_url() -> str:
    """Where the app sets the sims fault plan, server-side only (SPEC-16 FR-16-12). Never sent to the browser."""
    return os.environ.get("SIMS_URL") or "http://sims:8001"


def openrouter_api_key() -> str | None:
    return os.environ.get("OPENROUTER_API_KEY") or None


def scoring_cap_usd() -> str | None:
    """The spend cap from the env, as given (app/core/spend.py cap() parses it and never lets it exceed the hard cap)."""
    return os.environ.get("SCORING_CAP_USD", "").strip() or None


def scoring_daily_cap_usd() -> str | None:
    """The daily spend cap from the env, as given (app/core/spend.py daily_cap() parses it; unset = the total cap)."""
    return os.environ.get("SCORING_DAILY_CAP_USD", "").strip() or None


def openrouter_url() -> str:
    return os.environ.get("OPENROUTER_URL", "https://openrouter.ai/api/v1")


def secret(env_name: str) -> str | None:
    """A secret by its env var name (tenants.py names it); None if it isn't set, so the caller fails closed."""
    return os.environ.get(env_name) or None


# Every secret the app and the worker read (docker-compose.prod.yml x-secrets and x-eraser): prod refuses a placeholder.
SECRET_ENV = (
    "POSTGRES_PASSWORD", "APP_DB_PASSWORD", "SIM_DB_PASSWORD", "WORKER_DB_PASSWORD", "INTEGRATION_DB_PASSWORD",
    "GUEST_DB_PASSWORD", "MASKER_DB_PASSWORD", "ERASER_DB_PASSWORD", "BRANCH_APPROVER_DB_PASSWORD",
    "RISK_APPROVER_DB_PASSWORD", "PANELIST_1_DB_PASSWORD", "PANELIST_2_DB_PASSWORD", "DEV_JWT_SECRET", "GUEST_JWT_SECRET",
    "PEOPLECORE_API_KEY", "BENCH_ERP_WEBHOOK_SECRET", "BENCH_ERP_EVENTS_SECRET",
)


def refuse_placeholder_secrets() -> None:
    """In prod (FIX-07), a secret left empty, as .env.prod.example's placeholder or as a dev default (docker-compose.yml's
    "…dev_only" / "dev-only…") stops the app and the worker from starting. The message names the variables, never a value."""
    if not is_prod():
        return
    bad = [name for name in SECRET_ENV if placeholder(os.environ.get(name, ""))]
    if bad:
        raise RuntimeError(f"DEPLOY_ENV=prod with placeholder secrets: {', '.join(bad)} (set real values in .env.prod)")


def placeholder(value: str) -> bool:
    v = value.strip().lower()
    return v in ("", "change-me", "changeme") or "dev_only" in v or "dev-only" in v


def is_prod() -> bool:
    """Only docker-compose.prod.yml sets DEPLOY_ENV=prod (the hosted demo): sim, or live behind the gate (SPEC-22)."""
    return os.environ.get("DEPLOY_ENV") == "prod"


def cookie_domain() -> str | None:
    """Hosted demo only: prats.uspark.space, so the persona cookie reaches sims.prats.uspark.space. Unset = host-only."""
    return os.environ.get("COOKIE_DOMAIN") or None
