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
