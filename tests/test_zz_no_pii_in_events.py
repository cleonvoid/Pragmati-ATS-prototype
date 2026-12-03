"""AC-00-18: PII never leaves the database through telemetry.

Named test_zz_* so it runs last and scans every event the whole test run produced
(later rows' tests emit real events: imports, hand-offs, webhooks).
"""

import psycopg

from conftest import admin_dsn


def events_with_contacts(conn) -> list[int]:
    """Ids of events with an '@' or a '+84' anywhere in the row."""
    return [
        r[0]
        for r in conn.execute(
            """
            select id from events
            where event_name || ui_trigger || tenant_context::text || properties::text
                  like any (array['%%@%%', '%%+84%%'])
            """
        )
    ]


def test_no_pii_in_events(seeded_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        assert events_with_contacts(conn) == []


def test_no_pii_scanner_catches_a_planted_event(seeded_db):
    with psycopg.connect(admin_dsn()) as conn:  # not autocommit: rolled back at the end
        conn.execute(
            "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) "
            "values ('silico', 'planted', 'pytest', '{}', '{\"x\": \"test@example.vn\"}')"
        )
        assert events_with_contacts(conn) != []
        conn.rollback()
