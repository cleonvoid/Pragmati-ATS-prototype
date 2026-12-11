"""One request = one connection as pragmati_app = one transaction with the persona's settings.

set_config(name, value, true) is the parameterised form of SET LOCAL: the value lasts only
until the transaction ends, so nothing can leak into the next request. RLS policies read the
values with current_setting('app.tenant_id', true) and friends.
"""

from contextlib import contextmanager
from typing import Iterator

import psycopg

from app import settings
from app.web.auth import Persona


@contextmanager
def tenant_tx(persona: Persona) -> Iterator[psycopg.Connection]:
    """Use as `with tenant_tx(persona) as conn:`. Commits on success, rolls back on error."""
    with psycopg.connect(settings.app_dsn()) as conn:
        with conn.transaction():
            conn.execute("select set_config('app.tenant_id', %s, true)", (persona.tenant_id,))
            conn.execute("select set_config('app.pod_id', %s, true)", (persona.pod_id,))
            conn.execute("select set_config('app.role', %s, true)", (persona.role,))
            yield conn


@contextmanager
def approver_tx(persona) -> Iterator[psycopg.Connection]:
    """For an approver persona's requests (row 10): connects as that persona's own login role (tenants.py maps the role),
    whose grants reach only requisitions, their decisions and requisition events (migration 013). The database checks
    the step against that login role (current_user), not against app.role. A persona with no approver role: KeyError."""
    from app.config.tenants import approver_db_role

    login_role = approver_db_role(persona.role)
    if login_role is None:
        raise KeyError(f"not an approver persona: {persona.key}")
    with psycopg.connect(settings.approver_dsn(login_role)) as conn:
        with conn.transaction():
            conn.execute("select set_config('app.tenant_id', %s, true)", (persona.tenant_id,))
            conn.execute("select set_config('app.pod_id', %s, true)", (persona.pod_id,))
            conn.execute("select set_config('app.role', %s, true)", (persona.role,))
            yield conn


@contextmanager
def panelist_tx(persona) -> Iterator[psycopg.Connection]:
    """For a panelist persona's requests (row 11): connects as that persona's own login role (tenants.py maps the role),
    whose grants reach only assigned interviews, blind scorecards, non-PII candidate fields and interview events (024)."""
    from app.config.tenants import panelist_db_role

    login_role = panelist_db_role(persona.role)
    if login_role is None:
        raise KeyError(f"not a panelist persona: {persona.key}")
    with psycopg.connect(settings.panelist_dsn(login_role)) as conn:
        with conn.transaction():
            conn.execute("select set_config('app.tenant_id', %s, true)", (persona.tenant_id,))
            conn.execute("select set_config('app.pod_id', %s, true)", (persona.pod_id,))
            conn.execute("select set_config('app.role', %s, true)", (persona.role,))
            yield conn


@contextmanager
def integration_tx(tenant_id: str) -> Iterator[psycopg.Connection]:
    """For POST /v1/erp/events only: a signed event from a client's ERP, no person behind it. It connects as its own DB
    role, pragmati_integration, which may touch only the outbox and insert events (migration 009); RLS still applies.
    The tenant is the one whose secret verified the signature; there is no pod, and app.role 'integration' gives no
    extra right in any policy."""
    with psycopg.connect(settings.integration_dsn()) as conn:
        with conn.transaction():
            conn.execute("select set_config('app.tenant_id', %s, true)", (tenant_id,))
            conn.execute("select set_config('app.pod_id', '', true)")
            conn.execute("select set_config('app.role', 'integration', true)")
            yield conn


@contextmanager
def guest_tx(tenant_id: str, link_id: str) -> Iterator[psycopg.Connection]:
    """For the guest routes only (app/web/guest.py): a request that presented a verified guest token. It connects as
    pragmati_guest, whose grants and policies (migration 012) reach only its own link, that link's shortlist and items,
    its own decisions and events. The pod is unknown until the link row is read: shortlists.check_link, every guest
    request's first call, sets it from that row."""
    with psycopg.connect(settings.guest_dsn()) as conn:
        with conn.transaction():
            conn.execute("select set_config('app.tenant_id', %s, true)", (tenant_id,))
            conn.execute("select set_config('app.guest_link_id', %s, true)", (str(link_id),))
            conn.execute("select set_config('app.role', 'guest', true)")
            conn.execute("select set_config('app.pod_id', '', true)")
            yield conn


@contextmanager
def masker_tx(tenant_id: str, pod_id: str, link_id: str) -> Iterator[psycopg.Connection]:
    """For mask(purpose="guest") only (app/core/masking.py): a short connection as pragmati_masker, which reads raw CV
    text and contacts only for the active, standard candidates of this link while it is valid (migration 012).
    app.role 'masker' is neither hr_exec nor system, so exec_band_L9 stays hidden."""
    with psycopg.connect(settings.masker_dsn()) as conn:
        with conn.transaction():
            conn.execute("select set_config('app.tenant_id', %s, true)", (tenant_id,))
            conn.execute("select set_config('app.pod_id', %s, true)", (pod_id,))
            conn.execute("select set_config('app.guest_link_id', %s, true)", (str(link_id),))
            conn.execute("select set_config('app.role', 'masker', true)")
            yield conn


@contextmanager
def eraser_tx(tenant_id: str) -> Iterator[psycopg.Connection]:
    """For erasure.erase() only (app/core/erasure.py; a static test checks): one transaction as pragmati_eraser, which
    sees every pod's and tier's rows of this tenant, erased ones included (migration 018). No pod: erasure is tenant-wide."""
    with psycopg.connect(settings.eraser_dsn()) as conn:
        with conn.transaction():
            conn.execute("select set_config('app.tenant_id', %s, true)", (tenant_id,))
            conn.execute("select set_config('app.pod_id', '', true)")
            conn.execute("select set_config('app.role', 'eraser', true)")
            yield conn
