"""The PII scan: personal data must never appear in telemetry or stored outbound payloads.

Two callers share it:
- `conftest.fresh_db` scans before every database reset and again after its test (a reset
  wipes `events`, so a leak has to be caught before it is deleted);
- `test_zz_no_pii_in_events.py` does the final end-to-end scan.

It looks for the *real* values that are in the database right now, not a pattern: every
name, email, phone (as entered, normalized, digits only, each board's format) and national
ID. A digit-run regex would trip on unix timestamps and ids, so we don't use one.
Tables and columns that don't exist yet are skipped, so the scan works at every row.
"""

import re
from pathlib import Path

from psycopg import sql

from app.core.identity import normalize_phone

# (table, column) holding text that leaves the DB or describes what did.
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
    ("outbox", "last_error"),
    ("sim_webhook_log", "payload"),
    # Row 15 (SPEC-15 Security): every body the fake OpenRouter endpoint received: only masked text may leave.
    ("sim_openrouter_requests", "body"),
    # Row 05 (SPEC-05): the pod-private status of a fixed review row. It must never hold personal data.
    ("import_row_status", "tenant_id"),
    ("import_row_status", "pod_id"),
    ("import_row_status", "job_id"),
    ("import_row_status", "row_id"),
    ("import_row_status", "status"),
]

# Row 05: the name and contact fields of each board's raw row (import_rows.raw and .edited). A review row's person may
# not be a candidate (yet, or ever: a fix held for HR), so these are read from the rows themselves.
RAW_NAME_KEYS = ("full_name", "ho_ten")
RAW_NAME_PARTS = ("First Name", "Last Name")  # LinkedIn: the name is "First Last"
RAW_EMAIL_KEYS = ("email", "Email Address")
RAW_PHONE_KEYS = ("phone", "so_dien_thoai", "Phone Number")


CLINIC_SHEET = Path(__file__).resolve().parent.parent / "fixtures" / "clinic_task2_ids.md"


def clinic_sheet_pii() -> set[str]:
    """The clinic task 2 sheet's names, valid IDs and typos. A participant types these in, so they are personal data
    from the moment they are used, even before the database holds them."""
    values: set[str] = set()
    if CLINIC_SHEET.exists():
        for line in CLINIC_SHEET.read_text(encoding="utf-8").splitlines():
            cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
            if line.startswith("|") and cells[0].isdigit():
                values |= set(cells[1:4])
    return values


TRICKY_CSV = Path(__file__).resolve().parent.parent / "fixtures" / "demo" / "tricky_cvs.csv"
LABELLED = re.compile(r"^(?:.*/ )?(?:Name|Email|Phone): (.+)$", re.MULTILINE)  # "Họ tên / Name: …" too
DISGUISED_EMAIL = re.compile(r"[\w.]+ ?\[at\] ?[\w.]+(?: ?\[dot\] ?\w+)+|\w+ at example\.vn")  # both forms in the sample


def tricky_sample_pii() -> set[str]:
    """Row 16 (FR-16-16): the tricky CVs sample's names, emails and phones (columns and the CVs' labelled lines) and the
    disguised email, in every phone form. Personal data from the moment the sample can be loaded, imported or not."""
    import csv

    values: set[str] = set()
    if not TRICKY_CSV.exists():
        return values
    with TRICKY_CSV.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            values |= {row["full_name"], row["email"]}
            _add_phone(values, row["phone"], None)
            cv = row["cv_text"]
            for value in LABELLED.findall(cv):
                if re.fullmatch(r"[\d +().-]{8,}", value.strip()):
                    _add_phone(values, value.strip(), None)
                else:
                    values.add(value.strip())
            values |= set(DISGUISED_EMAIL.findall(cv))
    return {v for v in values if v and len(v) >= 4}


DEMO_PACK = Path(__file__).resolve().parent.parent / "fixtures" / "demo" / "demo_pack.json"
PACK_URL = re.compile(r"\S*github\.com/\S+")


def demo_pack_pii() -> set[str]:
    """Row 20 (SPEC-20 Security): the demo pack's names, emails, phones in every form (the column and the CV's footer
    form), the GitHub URL and the disguised email. Personal data from the moment the pack can be loaded, loaded or not."""
    import json

    values: set[str] = set()
    if not DEMO_PACK.exists():
        return values
    data = json.loads(DEMO_PACK.read_text(encoding="utf-8"))
    for tenant in data.values():
        for person in tenant["candidates"]:
            values |= {person["name"], person["email"]}
            _add_phone(values, person["phone"], "+84" + person["phone"][1:])
            values.add("+84 " + " ".join((person["phone"][1:4], person["phone"][4:7], person["phone"][7:])))
            values |= set(PACK_URL.findall(person["cv"]))
            values |= set(DISGUISED_EMAIL.findall(person["cv"]))
    return {v for v in values if v and len(v) >= 4}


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


def _columns(conn) -> set[tuple[str, str]]:
    """(table, column) for everything in public, so we can skip what a later row adds."""
    rows = conn.execute(
        "select table_name, column_name from information_schema.columns where table_schema = 'public'"
    )
    return {(t, c) for t, c in rows}


def _add_phone(values: set[str], as_entered: str | None, norm: str | None) -> None:
    """Add a phone in every form we know: as entered, digits only, E.164 and the board formats."""
    if as_entered:
        values.add(as_entered)
        values.add(re.sub(r"\D", "", as_entered))
        norm = norm or normalize_phone(as_entered)
    if norm:
        values |= phone_forms(norm)


def current_pii(conn) -> set[str]:
    """Every name, email, phone and national ID in the database right now."""
    have = _columns(conn)
    values: set[str] = set()

    for name, email, phone, email_norm, phone_norm in conn.execute(
        "select full_name, email, phone, email_norm, phone_norm from candidates"
    ):
        values |= {name, email, email_norm}
        _add_phone(values, phone, phone_norm)

    # candidate_sources keeps each board's contacts as given (row 01 adds the columns). An old
    # email that is no longer on `candidates` still counts as personal data.
    if {("candidate_sources", c) for c in ("email", "phone", "email_norm", "phone_norm")} <= have:
        for email, phone, email_norm, phone_norm in conn.execute(
            "select email, phone, email_norm, phone_norm from candidate_sources"
        ):
            values |= {email, email_norm}
            _add_phone(values, phone, phone_norm)

    for (nid,) in conn.execute("select national_id from hires"):
        values.add(nid)
    for name, nid in conn.execute("select full_name, national_id from sim_peoplecore_workers"):
        values |= {name, nid}
    for (name,) in conn.execute("select full_name from sim_bench_engineers"):
        values.add(name)
    if ("import_rows", "edited") in have:
        for raw, edited in conn.execute("select raw, edited from import_rows"):
            for fields in (raw, edited):
                values |= _raw_row_pii(fields)
    if ("submittal_acknowledgements", "reason") in have:
        for (reason,) in conn.execute("select reason from submittal_acknowledgements"):
            values.add(reason)
    if ("screening_advances", "reason") in have:
        for (reason,) in conn.execute("select reason from screening_advances"):
            values.add(reason)
    values |= clinic_sheet_pii()
    values |= tricky_sample_pii()
    values |= demo_pack_pii()
    return {v for v in values if v}


def _raw_row_pii(fields) -> set[str]:
    """Names, emails and phones in one board-shaped row. Short or unusable values are left out: a 2-letter name part
    or a 3-digit "phone" would match ids and timestamps, which is noise, not a leak."""
    values: set[str] = set()
    if not isinstance(fields, dict):
        return values
    texts = lambda keys: [v.strip() for k in keys if isinstance(v := fields.get(k), str) and v.strip()]
    values |= {name for name in texts(RAW_NAME_KEYS) if len(name) >= 4}
    full = " ".join(texts(RAW_NAME_PARTS))
    if len(full) >= 4:
        values.add(full)
    values |= {email for email in texts(RAW_EMAIL_KEYS) if "@" in email}
    for phone in texts(RAW_PHONE_KEYS):
        norm = normalize_phone(phone)
        if norm:
            _add_phone(values, phone, norm)
    return values


def scanned_texts(conn) -> list[tuple[str, str]]:
    """(where, text) for every scanned column that exists."""
    have = _columns(conn)
    texts = []
    for table, column in SCANNED:
        if (table, column) not in have:
            continue
        query = sql.SQL("select {}::text from {}").format(sql.Identifier(column), sql.Identifier(table))
        texts += [(f"{table}.{column}", text) for (text,) in conn.execute(query) if text]
    return texts


def find_pii(conn) -> list[tuple[str, str]]:
    """(where, value) for every personal value found in a scanned column. Empty = clean."""
    pii = current_pii(conn)
    return [(where, value) for where, text in scanned_texts(conn) for value in pii if value in text]


# Row 14 (SPEC-14 T-1): one person's values, captured before erasure, searched for in every table we own afterwards.
CV_LINE_MIN = 21  # "CV text lines over 20 characters": shorter lines are too generic to be this person's


def person_values(conn, candidate_id: str) -> set[str]:
    """Everything personal we hold about one candidate (use an admin connection, before erasure): name, emails and
    phones (every form) from the candidate and its sources, national IDs of its hires, CV lines over 20 characters,
    and the names, contacts and long texts of its linked import rows."""
    values: set[str] = set()
    name, email, phone, email_norm, phone_norm, cv = conn.execute(
        "select full_name, email, phone, email_norm, phone_norm, cv_text from candidates where id = %s", (candidate_id,)
    ).fetchone()
    values |= {name, email, email_norm}
    _add_phone(values, phone, phone_norm)
    values |= {line.strip() for line in (cv or "").splitlines() if len(line.strip()) >= CV_LINE_MIN}
    for email, phone, email_norm, phone_norm in conn.execute(
        "select email, phone, email_norm, phone_norm from candidate_sources where candidate_id = %s", (candidate_id,)
    ):
        values |= {email, email_norm}
        _add_phone(values, phone, phone_norm)
    for (nid,) in conn.execute("select national_id from hires where candidate_id = %s", (candidate_id,)):
        values.add(nid)
    for raw, edited in conn.execute("select raw, edited from import_rows where candidate_id = %s", (candidate_id,)):
        for fields in (raw, edited):
            values |= _raw_row_pii(fields)
            if isinstance(fields, dict):
                values |= {v.strip() for v in fields.values() if isinstance(v, str) and len(v.strip()) >= CV_LINE_MIN}
    if ("submittal_acknowledgements", "reason") in _columns(conn):
        for (reason,) in conn.execute(
            "select reason from submittal_acknowledgements where candidate_id = %s", (candidate_id,)
        ):
            values.add(reason)
    if ("screening_advances", "reason") in _columns(conn):
        for (reason,) in conn.execute(
            "select reason from screening_advances where candidate_id = %s", (candidate_id,)
        ):
            values.add(reason)
    return {v for v in values if v}


def owned_text_columns(conn) -> list[tuple[str, str]]:
    """(table, column) of every text, text[] and jsonb column of every table in public except the simulators' sim_*
    tables (outside systems, SPEC-14 Security)."""
    return conn.execute(
        """select c.table_name, c.column_name
             from information_schema.columns c
             join information_schema.tables t on t.table_schema = c.table_schema and t.table_name = c.table_name
            where c.table_schema = 'public' and t.table_type = 'BASE TABLE' and c.table_name not like 'sim\\_%%'
              and (c.data_type in ('text', 'jsonb', 'character varying')
                   or (c.data_type = 'ARRAY' and c.udt_name in ('_text', '_varchar')))
            order by 1, 2"""
    ).fetchall()


def find_everywhere(conn, values: set[str]) -> list[tuple[str, str]]:
    """(table.column, value) for each value found, case-insensitively, in any column owned_text_columns lists. Read as
    the DB admin, so RLS hides nothing (the tombstone included)."""
    hits = []
    for table, column in owned_text_columns(conn):
        query = sql.SQL("select {}::text from {} where {} is not null").format(
            sql.Identifier(column), sql.Identifier(table), sql.Identifier(column))
        texts = [text.lower() for (text,) in conn.execute(query)]
        hits += [(f"{table}.{column}", v) for v in values if any(v.lower() in text for text in texts)]
    return hits
