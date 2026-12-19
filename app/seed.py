"""Seed the database.

    python -m app.seed           apply pending migrations; load the seed only if the DB is empty
                                 (the `init` service runs this on every start, so a restart keeps data)
    python -m app.seed --reset   wipe the schema, migrate, and load the seed again (deliberate only)
    python -m app.seed --reset-hires
                                 clear only the hand-off data (hires, their outbox rows, the PeopleCore simulator's
                                 received hires), set the payroll lock back to auto and restore the 3 seeded hires;
                                 imports, notes and events stay, so it is safe between clinic participants
    python -m app.seed --demo-pack [--start-runs]
                                 add the demo cases pack (fixtures/demo/demo_pack.json) to a seeded DB, once; with
                                 --start-runs (hosted demo only) also start one screening run per tenant, as Start does

All data comes from fixtures/seed/*.json, written by scripts/make_fixtures.py. Every value is fake.
The seed connects as the postgres superuser: it writes both tenants' rows and the simulator
tables, which no request-serving role is allowed to do.
"""

import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from app import settings
from app.core.events import emit
from app.core.identity import normalize_email, normalize_phone
from app.db import migrate

SEED_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "seed"
DEMO_PACK = SEED_DIR.parent / "demo" / "demo_pack.json"
PACK_MARKER = "demo-pack:"
PACK_SKILLS = {"carbon_bank": "Corporate Lending", "silico": "Spring Boot"}
PACK_TITLES = {"carbon_bank": "Corporate Credit Director", "silico": "Principal Java Architect"}
PACK_RECRUITERS = {"carbon_bank": ("cb_recruiter", "cb-ta"), "silico": ("silico_pod_a", "pod-a")}

POD_NOTES = [
    ("carbon_bank", "cb-ta", "CONFIDENTIAL CB Talent: exec offer band for the Treasury head is under review, do not share."),
    ("silico", "pod-a", "CONFIDENTIAL Pod A: client budget 9k/mo"),
    ("silico", "pod-b", "CONFIDENTIAL Pod B: client may cut the team by 2 in Q1"),
    ("silico", "pod-c", "CONFIDENTIAL Pod C: client budget 6.5k/mo, renewal at risk"),
]


def load(name: str) -> dict:
    return json.loads((SEED_DIR / name).read_text(encoding="utf-8"))


def insert_candidate(conn, tenant_id, person, *, tier="standard", seniority=None,
                     availability=None, available_from=None) -> str:
    """Insert one candidate: contacts as entered plus their normalized copies. Returns its id."""
    return conn.execute(
        """
        insert into candidates (tenant_id, full_name, email, phone, email_norm, phone_norm, skills,
                                seniority, cv_text, availability, available_from, confidentiality_tier,
                                consent_at, consent_source)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), 'seed')
        returning id
        """,
        (
            tenant_id,
            person["name"],
            person.get("email") or None,
            person.get("phone") or None,
            normalize_email(person.get("email")),
            normalize_phone(person.get("phone")),
            person["skills"],
            seniority,
            person["cv"],
            availability,
            available_from,
            tier,
        ),
    ).fetchone()[0]


def insert_source(conn, tenant_id, candidate_id, board, person, external_ref=None) -> None:
    """One candidate_sources row. It keeps the contacts as that source gave them plus the normalized
    copies, because dedupe matches against every email and phone ever seen for a candidate."""
    conn.execute(
        """
        insert into candidate_sources (tenant_id, candidate_id, board, external_ref, email, phone, email_norm, phone_norm)
        values (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            tenant_id,
            candidate_id,
            board,
            external_ref,
            person.get("email") or None,
            person.get("phone") or None,
            normalize_email(person.get("email")),
            normalize_phone(person.get("phone")),
        ),
    )


def insert_seed_hires(conn, data: dict, pool_ids: list) -> None:
    """The three accepted offers (valid, bad CCCD, payroll-lock demo), for the seeded pool people."""
    for h in data["hires"]:
        conn.execute(
            """
            insert into hires (tenant_id, pod_id, candidate_id, national_id, branch_code, start_date, status)
            values ('carbon_bank', 'cb-ta', %s, %s, %s, current_date + %s::int, 'accepted')
            """,
            (pool_ids[h["pool_index"]], h["national_id"], h["branch_code"], h["start_in_days"]),
        )


def seed_carbon_bank(conn) -> None:
    data = load("carbon_bank.json")
    t = "carbon_bank"
    for b in data["branches"]:
        conn.execute("insert into branches (tenant_id, code, name) values (%s, %s, %s)", (t, b["code"], b["name"]))

    pool_ids = []
    for person in data["pool"]:
        cid = insert_candidate(conn, t, person)
        insert_source(conn, t, cid, "seed", person)
        pool_ids.append(cid)

    l9 = insert_candidate(conn, t, data["exec_band_L9"], tier="exec_band_L9")
    insert_source(conn, t, l9, "seed", data["exec_band_L9"])

    insert_seed_hires(conn, data, pool_ids)

    for w in data["peoplecore_workers"]:
        conn.execute(
            "insert into sim_peoplecore_workers (national_id, full_name, branch_code) values (%s, %s, %s)",
            (w["national_id"], w["name"], w["branch_code"]),
        )
    conn.execute(
        "insert into sim_settings (key, value) values ('payroll_lock_override', %s)", (Jsonb("auto"),)
    )
    # PeopleCore's own branch list (the simulator's role can't read `branches`).
    conn.execute(
        "insert into sim_settings (key, value) values ('peoplecore_branches', %s) on conflict (key) do nothing",
        (Jsonb([b["code"] for b in data["branches"]]),),
    )


def seed_silico(conn) -> None:
    data = load("silico.json")
    t = "silico"
    by_erp_id = {}
    for e in data["engineers"]:
        cid = insert_candidate(
            conn, t, e,
            seniority=e["seniority"],
            availability=e["availability"],
            available_from=date.today() if e["availability"] == "available" else None,
        )
        insert_source(conn, t, cid, "bench_erp", e, external_ref=e["erp_id"])
        conn.execute(
            """
            insert into sim_bench_engineers (erp_id, full_name, skills, seniority, current_client, rolloff_date)
            values (%s, %s, %s, %s, %s, current_date + %s::int)
            """,
            (e["erp_id"], e["name"], e["skills"], e["seniority"], e["current_client"], e["rolloff_in_days"]),
        )
        by_erp_id[e["erp_id"]] = cid

    for s in data["submittals"]:
        conn.execute(
            """
            insert into submittals (tenant_id, candidate_id, pod_id, status, contacted_at)
            values (%s, %s, %s, 'active', now() - make_interval(days => %s))
            """,
            (t, by_erp_id[s["erp_id"]], s["pod_id"], s["contacted_days_ago"]),
        )


SIM_SEATS = [  # row 10: seats the Bench ERP simulator can Send; nothing reaches the ATS until someone presses it
    ("ERP-SEAT-0001", "pod-a", "Senior Go engineer", 2),
    ("ERP-SEAT-0002", "pod-b", "QA automation engineer", 1),
]


def seed_sim_seats(conn) -> None:
    if conn.execute("select to_regclass('sim_bench_seats')").fetchone()[0] is None:
        return  # under the migration ceiling (013 not applied yet)
    for seat_id, pod_id, title, headcount in SIM_SEATS:
        conn.execute("insert into sim_bench_seats (seat_id, pod_id, title, headcount, event_id)"
                     " values (%s, %s, %s, %s, gen_random_uuid())", (seat_id, pod_id, title, headcount))


SEED_REQUISITIONS = [  # row 10: (title, headcount, branch, steps already approved), Carbon Bank's two
    ("Teller, Hai Phong branch", 2, "CB-HN-01", []),
    ("Relationship manager, SME", 1, "CB-HN-01", ["branch"]),
]
APPROVER_LOGINS = {"branch": "pragmati_branch_approver", "hq_risk": "pragmati_risk_approver"}


def seed_requisitions(conn) -> None:
    """Two Carbon Bank requisitions, written as the real roles (the actor triggers set the requester and decider from the
    login role, and refuse the superuser deciding on a requisition it made): the app role creates, the branch role approves."""
    if conn.execute("select to_regclass('requisitions')").fetchone()[0] is None:
        return  # under the migration ceiling (013 not applied yet)

    for title, headcount, branch, approved in SEED_REQUISITIONS:
        as_role(conn, "pragmati_app", "recruiter")
        rid = conn.execute(
            "insert into requisitions (tenant_id, pod_id, title, headcount, branch_code, source, status)"
            " values ('carbon_bank', 'cb-ta', %s, %s, %s, 'app', 'pending_approval') returning id", (title, headcount, branch),
        ).fetchone()[0]
        for step in approved:
            as_role(conn, APPROVER_LOGINS[step], step)
            conn.execute("insert into requisition_decisions (tenant_id, pod_id, requisition_id, step, decision)"
                         " values ('carbon_bank', 'cb-ta', %s, %s, 'approve')", (rid, step))
    conn.execute("reset role")


def as_role(conn, role, app_role, tenant="carbon_bank", pod="cb-ta"):
    """Act as a real DB role with a tenant context, for the rest of the transaction (until `reset role`)."""
    conn.execute(f"set local role {role}")
    conn.execute("select set_config('app.tenant_id', %s, true), set_config('app.pod_id', %s, true), "
                 "set_config('app.role', %s, true)", (tenant, pod, app_role))


def seed_pod_notes(conn) -> None:
    for tenant_id, pod_id, body in POD_NOTES:
        conn.execute(
            "insert into pod_notes (tenant_id, pod_id, body) values (%s, %s, %s)", (tenant_id, pod_id, body)
        )


def read_ledger() -> dict | None:
    """The spend ledger row as a dict (columns vary with the migration level), or None before migration 015."""
    try:
        conn = psycopg.connect(settings.admin_dsn())
    except psycopg.OperationalError:
        return None  # no database yet: nothing was spent
    with conn:
        if conn.execute("select to_regclass('public.scoring_ledger')").fetchone()[0] is None:
            return None
        row = conn.execute("select to_jsonb(l) from scoring_ledger l where id = 1").fetchone()
        return row[0] if row else None


def restore_ledger(kept: dict) -> None:
    """--reset wipes the schema, but the money was really spent (SPEC-22 FR-22-04): the total comes back with any open
    holds counted as spent (fail closed), and today's figure with its day where the new schema has them."""
    with psycopg.connect(settings.admin_dsn()) as conn:
        spent = Decimal(str(kept["spent_usd"])) + Decimal(str(kept["reserved_usd"]))
        conn.execute("update scoring_ledger set spent_usd = %s, reserved_usd = 0 where id = 1", (spent,))
        has_day = conn.execute("select count(*) = 2 from information_schema.columns where table_name = 'scoring_ledger' "
                               "and column_name in ('day_ict', 'day_usd')").fetchone()[0]
        if has_day and "day_ict" in kept:
            conn.execute("update scoring_ledger set day_ict = %s, day_usd = %s where id = 1",
                         (kept["day_ict"], Decimal(str(kept["day_usd"]))))
    print(f"reset: spend ledger kept (spent {spent} USD)")


def run(reset: bool = False) -> None:
    kept = read_ledger() if reset else None
    applied = migrate.migrate(reset=reset)
    if kept:
        restore_ledger(kept)
    print(f"migrations applied: {applied or 'none pending'}")
    with psycopg.connect(settings.admin_dsn()) as conn:
        if conn.execute("select exists (select 1 from candidates)").fetchone()[0]:
            print("seed: database already has data, nothing loaded (use --reset to wipe and reload)")
            return
        with conn.transaction():
            seed_carbon_bank(conn)
            seed_silico(conn)
            seed_sim_seats(conn)
            seed_requisitions(conn)
            seed_pod_notes(conn)
        counts = {
            t: conn.execute(f"select count(*) from {t}").fetchone()[0]
            for t in ("candidates", "hires", "submittals", "pod_notes", "sim_bench_engineers")
        }
        print(f"seed loaded: {counts}")


def reset_hires() -> None:
    """Clear only Carbon Bank's hand-off data, in one transaction, then restore the three seeded hires (FR-02-12).
    Candidates, imports, notes, submittals, the seeded PeopleCore workers and stored events are not touched.
    Silico's placements are never touched (Hoang, Dec 4, during C-03-002): deleting a placement would leave the engineer
    `placed` and other pods' submittals withdrawn, with no hire left to Cancel. The Silico reset is parked (ROADMAP-01).
    Prints counts only: no name or ID."""
    data = load("carbon_bank.json")
    with psycopg.connect(settings.admin_dsn()) as conn, conn.transaction():
        pool_ids = []
        for person in data["pool"]:
            found = conn.execute(
                "select id from candidates where tenant_id = 'carbon_bank' and full_name = %s", (person["name"],)
            ).fetchall()
            if len(found) != 1:
                raise SystemExit("reset-hires: the seeded pool people are not in the database (run --reset first)")
            pool_ids.append(found[0][0])
        if conn.execute("select 1 from offers where tenant_id = 'carbon_bank' and hire_id is not null limit 1").fetchone():
            raise SystemExit("reset-hires: an accepted Carbon Bank offer points at a hire; run --reset instead "
                             "(it wipes everything)")  # FIX-07: the offer's foreign key would fail the delete
        # Carbon Bank only: a hire's outbox row, then the hires; the PeopleCore simulator's workers that came from a
        # hand-off (hire_ref set; only Carbon Bank hands off to PeopleCore).
        outbox = conn.execute(
            "delete from outbox where kind = 'hire.handoff' and tenant_id = 'carbon_bank'").rowcount
        hires = conn.execute("delete from hires where tenant_id = 'carbon_bank'").rowcount
        workers = conn.execute("delete from sim_peoplecore_workers where hire_ref is not null").rowcount
        conn.execute(
            "insert into sim_settings (key, value) values ('payroll_lock_override', %s) "
            "on conflict (key) do update set value = excluded.value",
            (Jsonb("auto"),),
        )
        insert_seed_hires(conn, data, pool_ids)
        # Row 16: the fake model's fault plan is global (both tenants); every reset leaves "No fault" (--reset re-migrates).
        conn.execute("update sim_openrouter_faults set kind = 'none', remaining = 0 where id = 1")
        if conn.execute("select to_regclass('public.sim_board_faults') is not null").fetchone()[0]:
            conn.execute("delete from sim_board_faults")
        # A marker in the event log: the console shows only what came after the latest one (nothing is deleted).
        # emit() reads the tenant from the session settings, so set them for this transaction.
        conn.execute("select set_config('app.tenant_id', 'carbon_bank', true), set_config('app.pod_id', '', true), "
                     "set_config('app.role', 'admin', true)")
        emit(conn, "demo_reset", "seed_reset_hires", {"hires": hires, "outbox_rows": outbox, "workers": workers})
    print(f"reset-hires: removed {hires} hires, {outbox} outbox rows, {workers} simulator workers; "
          f"lock set to auto; fault plan cleared; {len(data['hires'])} seeded hires restored; demo_reset event written")


def _check_pack(data: dict) -> None:
    """Refuse a malformed pack before writing anything: every key the loader reads, the selection skill on some case per
    tenant, and no hand-written result (score, band, quote) anywhere."""
    def keys(v):
        if isinstance(v, dict):
            for k, x in v.items():
                yield k.lower()
                yield from keys(x)
        elif isinstance(v, list):
            for x in v:
                yield from keys(x)
    bad = set(keys(data)) & {"score", "scores", "band", "bands", "quote", "quotes", "per_criterion", "result", "results"}
    if bad:
        raise SystemExit(f"demo pack: refused, the file holds result keys {sorted(bad)}")
    try:
        for tenant, skill in PACK_SKILLS.items():
            req, people = data[tenant]["requisition"], data[tenant]["candidates"]
            assert req["title"] == PACK_TITLES[tenant] and req["criteria"]
            for p in people:
                assert {"case", "name", "email", "phone", "skills", "seniority", "cv"} <= set(p)
            assert any(skill in p["skills"] for p in people)
        for s in data["silico"].get("submittals", []):
            assert {"case", "pod_id", "contacted_days_ago"} <= set(s)
    except (AssertionError, KeyError, TypeError):
        raise SystemExit("demo pack: refused, fixtures/demo/demo_pack.json is malformed (rebuild it with "
                         "scripts/build_demo_pack.py)") from None


def _insert_pack(conn, data: dict) -> dict:
    """Candidates and sources as superuser; requisitions through the real roles; submittals. One transaction (the caller's)."""
    ids = {}
    for tenant in PACK_SKILLS:
        for p in data[tenant]["candidates"]:
            ids[p["case"]] = insert_candidate(conn, tenant, p, seniority=p["seniority"], availability=p.get("availability"),
                                              available_from=p.get("available_from"))
            insert_source(conn, tenant, ids[p["case"]], "seed", p, external_ref=PACK_MARKER + p["case"])
    submittals = data["silico"].get("submittals", [])
    for s in submittals:
        conn.execute("insert into submittals (tenant_id, candidate_id, pod_id, status, contacted_at)"
                     " values ('silico', %s, %s, 'active', now() - make_interval(days => %s))",
                     (ids[s["case"]], s["pod_id"], s["contacted_days_ago"]))

    # Carbon Bank: created by the app role, approved by branch then hq_risk (the trigger opens it), criteria by the app.
    cb = data["carbon_bank"]["requisition"]
    as_role(conn, "pragmati_app", "recruiter")
    rid = conn.execute(
        "insert into requisitions (tenant_id, pod_id, title, headcount, branch_code, source, status)"
        " values ('carbon_bank', 'cb-ta', %s, %s, %s, 'app', 'pending_approval') returning id",
        (cb["title"], cb.get("headcount", 1), cb["branch_code"])).fetchone()[0]
    for step in ("branch", "hq_risk"):
        as_role(conn, APPROVER_LOGINS[step], step)
        conn.execute("insert into requisition_decisions (tenant_id, pod_id, requisition_id, step, decision)"
                     " values ('carbon_bank', 'cb-ta', %s, %s, 'approve')", (rid, step))
    conn.execute("update requisitions set status = 'open', opened_at = clock_timestamp() where id = %s", (rid,))  # as decide() does
    as_role(conn, "pragmati_app", "recruiter")
    conn.execute("update requisitions set criteria = %s where id = %s", (cb["criteria"], rid))
    conn.execute("reset role")

    # Silico: open from the start, as open_from_seat writes an ERP seat.
    si = data["silico"]["requisition"]
    conn.execute(
        "insert into requisitions (tenant_id, pod_id, title, headcount, source, external_ref, status, opened_at, criteria)"
        " values ('silico', %s, %s, %s, 'erp', %s, 'open', clock_timestamp(), %s)",
        (si["pod_id"], si["title"], si.get("headcount", 1), PACK_MARKER + "si-req", si["criteria"]))
    return {tenant: {"candidates": len(data[tenant]["candidates"]), "requisitions": 1,
                     "submittals": len(data[tenant].get("submittals", []))} for tenant in PACK_SKILLS}


def _start_pack_runs() -> None:
    """One run per tenant through the same plan_run + start_run the Start button calls, as a recruiter (app role)."""
    from app.adapters import scoring
    from app.core import screening
    from app.db.session import tenant_tx
    from app.web.auth import Persona

    scorer = scoring.fallback() if settings.ai_scoring_live() else scoring.select()  # pre-runs never spend (SPEC-22 FR-22-10)
    for tenant, (key, pod) in PACK_RECRUITERS.items():
        with tenant_tx(Persona(key, tenant, pod, "recruiter")) as conn:
            rid = conn.execute("select id::text from requisitions where title = %s and status = 'open'",
                               (PACK_TITLES[tenant],)).fetchone()
            try:  # caught inside the transaction, so the refusal's event is committed
                plan = screening.plan_run(conn, rid[0], scorer, skill=PACK_SKILLS[tenant]) if rid else None
            except screening.Refused as exc:
                refused = exc.code
            else:
                refused = None if plan else "requisition_not_found"
                if plan:
                    screening.start_run(conn, plan, scorer)
        if refused:
            raise SystemExit(f"demo pack: {tenant} run refused ({refused})")
        print(f"demo pack: {tenant} run started ({len(plan.candidate_ids)} candidates, {scorer.model_code})")


def load_demo_pack(start_runs: bool = False) -> dict:
    """Load fixtures/demo/demo_pack.json into a seeded DB, all or nothing, once (marker: a `demo-pack:` source row).
    Never called by run(): the plain seed, --reset and init stay pack-free. Messages carry counts and codes only."""
    data = json.loads(DEMO_PACK.read_text(encoding="utf-8"))
    _check_pack(data)
    with psycopg.connect(settings.admin_dsn()) as conn:
        if not conn.execute("select exists (select 1 from candidates)").fetchone()[0]:
            raise SystemExit("demo pack: refused, the database has no seed (run python -m app.seed first)")
        if conn.execute("select exists (select 1 from candidate_sources where external_ref like %s)",
                        (PACK_MARKER + "%",)).fetchone()[0]:
            print("demo pack: already loaded, nothing changed")
            return {"status": "already_loaded"}
        try:
            with conn.transaction():
                per_tenant = _insert_pack(conn, data)
                for tenant, tenant_counts in per_tenant.items():  # one event per tenant, only its own counts
                    conn.execute("select set_config('app.tenant_id', %s, true), set_config('app.pod_id', '', true), "
                                 "set_config('app.role', 'admin', true)", (tenant,))
                    emit(conn, "demo_pack_loaded", "seed_demo_pack", tenant_counts)
        except psycopg.Error as exc:  # no value from the row: the class and the constraint only
            raise SystemExit(f"demo pack: not loaded, rolled back ({type(exc).__name__}"
                             f"{', ' + exc.diag.constraint_name if exc.diag.constraint_name else ''})") from None
    counts = {k: sum(c[k] for c in per_tenant.values()) for k in ("candidates", "requisitions", "submittals")}
    print(f"demo pack: loaded {counts['candidates']} candidates, {counts['requisitions']} requisitions, "
          f"{counts['submittals']} submittals")
    if start_runs:
        _start_pack_runs()
    return {"status": "loaded", **counts}


if __name__ == "__main__":
    if "--reset-hires" in sys.argv[1:]:
        reset_hires()
    elif "--demo-pack" in sys.argv[1:]:
        load_demo_pack(start_runs="--start-runs" in sys.argv[1:])
    else:
        run(reset="--reset" in sys.argv[1:])
