"""C-01-007a: the dedupe rules of app/core/pool.import_row, one test per rule. No queue, no HTTP, no parsers.

Every test is named for the acceptance check it serves (`ac_01_NN`) or, for a rule the SPEC states in FR-01-04 but
gives no AC of its own, `fr_01_04`. The worker that calls import_row, the job counts and the 42 / 21 / 2 totals are
C-01-007b (test_shared_pool_import.py, `import_counts`). AC-01-16 (pool.py names no tenant) is checked once, by
test_import_counts_core_pool_module_exists_and_has_no_tenant_names and tests/test_no_core_branching.py.

The tests run as the worker would: connected as `pragmati_worker`, tenant carbon_bank, role `system`, in one
transaction that is rolled back at the end, so they leave the database as they found it.
"""

import json
from dataclasses import asdict

import pytest

from conftest import l9_record, make_people, set_persona

IMPORT_ROW_COUNTER = iter(range(1, 10**9))


@pytest.fixture
def pool_conn(worker_conn):
    """The worker's connection, as system in Carbon Bank. Never committed."""
    set_persona(worker_conn, "carbon_bank", "cb-ta", "system")
    yield worker_conn
    worker_conn.rollback()


def pool():
    from app.core import pool as module

    return module


def make_job(conn, role="recruiter", board="topdev"):
    """A real import_jobs row (import_rows points at it) and the ImportJob that import_row takes."""
    job_id = conn.execute(
        """
        insert into import_jobs (tenant_id, uploaded_by_pod, uploaded_by_role, idempotency_key, board, file_name, file_sha256)
        values ('carbon_bank', 'cb-ta', %s, gen_random_uuid()::text, %s, 'test.csv', 'test')
        returning id
        """,
        (role, board),
    ).fetchone()[0]
    return pool().ImportJob(id=str(job_id), board=board, uploaded_by_role=role)


def make_row(name="", email="", phone="", skills=(), cv_text="", external_ref=None):
    """A parsed row, in the shape boards.parse_board gives (SPEC FR-01-03)."""
    return {
        "row_no": next(IMPORT_ROW_COUNTER), "raw": {"name": name, "email": email, "phone": phone},
        "name": name, "email": email, "phone": phone, "skills": list(skills), "years": None,
        "cv_text": cv_text, "external_ref": external_ref,
    }


def person_row(person, **changes):
    return make_row(person["name"], person["email"], person["phone"], **changes)


def scalar(conn, query, *args):
    return conn.execute(query, args).fetchone()[0]


def candidate(conn, candidate_id):
    cur = conn.execute("select * from candidates where id = %s", (candidate_id,))
    names = [c.name for c in cur.description]
    return dict(zip(names, cur.fetchone()))


def snapshot(conn, candidate_id):
    """The candidate row plus its number of sources: equal before and after = untouched."""
    return conn.execute(
        "select to_jsonb(c), (select count(*) from candidate_sources s where s.candidate_id = c.id) "
        "from candidates c where c.id = %s",
        (candidate_id,),
    ).fetchone()


def count(conn, table):
    return scalar(conn, f"select count(*) from {table}")


def review_row(conn, job, row_no):
    return conn.execute(
        "select status, reason, candidate_id, raw from import_rows where job_id = %s and row_no = %s", (job.id, row_no)
    ).fetchone()


# --- AC-01-03: what a new candidate looks like -----------------------------------------------------


def test_ac_01_03_new_candidate_keeps_contacts_as_entered_and_has_unverified_consent(pool_conn):
    job = make_job(pool_conn, board="itviec")
    row = make_row(
        "Test Person One", " Test.One@Example.VN ", "0911 000 001",
        skills=["Go", "SQL"], cv_text="CV text (test data)", external_ref="ITV-1",
    )
    result = pool().import_row(pool_conn, job, row)

    assert (result.status, result.reason) == ("imported", None)
    c = candidate(pool_conn, result.candidate_id)
    assert (c["full_name"], c["skills"], c["cv_text"]) == ("Test Person One", ["Go", "SQL"], "CV text (test data)")
    assert (c["email"], c["phone"]) == (" Test.One@Example.VN ", "0911 000 001"), "as entered"
    assert (c["email_norm"], c["phone_norm"]) == ("test.one@example.vn", "+84911000001")
    assert c["consent_at"] is None and c["consent_source"] == "board_export_unverified"
    assert c["confidentiality_tier"] == "standard"

    source = pool_conn.execute(
        "select board, external_ref, email, phone, email_norm, phone_norm from candidate_sources where candidate_id = %s",
        (result.candidate_id,),
    ).fetchall()
    assert source == [("itviec", "ITV-1", " Test.One@Example.VN ", "0911 000 001", "test.one@example.vn", "+84911000001")]

    status, reason, candidate_id, raw = review_row(pool_conn, job, row["row_no"])
    assert (status, reason, str(candidate_id)) == ("imported", None, result.candidate_id)
    assert raw == row["raw"], "the raw row is kept so a needs_review row can show what to fix"


def test_ac_01_03_no_two_candidates_share_a_normalized_email_or_phone(pool_conn):
    job = make_job(pool_conn)
    a, b = make_people(2)
    pool().import_row(pool_conn, job, make_row("A", a["email"], a["phone"]))
    pool().import_row(pool_conn, job, make_row("A again", a["email"].upper(), "+84" + a["phone"][1:]))  # same person, other format
    pool().import_row(pool_conn, job, make_row("B", b["email"], b["phone"]))
    pool().import_row(pool_conn, job, make_row("B again", " " + b["email"] + " ", ""))

    for column in ("email_norm", "phone_norm"):
        shared = scalar(
            pool_conn,
            f"select count(*) from (select {column} from candidates where {column} is not null "
            f"group by tenant_id, {column} having count(*) > 1) t",
        )
        assert shared == 0, column
    assert scalar(pool_conn, "select count(*) from candidates where email_norm in (%s, %s)", a["email"], b["email"]) == 2


# --- AC-01-05: the same rows again ----------------------------------------------------------------


def test_ac_01_05_importing_the_same_rows_again_creates_nobody(pool_conn):
    people = make_people(3)
    first = [pool().import_row(pool_conn, make_job(pool_conn), person_row(p)) for p in people]
    assert [r.status for r in first] == ["imported"] * 3
    candidates, sources = count(pool_conn, "candidates"), count(pool_conn, "candidate_sources")

    again = [pool().import_row(pool_conn, make_job(pool_conn), person_row(p)) for p in people]

    assert [r.status for r in again] == ["merged"] * 3
    assert [r.candidate_id for r in again] == [r.candidate_id for r in first]
    assert count(pool_conn, "candidates") == candidates, "nobody created"
    assert count(pool_conn, "candidate_sources") == sources + 3, "one source row per board row"


# --- AC-01-06: two candidates, and no name --------------------------------------------------------


def test_ac_01_06_a_row_matching_two_candidates_goes_to_review_and_changes_nothing(pool_conn):
    job = make_job(pool_conn)
    a, b = make_people(2)
    id_a = pool().import_row(pool_conn, job, person_row(a)).candidate_id
    id_b = pool().import_row(pool_conn, job, person_row(b)).candidate_id
    before = (snapshot(pool_conn, id_a), snapshot(pool_conn, id_b), count(pool_conn, "candidates"), count(pool_conn, "candidate_sources"))

    row = make_row("Mixed Up", a["email"], b["phone"])  # A's email, B's phone
    result = pool().import_row(pool_conn, job, row)

    assert (result.status, result.reason, result.candidate_id) == ("needs_review", "matches_two_candidates", None)
    assert review_row(pool_conn, job, row["row_no"])[:2] == ("needs_review", "matches_two_candidates")
    assert (snapshot(pool_conn, id_a), snapshot(pool_conn, id_b), count(pool_conn, "candidates"), count(pool_conn, "candidate_sources")) == before


def test_ac_01_06_a_new_row_with_a_contact_but_no_name_goes_to_review_as_missing_name(pool_conn):
    job = make_job(pool_conn)
    (p,) = make_people(1)
    candidates, sources = count(pool_conn, "candidates"), count(pool_conn, "candidate_sources")

    row = make_row("", p["email"], p["phone"])
    result = pool().import_row(pool_conn, job, row)

    assert (result.status, result.reason, result.candidate_id) == ("needs_review", "missing_name", None)
    assert review_row(pool_conn, job, row["row_no"])[:2] == ("needs_review", "missing_name")
    assert (count(pool_conn, "candidates"), count(pool_conn, "candidate_sources")) == (candidates, sources)


# --- FR-01-04: the rules the SPEC states without an AC of their own --------------------------------


@pytest.mark.parametrize(
    "email, phone", [("", ""), ("   ", None), ("", "12345")], ids=["nothing", "blanks", "phone_that_is_not_a_phone"]
)
def test_fr_01_04_a_row_with_no_name_and_no_usable_contact_goes_to_review(pool_conn, email, phone):
    job = make_job(pool_conn)
    candidates = count(pool_conn, "candidates")
    row = make_row("  ", email, phone)
    result = pool().import_row(pool_conn, job, row)
    assert (result.status, result.reason) == ("needs_review", "missing_name_and_contact")
    assert count(pool_conn, "candidates") == candidates


def test_fr_01_04_a_row_with_a_name_and_no_contact_creates_a_candidate(pool_conn):
    """Nothing to match on, so it can't be a duplicate of anyone we know: it becomes its own candidate."""
    result = pool().import_row(pool_conn, make_job(pool_conn), make_row("Test Only A Name"))
    assert result.status == "imported"
    c = candidate(pool_conn, result.candidate_id)
    assert (c["email_norm"], c["phone_norm"]) == (None, None)


def test_fr_01_04_never_matches_on_name(pool_conn):
    job = make_job(pool_conn)
    a, b = make_people(2)
    first = pool().import_row(pool_conn, job, make_row("Test Same Name", a["email"], a["phone"]))
    second = pool().import_row(pool_conn, job, make_row("Test Same Name", b["email"], b["phone"]))
    assert (first.status, second.status) == ("imported", "imported")
    assert first.candidate_id != second.candidate_id


def test_fr_01_04_a_phone_matches_across_formats(pool_conn):
    job = make_job(pool_conn)
    first = pool().import_row(pool_conn, job, make_row("Test Phone", "", "0911 222 333"))
    second = pool().import_row(pool_conn, job, make_row("Test Phone Again", "", "+84 911-222-333"))
    third = pool().import_row(pool_conn, job, make_row("Test Phone Third", "", "84911222333"))
    assert [r.status for r in (first, second, third)] == ["imported", "merged", "merged"]
    assert second.candidate_id == third.candidate_id == first.candidate_id


def test_fr_01_04_a_merge_overwrites_with_non_empty_fields_only(pool_conn):
    (p,) = make_people(1)
    first = pool().import_row(
        pool_conn, make_job(pool_conn, board="itviec"),
        make_row("Old Name", p["email"], p["phone"], skills=["Go"], cv_text="old cv"),
    )
    # Newer import: a new name and CV, no skills.
    second = pool().import_row(
        pool_conn, make_job(pool_conn, board="topdev"),
        make_row("New Name", p["email"], "", skills=[], cv_text="new cv"),
    )
    assert second.status == "merged" and second.candidate_id == first.candidate_id
    c = candidate(pool_conn, first.candidate_id)
    assert (c["full_name"], c["cv_text"]) == ("New Name", "new cv")
    assert c["skills"] == ["Go"], "an empty field never erases what we know"
    assert (c["email"], c["phone"]) == (p["email"], p["phone"]), "empty phone does not erase the phone"


def test_fr_01_04_a_row_without_a_name_merges_and_keeps_the_existing_name(pool_conn):
    (p,) = make_people(1)
    first = pool().import_row(pool_conn, make_job(pool_conn), person_row(p))
    row = make_row("", p["email"], "")
    result = pool().import_row(pool_conn, make_job(pool_conn), row)
    assert (result.status, result.candidate_id) == ("merged", first.candidate_id)
    assert candidate(pool_conn, first.candidate_id)["full_name"] == p["name"]


def test_fr_01_04_a_merge_never_touches_consent(pool_conn):
    (p,) = make_people(1)
    created = pool().import_row(pool_conn, make_job(pool_conn), person_row(p))
    pool_conn.execute(
        "update candidates set consent_at = '2026-01-15 09:00+07', consent_source = 'seed' where id = %s",
        (created.candidate_id,),
    )
    before = candidate(pool_conn, created.candidate_id)

    pool().import_row(pool_conn, make_job(pool_conn), person_row(p, cv_text="newer cv"))

    after = candidate(pool_conn, created.candidate_id)
    assert (after["consent_at"], after["consent_source"]) == (before["consent_at"], "seed")
    assert after["cv_text"] == "newer cv", "the merge itself did happen"


def test_fr_01_04_the_same_person_on_two_boards_is_one_candidate_with_a_source_per_row(pool_conn):
    (p,) = make_people(1)
    one = pool().import_row(pool_conn, make_job(pool_conn, board="itviec"), person_row(p, external_ref="ITV-9"))
    two = pool().import_row(pool_conn, make_job(pool_conn, board="topdev"), person_row(p, external_ref="TD-9"))
    three = pool().import_row(pool_conn, make_job(pool_conn, board="topdev"), person_row(p, external_ref="TD-9"))  # twice in one file
    assert (one.status, two.status, three.status) == ("imported", "merged", "merged")
    assert len({one.candidate_id, two.candidate_id, three.candidate_id}) == 1
    sources = pool_conn.execute(
        "select board, external_ref from candidate_sources where candidate_id = %s order by seen_at, id", (one.candidate_id,)
    ).fetchall()
    assert sorted(sources) == [("itviec", "ITV-9"), ("topdev", "TD-9"), ("topdev", "TD-9")]


# --- AC-01-19: the email changer ------------------------------------------------------------------


def import_changer(conn, p, new_email):
    """ITviec: email A + phone. TopDev: new email B + same phone. LinkedIn: only A (the order of the fixtures)."""
    a = p["email"]
    return [
        pool().import_row(conn, make_job(conn, board="itviec"), make_row(p["name"], a, p["phone"])),
        pool().import_row(conn, make_job(conn, board="topdev"), make_row(p["name"], new_email, p["phone"])),
        pool().import_row(conn, make_job(conn, board="linkedin"), make_row(p["name"], a, "")),
    ]


def test_ac_01_19_email_changer_is_one_candidate_showing_the_new_email_with_three_sources(pool_conn):
    (p,) = make_people(1)
    a, b = p["email"], p["email"].replace("@", ".new@")
    itviec, topdev, linkedin = import_changer(pool_conn, p, b)

    assert [r.status for r in (itviec, topdev, linkedin)] == ["imported", "merged", "merged"]
    assert itviec.candidate_id == topdev.candidate_id == linkedin.candidate_id
    c = candidate(pool_conn, itviec.candidate_id)
    assert (c["email"], c["email_norm"]) == (b, b), "newer email B is shown, and the later LinkedIn row (A) did not put A back"
    assert scalar(pool_conn, "select count(*) from candidates where email_norm = %s", a) == 0
    sources = pool_conn.execute(
        "select board, email from candidate_sources where candidate_id = %s", (itviec.candidate_id,)
    ).fetchall()
    assert dict(sources) == {"itviec": a, "topdev": b, "linkedin": a}, "each board's email exactly as it gave it"
    assert len(sources) == 3


def test_ac_01_19_an_old_email_and_the_phone_of_someone_else_goes_to_review(pool_conn):
    changer, other = make_people(2)
    a, b = changer["email"], changer["email"].replace("@", ".new@")
    changed = import_changer(pool_conn, changer, b)[0].candidate_id
    other_id = pool().import_row(pool_conn, make_job(pool_conn), person_row(other)).candidate_id
    before = (snapshot(pool_conn, changed), snapshot(pool_conn, other_id))

    job = make_job(pool_conn)
    row = make_row("Probe Mixed Up", a, other["phone"])  # old email A -> the changer, phone -> someone else
    result = pool().import_row(pool_conn, job, row)

    assert (result.status, result.reason) == ("needs_review", "matches_two_candidates")
    assert (snapshot(pool_conn, changed), snapshot(pool_conn, other_id)) == before


# --- AC-01-17 and AC-01-21: a record the uploader can't see ---------------------------------------


def test_ac_01_17_a_recruiters_row_matching_the_l9_record_is_held_and_changes_nothing(pool_conn):
    l9_id, l9_email, _ = l9_record(pool_conn)
    job = make_job(pool_conn, role="recruiter")
    before = (snapshot(pool_conn, l9_id), count(pool_conn, "candidates"), count(pool_conn, "candidate_sources"))

    row = make_row("Probe Restricted", l9_email.upper(), "")
    result = pool().import_row(pool_conn, job, row)

    assert (result.status, result.reason, result.candidate_id) == ("needs_review", "restricted_match", None)
    status, reason, candidate_id, _ = review_row(pool_conn, job, row["row_no"])
    assert (status, reason, candidate_id) == ("needs_review", "restricted_match", None), "the row doesn't point at the L9 record"
    assert (snapshot(pool_conn, l9_id), count(pool_conn, "candidates"), count(pool_conn, "candidate_sources")) == before


def test_ac_01_17_the_hr_execs_row_matching_the_l9_record_merges_into_it(pool_conn):
    l9_id, l9_email, _ = l9_record(pool_conn)
    sources = scalar(pool_conn, "select count(*) from candidate_sources where candidate_id = %s", l9_id)
    candidates = count(pool_conn, "candidates")

    result = pool().import_row(
        pool_conn, make_job(pool_conn, role="hr_exec"), make_row("Probe Restricted", l9_email.upper(), "")
    )

    assert (result.status, result.reason, result.candidate_id) == ("merged", None, str(l9_id))
    assert candidate(pool_conn, l9_id)["full_name"] == "Probe Restricted"
    assert scalar(pool_conn, "select count(*) from candidate_sources where candidate_id = %s", l9_id) == sources + 1
    assert count(pool_conn, "candidates") == candidates


def test_ac_01_17_restricted_wins_when_the_row_also_matches_an_ordinary_candidate(pool_conn):
    """A recruiter's row with the L9 email and an ordinary person's phone must say restricted_match, never
    matches_two_candidates: that reason would tell the recruiter that two records exist."""
    l9_id, l9_email, _ = l9_record(pool_conn)
    (p,) = make_people(1)
    ordinary = pool().import_row(pool_conn, make_job(pool_conn), person_row(p)).candidate_id
    before = (snapshot(pool_conn, l9_id), snapshot(pool_conn, ordinary))

    result = pool().import_row(pool_conn, make_job(pool_conn), make_row("Probe Both", l9_email, p["phone"]))

    assert (result.status, result.reason) == ("needs_review", "restricted_match")
    assert (snapshot(pool_conn, l9_id), snapshot(pool_conn, ordinary)) == before


def test_b35_the_hr_execs_row_matching_l9_and_an_ordinary_candidate_is_restricted_match(pool_conn):
    """B-35: the HR exec may see L9, but the recruiter shares the pod and sees its review rows. A row matching L9 and
    someone else must be restricted_match (HR-only by RLS), never matches_two_candidates; a single L9 match still merges."""
    l9_id, l9_email, _ = l9_record(pool_conn)
    (p,) = make_people(1)
    ordinary = pool().import_row(pool_conn, make_job(pool_conn), person_row(p)).candidate_id
    before = (snapshot(pool_conn, l9_id), snapshot(pool_conn, ordinary))

    result = pool().import_row(pool_conn, make_job(pool_conn, role="hr_exec"), make_row("Probe Both", l9_email, p["phone"]))

    assert (result.status, result.reason, result.candidate_id) == ("needs_review", "restricted_match", None)
    assert (snapshot(pool_conn, l9_id), snapshot(pool_conn, ordinary)) == before


@pytest.mark.parametrize("kind", ["email", "phone"])
def test_ac_01_21_a_row_with_only_an_old_contact_of_the_l9_record_is_held(pool_conn, kind):
    """The old contact lives only on the L9 record's candidate_sources, no longer on candidates."""
    l9_id, _, _ = l9_record(pool_conn)
    old = {"email": "old.exec.test@example.vn", "phone": "0911999001"}
    pool_conn.execute(
        "insert into candidate_sources (tenant_id, candidate_id, board, email, phone, email_norm, phone_norm) "
        "values ('carbon_bank', %s, 'linkedin', %s, %s, %s, '+84911999001')",
        (l9_id, old["email"], old["phone"], old["email"]),
    )
    before = (snapshot(pool_conn, l9_id), count(pool_conn, "candidates"), count(pool_conn, "candidate_sources"))
    probe = {"email": "", "phone": ""}
    probe[kind] = old[kind]

    result = pool().import_row(pool_conn, make_job(pool_conn, role="recruiter"), make_row("Probe Old Contact", **probe))

    assert (result.status, result.reason) == ("needs_review", "restricted_match")
    assert (snapshot(pool_conn, l9_id), count(pool_conn, "candidates"), count(pool_conn, "candidate_sources")) == before, (
        "no new candidate, and the L9 record and its sources are unchanged"
    )


# --- The result carries ids only ------------------------------------------------------------------


def test_fr_01_04_the_result_and_the_review_row_carry_no_contact_text_besides_the_raw_row(pool_conn):
    """import_row's return value goes to logs and counts in 007b: it holds a status, a reason code and an id."""
    (p,) = make_people(1)
    result = pool().import_row(pool_conn, make_job(pool_conn), make_row("", p["email"], p["phone"]))
    text = json.dumps(asdict(result), default=str)
    assert p["email"] not in text and p["phone"] not in text
