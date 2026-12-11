"""Row 09 (SPEC-09 FR-09-05, FR-09-16): the two DB roles behind guest review links.

pragmati_guest is what a guest request connects as. It reads its own link row, that link's shortlist, its active items,
its own decisions, its own events and the ids of the items' standard candidates, and nothing else. It can't read raw CV
text or a contact column anywhere (Hoang, PLAN STOP: decision 1 rejected).
pragmati_masker is what mask(purpose="guest") reads raw values through, on its own short connection. It reads only the
raw columns _known_values needs, and only for the active, standard candidates of a link that is unrevoked and unexpired
by the database clock (guest_link_candidates(), a security-definer function). It writes nothing.

Every link here is built as the DB admin (conftest make_shortlist / make_link), so these tests need only migration 012
and the roles (C-09-002), not the sharer's core.
"""

import re
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import errors

from conftest import (Undo, age_link, app_dsn, guest_dsn, guest_settings, make_link, make_shortlist, masker_dsn, masker_settings,
                      set_persona, standard_candidates)

ROOT = Path(__file__).resolve().parents[1]
GUEST, MASKER = "pragmati_guest", "pragmati_masker"


def connect(dsn, role: str):
    try:
        return psycopg.connect(dsn())
    except psycopg.OperationalError as exc:
        pytest.fail(f"cannot connect as {role}: the role and its password arrive with C-09-002 "
                    f"({str(exc).strip().splitlines()[-1]})", pytrace=False)


def denied(conn, sql: str, params=()) -> bool:
    """True if the database refuses the statement for lack of a GRANT ("permission denied for ..."). An RLS refusal has the
    same SQLSTATE but another message and does not count (as in test_integration_role.py)."""
    try:
        with conn.transaction():
            conn.execute(sql, params)
            raise Undo
    except Undo:
        return False
    except errors.InsufficientPrivilege as exc:
        return (exc.diag.message_primary or "").startswith("permission denied for")


def ids(conn, sql: str, params=()) -> set[str]:
    return {str(r[0]) for r in conn.execute(sql, params)}


# The world: one subject link (L1) and everything a guest must not see ------------------------------------------------


def build_world(admin) -> dict:
    """Silico Pod A shortlist S1 with candidates A, B, C (C's item removed) and a planted exec_band_L9 candidate, two
    links on it (L1 is the subject); S2 in the same pod with candidate D (link L3); Pod B's shortlist with candidate A
    (link L4); a Carbon Bank shortlist (link L5). A Pod A hire of B (national ID), a Pod B hire of A; decisions and
    events from every link."""
    a, b, c, d = standard_candidates(admin, "silico", 4)
    l9 = str(admin.execute(
        "insert into candidates (tenant_id, full_name, email, email_norm, cv_text, confidentiality_tier) "
        "values ('silico', 'Probe Guest Restricted', 'test.guest.l9@example.vn', 'test.guest.l9@example.vn', "
        "'CV text (test data)', 'exec_band_L9') returning id").fetchone()[0])
    s1 = make_shortlist(admin, "silico", "pod-a", [a, b, c, l9])
    admin.execute("update shortlist_items set removed_at = now() where id = %s", (s1["item_ids"][2],))
    l1, l2 = make_link(admin, s1, mint=False), make_link(admin, s1, hours=24, mint=False)
    s2 = make_shortlist(admin, "silico", "pod-a", [d])
    l3 = make_link(admin, s2, mint=False)
    s3 = make_shortlist(admin, "silico", "pod-b", [a])
    l4 = make_link(admin, s3, mint=False)
    cb = standard_candidates(admin, "carbon_bank", 1)[0]
    s4 = make_shortlist(admin, "carbon_bank", "cb-ta", [cb])
    l5 = make_link(admin, s4, mint=False)
    admin.execute("insert into hires (tenant_id, pod_id, candidate_id, national_id, start_date, status) "
                  "values ('silico', 'pod-a', %s, '999000000901', current_date, 'sent')", (b,))
    admin.execute("insert into hires (tenant_id, pod_id, candidate_id, start_date, status) "
                  "values ('silico', 'pod-b', %s, current_date, 'sent')", (a,))
    events = {}
    interviews_map, slots_map = {}, {}
    for link, item, cand in ((l1, s1["item_ids"][0], a), (l2, s1["item_ids"][1], b), (l3, s2["item_ids"][0], d),
                             (l4, s3["item_ids"][0], a), (l5, s4["item_ids"][0], cb)):
        admin.execute(
            "insert into shortlist_decisions (tenant_id, pod_id, link_id, item_id, decision, reason, comment) "
            "values (%s, %s, %s, %s, 'approve', 'good_match', 'a comment')",
            (link["tenant_id"], link["pod_id"], link["link_id"], item))
        events[link["link_id"]] = str(admin.execute(
            "insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties) values "
            "(%s, 'guest_link_opened', 'guest_open', jsonb_build_object('tenant_id', %s::text, 'pod_id', %s::text, "
            "'role', 'guest', 'guest_link_id', %s::text), '{}') returning id",
            (link["tenant_id"], link["tenant_id"], link["pod_id"], link["link_id"])).fetchone()[0])
        iv_id = str(admin.execute(
            "insert into interviews (tenant_id, pod_id, candidate_id, shortlist_item_id, title) "
            "values (%s, %s, %s, %s, 'Client loop') returning id",
            (link["tenant_id"], link["pod_id"], cand, item)).fetchone()[0])
        sl_id = str(admin.execute(
            "insert into interview_slots (tenant_id, pod_id, interview_id, starts_at, ends_at) "
            "values (%s, %s, %s, now() + interval '1 day', now() + interval '25 hours') returning id",
            (link["tenant_id"], link["pod_id"], iv_id)).fetchone()[0])
        admin.execute(
            "insert into interview_client_feedback (tenant_id, pod_id, interview_id, link_id, role_fit, "
            "problem_solving, communication, recommendation, comment) "
            "values (%s, %s, %s, %s, 4, 4, 4, 'yes', 'private client feedback')",
            (link["tenant_id"], link["pod_id"], iv_id, link["link_id"]))
        interviews_map[link["link_id"]] = iv_id
        slots_map[link["link_id"]] = sl_id
    return {"a": a, "b": b, "c": c, "d": d, "l9": l9, "s1": s1, "s2": s2, "s3": s3, "s4": s4,
            "l1": l1, "l2": l2, "l3": l3, "l4": l4, "l5": l5, "events": events,
            "interviews": interviews_map, "slots": slots_map}


def in_scope(admin, w) -> dict[str, tuple[str, set[str]]]:
    """table -> (the column that decides, the values link 1 may see). Worked out as the admin from the world."""
    l1, l2 = w["l1"]["link_id"], w["l2"]["link_id"]
    active_items = ids(admin, "select id from shortlist_items where shortlist_id = %s and removed_at is null",
                       (w["s1"]["shortlist_id"],))
    return {
        "guest_links": ("id", {l1}),
        "shortlists": ("id", {w["s1"]["shortlist_id"]}),
        "shortlist_items": ("id", active_items),
        "shortlist_decisions": ("link_id", {l1}),
        "candidates": ("id", {w["a"], w["b"]}),  # the active items' standard candidates: not C (removed), not the L9 one
        "events": ("id", {w["events"][l1]}),
        "interviews": ("id", {w["interviews"][l1], w["interviews"][l2]}),  # both active items of S1
        "interview_slots": ("id", {w["slots"][l1], w["slots"][l2]}),
        "interview_client_feedback": ("link_id", {l1}),
    }


def guest_conn_for(link: dict):
    conn = connect(guest_dsn, GUEST)
    guest_settings(conn, link["tenant_id"], link["link_id"], link["pod_id"])
    return conn


def masker_conn_for(tenant_id: str, pod_id: str, link_id: str | None):
    conn = connect(masker_dsn, MASKER)
    masker_settings(conn, tenant_id, pod_id, link_id)
    return conn


# AC-09-16: the guest reads nothing outside its own link (Hoang's test a) ----------------------------------------------


def test_guest_reads_nothing_outside_its_own_link(fresh_db, admin_conn):
    w = build_world(admin_conn)
    scope = in_scope(admin_conn, w)
    relations = admin_conn.execute(
        "select c.oid, c.relname from pg_class c where c.relnamespace = 'public'::regnamespace "
        "and c.relkind in ('r', 'v', 'm', 'p', 'f') order by c.relname").fetchall()
    names = {name for _, name in relations}
    assert {"hires", "candidate_sources", "guest_links", "shortlist_decisions"} <= names, "the catalog walk found the tables"
    problems, granted = [], set()
    with guest_conn_for(w["l1"]) as guest:
        for oid, table in relations:
            cols = [col for (col,) in admin_conn.execute(
                "select attname from pg_attribute where attrelid = %s and attnum > 0 and not attisdropped "
                "and has_column_privilege(%s, attrelid, attnum, 'SELECT') order by attnum", (oid, GUEST))]
            if not cols:
                if not denied(guest, f'select count(*) from "{table}"'):
                    problems.append(f"{table}: no column granted, yet the select was not refused")
                continue
            granted.add(table)
            if table not in scope:
                problems.append(f"{table}: the guest may select {cols} but the test has no in-scope rule for it")
                continue
            column, allowed = scope[table]
            if column not in cols:
                problems.append(f"{table}: the deciding column {column} is not selectable")
                continue
            out_of_scope = admin_conn.execute(
                f'select count(*) from "{table}" where not ({column}::text = any(%s))', (sorted(allowed),)).fetchone()[0]
            assert out_of_scope > 0, f"{table}: the fixture has no out-of-scope rows, so this proves nothing"
            seen = {str(r[0]) for r in guest.execute(f'select {column} from "{table}"')}
            if not seen <= allowed:
                problems.append(f"{table}: rows outside the link: {sorted(seen - allowed)}")
            if not seen:
                problems.append(f"{table}: the guest sees none of its own rows")
    assert problems == [], problems
    assert granted == set(scope), f"granted tables {sorted(granted)} differ from the in-scope rules {sorted(scope)}"
    assert "hires" not in granted and "candidate_sources" not in granted, "the guest reads no hire or contact table"


# AC-09-20: no raw CV text or contact column (Hoang's a) ---------------------------------------------------------------

RAW_COLUMNS = [
    ("candidates", "full_name"), ("candidates", "email"), ("candidates", "phone"), ("candidates", "email_norm"),
    ("candidates", "phone_norm"), ("candidates", "cv_text"),
    ("candidate_sources", "email"), ("candidate_sources", "phone"), ("candidate_sources", "email_norm"),
    ("candidate_sources", "phone_norm"), ("hires", "national_id"), ("import_rows", "raw"), ("import_rows", "edited"),
    ("shortlist_decisions", "comment"), ("interview_client_feedback", "comment"), ("interview_scorecards", "comment"),
    ("sim_peoplecore_workers", "national_id"), ("sim_peoplecore_workers", "full_name"),
    ("sim_bench_engineers", "full_name"),
]
RAW_NAME = re.compile(r"email|phone|national_id|cv_text|full_name|address|url|^raw$|^edited$|^comment$|^body$")


@pytest.mark.parametrize("table, column", RAW_COLUMNS, ids=[f"{t}.{c}" for t, c in RAW_COLUMNS])
def test_guest_role_cannot_select_raw_column(seeded_db, table, column):
    with connect(guest_dsn, GUEST) as guest:
        assert denied(guest, f"select {column} from {table} limit 1"), f"the guest may read {table}.{column}"


def test_guest_role_has_no_raw_column_in_the_catalog(admin_conn):
    """Every column whose name says it holds raw text or a contact, in every table of the schema (a new one is caught)."""
    readable = admin_conn.execute(
        "select c.relname, a.attname from pg_attribute a join pg_class c on c.oid = a.attrelid "
        "where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'v', 'm', 'p', 'f') and a.attnum > 0 "
        "and not a.attisdropped and has_column_privilege(%s, c.oid, a.attnum, 'SELECT')", (GUEST,)).fetchall()
    assert [f"{t}.{c}" for t, c in readable if RAW_NAME.search(c)] == []
    assert admin_conn.execute("select 1 from pg_roles where rolname = %s", (GUEST,)).fetchone(), "the role exists"


# AC-09-21, AC-09-22: the masker (Hoang's b and c) ---------------------------------------------------------------------


def test_masker_reads_nothing_for_a_candidate_off_the_link(fresh_db, admin_conn):
    w = build_world(admin_conn)
    l1 = w["l1"]["link_id"]
    with masker_conn_for("silico", "pod-a", l1) as m:
        assert ids(m, "select id from candidates") == {w["a"], w["b"]}, "only link 1's active, standard candidates"
        for who in ("c", "d", "l9"):  # removed item, another link's (same pod), exec_band_L9 on the link
            cid = w[who]
            assert m.execute("select id, cv_text from candidates where id = %s", (cid,)).fetchall() == [], who
            assert m.execute("select candidate_id from candidate_sources where candidate_id = %s", (cid,)).fetchall() == [], who
            assert m.execute("select candidate_id from hires where candidate_id = %s", (cid,)).fetchall() == [], who
        assert ids(m, "select candidate_id from candidate_sources") <= {w["a"], w["b"]}
        assert ids(m, "select candidate_id from hires") == {w["b"]}, "link 1's pod's hire of B; not Pod B's hire of A"
        assert m.execute("select national_id from hires").fetchall() == [("999000000901",)]
    with masker_conn_for("silico", "pod-a", w["l3"]["link_id"]) as m:  # another link: its own candidate only
        assert ids(m, "select id from candidates") == {w["d"]}
    with masker_conn_for("silico", "pod-a", None) as m:  # no link set
        assert m.execute("select count(*) from candidates").fetchone()[0] == 0
        assert m.execute("select count(*) from candidate_sources").fetchone()[0] == 0
        assert m.execute("select count(*) from hires").fetchone()[0] == 0
    with masker_conn_for("silico", "pod-a", w["l5"]["link_id"]) as m:  # another tenant's link under this tenant
        assert m.execute("select count(*) from candidates").fetchone()[0] == 0
    with masker_conn_for("silico", "pod-b", l1) as m:  # the link's pod is not this pod: the function finds no link
        assert m.execute("select count(*) from candidates").fetchone()[0] == 0


def test_masker_reads_nothing_after_a_revoke_or_expiry(fresh_db, admin_conn):
    w = build_world(admin_conn)
    l1 = w["l1"]["link_id"]
    with masker_conn_for("silico", "pod-a", l1) as m:
        assert ids(m, "select id from candidates") == {w["a"], w["b"]}, "control: valid link"
    admin_conn.execute("update guest_links set revoked_at = now() where id = %s", (l1,))
    with masker_conn_for("silico", "pod-a", l1) as m:
        for table in ("candidates", "candidate_sources", "hires"):
            assert m.execute(f"select count(*) from {table}").fetchone()[0] == 0, f"revoked: {table}"
    admin_conn.execute("update guest_links set revoked_at = null where id = %s", (l1,))
    age_link(admin_conn, l1)
    with masker_conn_for("silico", "pod-a", l1) as m:
        for table in ("candidates", "candidate_sources", "hires"):
            assert m.execute(f"select count(*) from {table}").fetchone()[0] == 0, f"expired: {table}"


def test_masker_cannot_read_link_tables_events_or_other_columns(seeded_db):
    with connect(masker_dsn, MASKER) as m:
        for sql in ("select id from guest_links", "select id from shortlist_items", "select id from shortlists",
                    "select id from events", "select tenant_id from candidates", "select confidentiality_tier from candidates",
                    "select status from hires", "select board from candidate_sources", "select body from pod_notes",
                    "select raw from import_rows", "select id from outbox", "select id from submittals"):
            assert denied(m, sql), sql
        assert denied(m, "insert into events (tenant_id, event_name, ui_trigger, tenant_context) values ('silico', 'x', 'x', '{}')")
        assert denied(m, "update candidates set cv_text = cv_text")


# Exact grants, policies, privileges ----------------------------------------------------------------------------------


def grants(admin, role: str) -> tuple[list, list]:
    tables = admin.execute(
        "select table_name, privilege_type from information_schema.role_table_grants where grantee = %s order by 1, 2",
        (role,)).fetchall()
    columns = admin.execute(
        "select table_name, column_name, privilege_type from information_schema.column_privileges where grantee = %s "
        "and (table_name, privilege_type) not in (select table_name, privilege_type from information_schema.role_table_grants "
        "where grantee = %s) order by 1, 2, 3", (role, role)).fetchall()
    return tables, columns


def test_guest_role_grants_are_exactly_these(admin_conn):
    tables, columns = grants(admin_conn, GUEST)
    assert tables == [("events", "INSERT"), ("guest_links", "SELECT"), ("interview_client_feedback", "INSERT"),
                      ("interview_slots", "SELECT"), ("interviews", "SELECT"), ("shortlist_decisions", "INSERT"),
                      ("shortlist_items", "SELECT"), ("shortlists", "SELECT")]
    decision_cols = [c for (c,) in admin_conn.execute(
        "select column_name from information_schema.columns where table_name = 'shortlist_decisions' order by 1")]
    fb_cols = [c for (c,) in admin_conn.execute(
        "select column_name from information_schema.columns where table_name = 'interview_client_feedback' order by 1")]
    assert "comment" in decision_cols and "comment" in fb_cols
    assert columns == sorted(
        [("candidates", "id", "SELECT"), ("events", "id", "SELECT"),
         ("guest_links", "last_used_at", "UPDATE"), ("guest_links", "window_count", "UPDATE"),
         ("guest_links", "window_start", "UPDATE"),
         ("interviews", "scheduled_slot_id", "UPDATE"), ("interviews", "status", "UPDATE"), ("interviews", "updated_at", "UPDATE"),
         ("interview_slots", "decided_at", "UPDATE"), ("interview_slots", "decided_by_role", "UPDATE"),
         ("interview_slots", "reason_code", "UPDATE"), ("interview_slots", "status", "UPDATE")]
        + [("shortlist_decisions", c, "SELECT") for c in decision_cols if c != "comment"]
        + [("interview_client_feedback", c, "SELECT") for c in fb_cols if c != "comment"])


# Hoang, C-09-003: the guest's UPDATE grant on guest_links is exactly window_start, window_count and last_used_at, all set in
# the one rate-limit statement; it is what lets the guest lock its own link row. It can't lock or change another link's
# row, can't change its own revocation, expiry or hash, and can't lock a shortlist row at all: the guest only ever takes
# the link lock, so no guest path can take link then shortlist.


def test_guest_locks_and_stamps_only_its_own_link(fresh_db, admin_conn):
    sl = make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1))
    own, other = make_link(admin_conn, sl, mint=False), make_link(admin_conn, sl, mint=False)
    with guest_conn_for(own) as guest:
        assert ids(guest, "select id from guest_links where id = %s for update", (own["link_id"],)) == {own["link_id"]}
        with pytest.raises(errors.LockNotAvailable), admin_conn.transaction():
            admin_conn.execute("select 1 from guest_links where id = %s for update nowait", (own["link_id"],))
        assert guest.execute("update guest_links set last_used_at = now(), window_count = window_count + 1 where id = %s",
                             (own["link_id"],)).rowcount == 1
        assert ids(guest, "select id from guest_links where id = %s for update", (other["link_id"],)) == set()
        assert guest.execute("update guest_links set last_used_at = now() where id = %s", (other["link_id"],)).rowcount == 0
    stamped = {str(i): t for i, t in admin_conn.execute(
        "select id, last_used_at from guest_links where shortlist_id = %s", (sl["shortlist_id"],))}
    assert stamped[own["link_id"]] is not None and stamped[other["link_id"]] is None


@pytest.mark.parametrize("column", ["revoked_at", "expires_at", "token_sha256"])
def test_guest_cannot_change_its_links_revocation_expiry_or_hash(fresh_db, admin_conn, column):
    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1)),
                     mint=False)
    with guest_conn_for(link) as guest:
        assert not denied(guest, "update guest_links set last_used_at = now() where id = %s", (link["link_id"],)), "control"
        assert denied(guest, f"update guest_links set {column} = {column} where id = %s", (link["link_id"],))


@pytest.mark.parametrize("mode", ["update", "no key update", "share", "key share"])
def test_guest_cannot_lock_a_shortlist_row(fresh_db, admin_conn, mode):
    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1)),
                     mint=False)
    with guest_conn_for(link) as guest:
        assert ids(guest, "select id from shortlists") == {link["shortlist_id"]}, "control: it reads its own shortlist"
        assert denied(guest, f"select id from shortlists where id = %s for {mode}", (link["shortlist_id"],))


def test_masker_role_grants_are_exactly_these(admin_conn):
    tables, columns = grants(admin_conn, MASKER)
    assert tables == []
    assert columns == sorted(
        [("candidates", c, "SELECT") for c in ("id", "full_name", "email", "phone", "email_norm", "phone_norm", "cv_text")]
        + [("candidate_sources", c, "SELECT") for c in ("candidate_id", "email", "phone", "email_norm", "phone_norm")]
        + [("hires", c, "SELECT") for c in ("candidate_id", "national_id")])
    routines = admin_conn.execute(
        "select routine_name, privilege_type from information_schema.role_routine_grants where grantee = %s", (MASKER,)).fetchall()
    assert routines == [("guest_link_candidates", "EXECUTE")]


def test_guest_link_candidates_is_a_locked_down_definer_function(admin_conn):
    """AC-09-25 (Hoang, C-09-001 STOP), read from the catalog."""
    row = admin_conn.execute(
        "select p.prosecdef, pg_get_userbyid(p.proowner), p.proconfig, p.provolatile, p.pronargs, p.proretset, "
        "p.prorettype::regtype::text, p.proallargtypes, "
        "exists (select 1 from aclexplode(p.proacl) a where a.grantee = 0) "
        "from pg_proc p where p.proname = 'guest_link_candidates' and p.pronamespace = 'public'::regnamespace").fetchone()
    assert row is not None, "migration 012 creates guest_link_candidates()"
    definer, owner, config, volatility, nargs, returns_set, returns, out_args, public_execute = row
    assert definer, "security definer"
    table_owner = admin_conn.execute("select tableowner from pg_tables where tablename = 'candidates'").fetchone()[0]
    assert owner == table_owner == "pragmati_owner", "owned by the tables' owner"
    assert admin_conn.execute("select rolsuper from pg_roles where rolname = %s", (owner,)).fetchone()[0] is False
    assert config == ["search_path=public, pg_temp"], "a fixed search_path, pg_temp last (Hoang, C-09-002 STOP)"
    assert volatility == "s" and nargs == 0, "stable, no argument: the link id comes from the masker's own setting"
    assert (returns_set, returns, out_args) == (True, "uuid", None), "returns candidate ids only, no other column"
    assert public_execute is False, "execute is revoked from public"
    may_execute = {name for (name,) in admin_conn.execute(
        "select rolname from pg_roles where not rolsuper and rolname <> %s "
        "and has_function_privilege(oid, 'guest_link_candidates()', 'EXECUTE')", (owner,))}
    assert may_execute == {MASKER}, f"only the masker may execute it, not {sorted(may_execute - {MASKER})}"


@pytest.mark.parametrize("role", [GUEST, "pragmati_app"])
def test_guest_and_app_roles_cannot_execute_guest_link_candidates(seeded_db, role):
    """AC-09-23 (Hoang, C-09-001 STOP): a permission error, not just an empty answer."""
    with connect(guest_dsn if role == GUEST else app_dsn, role) as conn:
        conn.execute("select set_config('app.tenant_id', 'silico', false)")
        assert denied(conn, "select * from guest_link_candidates()"), f"{role} may execute guest_link_candidates()"


# AC-09-24 (Hoang, C-09-001 STOP): no raw text for a candidate on another link, in another tenant, or on a revoked or an
# expired link. Each case first reads the same row where the case doesn't apply (the control), so it can't pass empty.


def raw_text(m, candidate_id: str) -> list:
    return (m.execute("select full_name, email, phone, email_norm, phone_norm, cv_text from candidates where id = %s",
                      (candidate_id,)).fetchall()
            + m.execute("select email, phone, email_norm, phone_norm from candidate_sources where candidate_id = %s",
                        (candidate_id,)).fetchall()
            + m.execute("select national_id from hires where candidate_id = %s", (candidate_id,)).fetchall())


def _another_link(admin, w):
    d = w["d"]  # on link 3 only (same pod as link 1)
    return ("silico", "pod-a", w["l3"]["link_id"], d), [("silico", "pod-a", w["l1"]["link_id"], d)]


def _another_tenant(admin, w):
    cb = w["s4"]["candidate_ids"][0]  # Carbon Bank's, on link 5
    return (("carbon_bank", "cb-ta", w["l5"]["link_id"], cb),
            [("silico", "pod-a", w["l1"]["link_id"], cb),           # link 1's context: another tenant's candidate
             ("carbon_bank", "cb-ta", w["l1"]["link_id"], w["a"]),  # another tenant's context naming link 1
             ("silico", "pod-a", w["l5"]["link_id"], cb)])          # this tenant's context naming the other tenant's link


def _revoked(admin, w):
    admin.execute("update guest_links set revoked_at = now() where id = %s", (w["l1"]["link_id"],))
    return None, [("silico", "pod-a", w["l1"]["link_id"], w["b"])]


def _expired(admin, w):
    age_link(admin, w["l1"]["link_id"])
    return None, [("silico", "pod-a", w["l1"]["link_id"], w["b"])]


@pytest.mark.parametrize("case", [_another_link, _another_tenant, _revoked, _expired],
                         ids=["another_link", "another_tenant", "revoked", "expired"])
def test_masker_reads_no_raw_text(fresh_db, admin_conn, case):
    w = build_world(admin_conn)
    with masker_conn_for("silico", "pod-a", w["l1"]["link_id"]) as m:  # control for revoked / expired: B, with a hire
        assert len(raw_text(m, w["b"])) >= 2, "control: link 1 reads B's raw values while it is valid"
    control, refused = case(admin_conn, w)
    if control:
        with masker_conn_for(*control[:3]) as m:
            assert raw_text(m, control[3]), f"control: {control} reads its own candidate"
    for tenant_id, pod_id, link_id, candidate_id in refused:
        with masker_conn_for(tenant_id, pod_id, link_id) as m:
            assert raw_text(m, candidate_id) == [], (tenant_id, pod_id, link_id, candidate_id)


def test_every_granted_table_has_a_restrictive_policy_for_its_role_only(admin_conn):
    policies = admin_conn.execute(
        "select tablename, policyname, permissive, roles::text[], cmd from pg_policies where schemaname = 'public'").fetchall()
    for role, prefix, tables in ((GUEST, "guest_", {"guest_links", "shortlists", "shortlist_items", "shortlist_decisions",
                                                    "interviews", "interview_slots", "interview_client_feedback",
                                                    "candidates", "events"}),
                                 (MASKER, "masker_", {"candidates", "candidate_sources", "hires"})):
        restrictive = {t for t, name, perm, roles, _ in policies
                       if perm == "RESTRICTIVE" and roles == [role] and name.startswith(prefix)}
        assert restrictive == tables, f"{role}: restrictive policies on {sorted(restrictive)}, expected {sorted(tables)}"
    own_row = [(name, roles) for t, name, perm, roles, _ in policies if t == "guest_links" and perm == "PERMISSIVE" and roles == [GUEST]]
    assert len(own_row) == 1, "one permissive own-row policy on guest_links for the guest only"
    assert {cmd for t, name, perm, roles, cmd in policies if roles == [MASKER]} == {"SELECT"}


@pytest.mark.parametrize("role", [GUEST, MASKER])
def test_guest_and_masker_roles_are_not_privileged(admin_conn, role):
    row = admin_conn.execute(
        "select rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolcanlogin from pg_roles where rolname = %s", (role,)).fetchone()
    assert row == (False, False, False, False, True)
    assert admin_conn.execute("select count(*) from pg_tables where tableowner = %s", (role,)).fetchone()[0] == 0


def _users_of(pattern: str) -> set[str]:
    return {p.relative_to(ROOT).as_posix() for p in (ROOT / "app").rglob("*.py")
            if re.search(pattern, p.read_text(encoding="utf-8"))}


def test_only_the_guest_routes_use_the_guest_role():
    assert _users_of(r"\bguest_(tx|dsn)\b") == {"app/settings.py", "app/db/session.py", "app/web/guest.py"}


def test_only_masking_uses_the_masker_role():
    assert _users_of(r"\bmasker_(tx|dsn)\b") == {"app/settings.py", "app/db/session.py", "app/core/masking.py"}


def test_guest_tx_and_masker_tx_connect_as_their_roles(fresh_db, admin_conn):
    from app.db.session import guest_tx, masker_tx
    from app.core import shortlists

    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1)), mint=False)
    with guest_tx("silico", link["link_id"]) as conn:
        assert conn.execute("select current_user, current_setting('app.role'), current_setting('app.guest_link_id'), "
                            "current_setting('app.pod_id', true)").fetchone() == (GUEST, "guest", link["link_id"], "")
        assert shortlists.check_link(conn, link["sha256"]) == "ok"  # sets the pod from the link row
        assert conn.execute("select current_setting('app.pod_id')").fetchone()[0] == "pod-a"
    with masker_tx("silico", "pod-a", link["link_id"]) as conn:
        assert conn.execute("select current_user, current_setting('app.role'), current_setting('app.guest_link_id'), "
                            "current_setting('app.pod_id')").fetchone() == (MASKER, "masker", link["link_id"], "pod-a")


# mask(purpose="guest") through the masker (FR-09-16) -------------------------------------------------------------------


def masker_backends(admin) -> int:
    return admin.execute("select count(*) from pg_stat_activity where usename = %s", (MASKER,)).fetchone()[0]


def test_guest_mask_reads_through_the_masker_and_matches_the_sharers_preview(fresh_db, admin_conn):
    from app.config.tenants import masking_profile
    from app.core import masking
    from app.db.session import guest_tx, tenant_tx
    from app.core import shortlists
    from app.web.auth import Persona

    a = standard_candidates(admin_conn, "silico", 1)[0]
    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", [a]), mint=False)
    with tenant_tx(Persona("silico_pod_a", "silico", "pod-a", "recruiter")) as conn:
        expected = masking.mask(conn, a, purpose="preview", profile=masking_profile("silico"))
    with guest_tx("silico", link["link_id"]) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "ok"  # sets the pod from the link row
        got = masking.mask(conn, a, purpose="guest", profile=masking_profile("silico"))
    assert isinstance(got, masking.Masked) and got.text == expected.text
    assert masker_backends(admin_conn) == 0, "mask() closed its masker connection"
    ctx, props = admin_conn.execute(
        "select tenant_context, properties from events where event_name = 'cv_masked' order by id desc limit 1").fetchone()
    assert props["purpose"] == "guest" and props["candidate_id"] == a
    assert ctx.get("guest_link_id") == link["link_id"] and ctx["role"] == "guest", "written on the guest's connection"


def test_guest_mask_refuses_off_link_revoked_and_no_link(fresh_db, admin_conn):
    from app.config.tenants import masking_profile
    from app.core import masking
    from app.db.session import guest_tx, tenant_tx
    from app.core import shortlists
    from app.web.auth import Persona

    a, d = standard_candidates(admin_conn, "silico", 2)
    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", [a]), mint=False)
    before = admin_conn.execute("select count(*) from events where event_name like 'cv_mask%%'").fetchone()[0]
    with guest_tx("silico", link["link_id"]) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "ok"  # sets the pod from the link row
        with pytest.raises(masking.CandidateNotVisible):
            masking.mask(conn, d, purpose="guest", profile=masking_profile("silico"))
    admin_conn.execute("update guest_links set revoked_at = now() where id = %s", (link["link_id"],))
    with guest_tx("silico", link["link_id"]) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "gone"  # sets the pod from the link row
        with pytest.raises(masking.CandidateNotVisible):
            masking.mask(conn, a, purpose="guest", profile=masking_profile("silico"))
    with tenant_tx(Persona("silico_pod_a", "silico", "pod-a", "recruiter")) as conn:  # no app.guest_link_id at all
        with pytest.raises(masking.CandidateNotVisible):
            masking.mask(conn, a, purpose="guest", profile=masking_profile("silico"))
    assert masker_backends(admin_conn) == 0
    assert admin_conn.execute("select count(*) from events where event_name like 'cv_mask%%'").fetchone()[0] == before


# emit(): guest_link_id only in a guest transaction (FR-09-10) ---------------------------------------------------------


def test_emit_tenant_context_is_unchanged_outside_a_guest_transaction(fresh_db, app_conn, admin_conn):
    from app.core.events import emit

    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-a", "recruiter")
        event_id = emit(app_conn, "pool_search", "pytest", {"results": 1})
    ctx = admin_conn.execute("select tenant_context from events where id = %s", (event_id,)).fetchone()[0]
    assert ctx == {"tenant_id": "silico", "pod_id": "pod-a", "role": "recruiter"}


def test_emit_in_a_guest_transaction_carries_the_link(fresh_db, admin_conn):
    from app.core.events import emit
    from app.db.session import guest_tx
    from app.core import shortlists

    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1)), mint=False)
    with guest_tx("silico", link["link_id"]) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "ok"  # sets the pod from the link row
        event_id = emit(conn, "pool_search", "pytest", {"results": 1})
    ctx = admin_conn.execute("select tenant_context from events where id = %s", (event_id,)).fetchone()[0]
    assert ctx == {"tenant_id": "silico", "pod_id": "pod-a", "role": "guest", "guest_link_id": link["link_id"]}



# Hoang's C-09-002 STOP fixes -----------------------------------------------------------------------------------------
# 1. guest_link_candidates() reads the real tables, never a look-alike in pg_temp. Its search_path is "public, pg_temp"
#    (pg_temp last; left out, pg_temp would be searched first) and every table in its body is schema-qualified.


def _plant_link(m, w):
    """A temp guest_links with link 1's id pointing at shortlist 2, whose only candidate is D (off link 1)."""
    m.execute("create temp table guest_links (id uuid, shortlist_id uuid, revoked_at timestamptz, expires_at timestamptz)")
    m.execute("insert into guest_links values (%s, %s, null, now() + interval '1 hour')",
              (w["l1"]["link_id"], w["s2"]["shortlist_id"]))
    m.execute("grant select on pg_temp.guest_links to public")  # so a definer function resolving to it could read it
    return "guest_links"


def _plant_item(m, w):
    """A temp shortlist_items putting D on link 1's shortlist."""
    m.execute("create temp table shortlist_items (shortlist_id uuid, candidate_id uuid, removed_at timestamptz)")
    m.execute("insert into shortlist_items values (%s, %s, null)", (w["s1"]["shortlist_id"], w["d"]))
    m.execute("grant select on pg_temp.shortlist_items to public")
    return "shortlist_items"


@pytest.mark.parametrize("plant", [_plant_link, _plant_item], ids=["guest_links", "shortlist_items"])
def test_guest_link_candidates_ignores_a_planted_temp_table(fresh_db, admin_conn, plant):
    w = build_world(admin_conn)
    with masker_conn_for("silico", "pod-a", w["l1"]["link_id"]) as m:
        table = plant(m, w)
        assert m.execute(f"select count(*) from pg_temp.{table}").fetchone()[0] == 1, "the masker planted its row"
        # The link's active items: A, B and the L9 one (the tier rule on candidates hides L9, not the function); never D.
        assert ids(m, "select * from guest_link_candidates()") == {w["a"], w["b"], w["l9"]}, "the function read the temp table"
        assert ids(m, "select id from candidates") == {w["a"], w["b"]}, "D is off link 1"


def test_only_the_owner_may_create_in_schema_public(admin_conn):
    """No role but pragmati_owner (superusers aside) may create objects in public, so nobody can put a look-alike table
    or function there either. PUBLIC has no CREATE (prepare_schema revokes all from it)."""
    creators = {name for (name,) in admin_conn.execute(
        "select rolname from pg_roles where not rolsuper and has_schema_privilege(oid, 'public', 'CREATE')")}
    assert creators == {"pragmati_owner"}
    assert admin_conn.execute(
        "select count(*) from pg_namespace n, aclexplode(n.nspacl) a "
        "where n.nspname = 'public' and a.grantee = 0").fetchone()[0] == 0, "PUBLIC has no right on schema public"


# 2. The app role (the sharer) updates only the columns that change: a link's revoked_at, an item's removed_at.

ROW_09_TABLES = {"shortlists", "shortlist_items", "guest_links", "shortlist_decisions"}


def test_app_role_grants_on_row_09_tables_are_exactly_these(admin_conn):
    tables, columns = grants(admin_conn, "pragmati_app")
    assert [t for t in tables if t[0] in ROW_09_TABLES] == [
        ("guest_links", "INSERT"), ("guest_links", "SELECT"), ("shortlist_decisions", "SELECT"),
        ("shortlist_items", "INSERT"), ("shortlist_items", "SELECT"), ("shortlists", "INSERT"), ("shortlists", "SELECT")]
    assert [c for c in columns if c[0] in ROW_09_TABLES] == [
        ("guest_links", "revoked_at", "UPDATE"), ("shortlist_items", "removed_at", "UPDATE"), ("shortlists", "updated_at", "UPDATE")]


@pytest.mark.parametrize("sql", [
    "update guest_links set expires_at = created_at + interval '24 hours' where id = %s",  # 72 h -> 24 h passes the check
    "update guest_links set token_sha256 = sha256('planted'::bytea) where id = %s",
], ids=["expires_at", "token_sha256"])
def test_app_role_cannot_update_a_links_expiry_or_hash(fresh_db, admin_conn, app_conn, sql):
    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1)),
                     mint=False)
    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-a", "recruiter")
        assert not denied(app_conn, "update guest_links set revoked_at = now() where id = %s", (link["link_id"],)), \
            "control: the sharer may revoke"
        assert not denied(app_conn, "update shortlist_items set removed_at = now() where id = %s", (link["item_ids"][0],)), \
            "control: the sharer may remove an item"
        assert denied(app_conn, sql, (link["link_id"],))


def test_app_role_locks_a_shortlist_and_updates_only_updated_at(fresh_db, admin_conn, app_conn):
    """Hoang, C-09-002 STOP: UPDATE (updated_at) exists so the shortlist row can be locked (FOR UPDATE needs an UPDATE grant on
    some column) through lock_for_update. Every other column, read from the catalog so a new one is covered, is refused."""
    sid = make_shortlist(admin_conn, "silico", "pod-a", standard_candidates(admin_conn, "silico", 1))["shortlist_id"]
    others = [r[0] for r in admin_conn.execute(
        "select column_name from information_schema.columns where table_schema = 'public' and table_name = 'shortlists' "
        "and column_name <> 'updated_at' order by 1")]
    assert others, "the catalog lists the other columns"
    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-a", "recruiter")
        assert not denied(app_conn, "select id from shortlists where id = %s for update", (sid,)), "the lock is allowed"
        assert not denied(app_conn, "update shortlists set updated_at = now() where id = %s", (sid,))
        refused = [c for c in others if denied(app_conn, f"update shortlists set {c} = {c} where id = %s", (sid,))]
    assert refused == others, f"pragmati_app may update {sorted(set(others) - set(refused))}"


# 3. mask() opens the masker connection only for purpose="guest"; every internal purpose reads through the caller's.


def test_mask_opens_the_masker_only_for_guests(fresh_db, admin_conn, monkeypatch):
    from app.config.tenants import masking_profile
    from app.core import masking
    from app.core.events import MASK_PURPOSES
    from app.db import session
    from app.db.session import guest_tx, tenant_tx
    from app.core import shortlists
    from app.web.auth import Persona

    calls, real = [], session.masker_tx

    def spy(*args):
        calls.append(args)
        return real(*args)

    monkeypatch.setattr(session, "masker_tx", spy)  # masking.py imports it from the module at call time
    a = standard_candidates(admin_conn, "silico", 1)[0]
    link = make_link(admin_conn, make_shortlist(admin_conn, "silico", "pod-a", [a]), mint=False)
    with guest_tx("silico", link["link_id"]) as conn:
        assert shortlists.check_link(conn, link["sha256"]) == "ok"  # sets the pod from the link row
        assert isinstance(masking.mask(conn, a, purpose="guest", profile=masking_profile("silico")), masking.Masked)
    assert calls == [("silico", "pod-a", link["link_id"])], "guest: exactly one masker connection"
    internal = sorted(MASK_PURPOSES - {"guest"})
    assert internal == ["model", "preview"]
    for purpose in internal:
        calls.clear()
        with tenant_tx(Persona("silico_pod_a", "silico", "pod-a", "recruiter")) as conn:
            try:
                got = masking.mask(conn, a, purpose=purpose, profile=masking_profile("silico"))
            except masking.CandidateNotVisible:
                got = None
        assert calls == [], f"{purpose} opened the masker connection"
        assert isinstance(got, masking.Masked), purpose


# 4. Every DB role's password comes from the environment (settings), never from code or a migration.


def test_role_passwords_come_only_from_the_environment():
    sources = [*(ROOT / "app").rglob("*.py"), *(ROOT / "db" / "migrations").glob("*.sql")]
    assert len(sources) > 20
    for path in sources:
        text = path.read_text(encoding="utf-8")
        assert "_dev_only" not in text, f"{path.relative_to(ROOT)} holds a dev password"
        assert not re.search(r"password\s+'", text, re.IGNORECASE), f"{path.relative_to(ROOT)} sets a password literal"
    settings_src = (ROOT / "app" / "settings.py").read_text(encoding="utf-8")
    for var in ("APP", "SIM", "WORKER", "INTEGRATION", "GUEST", "MASKER"):
        assert f'os.environ["{var}_DB_PASSWORD"]' in settings_src, f"{var}_DB_PASSWORD read from the environment, no default"
