"""AC-00-18: PII never leaves the database through telemetry or stored outbound payloads.

Named test_zz_* so it runs last, after every other test (later rows' tests run the demo
flows: imports, hand-offs, webhooks), and scans what they produced.

It looks for the *real* seeded values, not a pattern: every name, email, phone (as entered,
normalized, digits only) and national ID. A digit-run regex would trip on unix timestamps
and IDs, so we don't use one.
"""

import re

import psycopg
import pytest
from psycopg import sql

from conftest import admin_dsn

# (table, column) holding text that leaves the DB or describes what did. Tables that don't
# exist yet are skipped: outbox arrives in row 01, sim_webhook_log (the Bench ERP webhook,
# IDs only) in row 03.
#
# Not scanned, on purpose: the PeopleCore hand-off request. It legitimately carries the hire's
# name and national ID (PeopleCore needs them to create the worker). The outbox row stores only
# hire_id; the adapter reads `hires` at send time. SPEC-02 tests that those values appear only
# in the request to the PeopleCore simulator, never in events, logs or the outbox.
SCANNED = [
    ("events", "event_name"),
    ("events", "ui_trigger"),
    ("events", "tenant_context"),
    ("events", "properties"),
    ("outbox", "payload"),
    ("sim_webhook_log", "payload"),
]


def phone_forms(phone_norm: str) -> set[str]:
    """The ways a VN phone shows up: E.164, digits only, and each board's format."""
    rest = phone_norm[3:]  # +84 900000104 -> 900000104
    return {
        phone_norm,                                         # +84900000104 (also TopDev)
        "0" + rest,                                         # 0900000104 (digits only, local)
        "84" + rest,                                        # 84900000104 (digits only, international)
        f"0{rest[:3]} {rest[3:6]} {rest[6:]}",              # 0900 000 104 (ITviec)
        f"84-{rest[:3]}-{rest[3:6]}-{rest[6:]}",            # 84-900-000-104 (LinkedIn)
        f"+84 {rest[:3]} {rest[3:6]} {rest[6:]}",           # +84 900 000 104
    }


def seeded_pii(conn) -> set[str]:
    """Every name, email, phone (as entered + every format) and national ID in the seed."""
    values: set[str] = set()
    for name, email, phone, email_norm, phone_norm in conn.execute(
        "select full_name, email, phone, email_norm, phone_norm from candidates"
    ):
        values |= {name, email, phone, email_norm}
        if phone:
            values.add(re.sub(r"\D", "", phone))               # as entered, digits only
        if phone_norm:
            values |= phone_forms(phone_norm)
    for name, nid in conn.execute("select full_name, national_id from sim_peoplecore_workers"):
        values |= {name, nid}
    for (nid,) in conn.execute("select national_id from hires"):
        values.add(nid)
    for (name,) in conn.execute("select full_name from sim_bench_engineers"):
        values.add(name)
    return {v for v in values if v}


def scanned_texts(conn) -> list[tuple[str, str]]:
    """(where, text) for every scanned column that exists."""
    existing = {
        (t, c)
        for t, c in conn.execute(
            "select table_name, column_name from information_schema.columns where table_schema = 'public'"
        )
    }
    texts = []
    for table, column in SCANNED:
        if (table, column) not in existing:
            continue
        query = sql.SQL("select {}::text from {}").format(sql.Identifier(column), sql.Identifier(table))
        texts += [(f"{table}.{column}", text) for (text,) in conn.execute(query) if text]
    return texts


def find_pii(conn) -> list[tuple[str, str]]:
    pii = seeded_pii(conn)
    return [(where, value) for where, text in scanned_texts(conn) for value in pii if value in text]


def test_no_pii_seed_values_collected(seeded_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        pii = seeded_pii(conn)
        name, email, phone_norm = conn.execute(
            "select full_name, email, phone_norm from candidates order by full_name limit 1"
        ).fetchone()
        nid = conn.execute("select national_id from sim_peoplecore_workers limit 1").fetchone()[0]
    assert {name, email, nid} <= pii
    assert phone_forms(phone_norm) <= pii


def test_no_pii_in_events_or_payloads(seeded_db):
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        hits = find_pii(conn)
    assert hits == [], f"PII found outside the candidate record: {hits[:5]}"


@pytest.mark.parametrize(
    "form", ["as_entered", "e164", "digits", "itviec", "linkedin", "email", "name", "national_id"]
)
def test_no_pii_scanner_catches_planted_value(seeded_db, form):
    with psycopg.connect(admin_dsn()) as conn:  # not autocommit: rolled back at the end
        name, email, phone, phone_norm = conn.execute(
            "select full_name, email, phone, phone_norm from candidates limit 1"
        ).fetchone()
        nid = conn.execute("select national_id from hires limit 1").fetchone()[0]
        rest = phone_norm[3:]
        planted = {
            "as_entered": phone,
            "e164": phone_norm,
            "digits": "0" + rest,
            "itviec": f"0{rest[:3]} {rest[3:6]} {rest[6:]}",
            "linkedin": f"84-{rest[:3]}-{rest[3:6]}-{rest[6:]}",
            "email": email,
            "name": name,
            "national_id": nid,
        }[form]
        conn.execute(
            "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) "
            "values ('silico', 'planted', 'pytest', '{}', jsonb_build_object('ref', %s::text))",
            (planted,),
        )
        assert find_pii(conn) != [], f"scanner missed a planted {form} value"
        conn.rollback()
