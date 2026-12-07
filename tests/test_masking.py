"""Row 08 (SPEC-08): masking CVs for guests and model calls.

`app/core/masking.py` has one entry point, mask(conn, candidate_id, *, purpose) -> Masked | Withheld. Its rule functions
are private (_strip_boilerplate, _mask_text, KnownValues); only this test file and masking.py may use them.

Interfaces these tests pin (C-08-002 to C-08-004 build them):
  masking.KnownValues(names, emails, phones, national_ids)        tuples of strings
  masking._normalise(text) -> str                                 NFC, Unicode spaces -> space, zero-width removed
  masking._strip_boilerplate(text) -> str                         page header and footer lines removed
  masking._mask_text(text, known, profile) -> (str, dict)         masked text, count per placeholder kind
  masking.mask(conn, candidate_id, *, purpose) -> Masked | Withheld; raises CandidateNotVisible
  masking.Masked(text, counts, rule_version) with a sha256 property; masking.Withheld(reason_code)
  TENANTS[tenant]["masking"] = {"salary": bool, "employers": bool}
The 121 fixture CVs are never edited (Q1): test_existing_fixtures_unchanged pins their files. fixtures/cv_pii holds 26 cases (CV-PII-17 and 18 added Dec 7
for the money check; 19-26 by C-08-003b, from the review of C-08-003).
"""

import csv
import dataclasses
import hashlib
import json
import re
import unicodedata
import uuid
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest

import pii_scan
from conftest import FIXTURES, admin_dsn, import_fixtures, login, run_worker, upload_ok

ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads((FIXTURES / "cv_pii" / "cases.json").read_text(encoding="utf-8"))["cases"]
MASKED_CASES = [c for c in CASES if c["expect"] == "masked"]
MISS_CASES = [c for c in CASES if c["expect"] == "withheld"]
TENANT_PERSONA = {"carbon_bank": "cb_recruiter", "silico": "silico_pod_a"}
PLACEHOLDER = re.compile(r"\[([A-Z_]+)\]")
NAME_LINE = "Họ tên / Name:"
# Over-masked tokens per (tenant, placeholder kind) over the 121, measured by C-08-003b; more is a failure to look at.
# A kind missing here has a limit of 0.
OVER_MASK_LIMITS: dict[tuple[str, str], int] = {
    ("carbon_bank", "NAME"): 16,  # "An" 12 ("An ninh Mạng", 6 named An), "Quan" 4 ("Quan hệ Khách hàng", 2 named Quân)
}
FIXTURE_EMPLOYER = re.compile(r"Công ty TNHH Thử Nghiệm Số \d+ / Test Co\. No\. \d+ \(")  # the fixtures' real employers

PINNED = {  # SHA-256 of the existing fixture files, Dec 7 (Q1: never modified)
    "itviec_export.json": "2ceacd72182a38fb121536648bd2c2123f5a776d570b8dd6cbd2d75280490d54",
    "itviec_export.zip": "f537bed3d91ac806f5a601475e28bdda479ba5d3841c427a0623dd537df2de95",
    "topdev_export.csv": "4b75b53794eb30fb9dabdae09ccd87462f18295aba26b2a6ea16ebc95c2df1b8",
    "linkedin_export.csv": "9dbef5f4a65b99cb1e778d4b974f7b1d0f912716088461d568a9dae9378b13d7",
    "seed/carbon_bank.json": "c01a342efea0628692a8f57ae0e9534079d3eb200dbc1a134217d9eb1d8ae5ad",
    "seed/silico.json": "dc6c7148866864169b1a693818e96c21dde76e9f93bee778a28e0b2797ec3301",
}


def masking():
    from app.core import masking as m  # imported here: a missing module fails these tests, not collection

    return m


def find_leftovers(*args, **kw):
    from app.core.leftover_check import find_leftovers as f

    return f(*args, **kw)


def profile(tenant: str) -> dict:
    from app.config.tenants import TENANTS

    return TENANTS[tenant]["masking"]


def fold(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn").casefold()


@contextmanager
def as_persona(key: str):
    """A connection with this persona's tenant context, as the app's own requests get it."""
    from app.config.tenants import PERSONAS
    from app.db.session import tenant_tx
    from app.web.auth import Persona

    p = PERSONAS[key]
    with tenant_tx(Persona(key=key, tenant_id=p["tenant_id"], pod_id=p["pod_id"], role=p["role"])) as conn:
        yield conn


def known(case: dict):
    return masking().KnownValues(names=(case["name"],), emails=(case["email"],), phones=(case["phone"],), national_ids=())


def rule_mask(text: str, known_values, tenant: str) -> str:
    m = masking()
    return m._mask_text(m._strip_boilerplate(m._normalise(text)), known_values, profile(tenant))[0]


# The 121 fixture CVs -----------------------------------------------------------------------

def fixture_cvs() -> list[dict]:
    """Every CV text in fixtures/ (ITviec 23, TopDev 21, LinkedIn 21, Carbon Bank seed 16, Silico seed 40), with the
    tenant it belongs to and the row's own name, email and phone."""
    out = []
    itviec = json.loads((FIXTURES / "itviec_export.json").read_text(encoding="utf-8"))["candidates"]
    out += [dict(tenant="carbon_bank", name=r.get("ho_ten") or "", email=r.get("email") or "",
                 phone=r.get("so_dien_thoai") or "", cv=r.get("cv_text") or "") for r in itviec]
    with open(FIXTURES / "topdev_export.csv", encoding="utf-8") as f:
        out += [dict(tenant="carbon_bank", name=r["full_name"], email=r["email"], phone=r["phone"], cv=r["cv_text"])
                for r in csv.DictReader(f)]
    with open(FIXTURES / "linkedin_export.csv", encoding="utf-8") as f:
        out += [dict(tenant="carbon_bank", name=f"{r['First Name']} {r['Last Name']}".strip(), email=r["Email Address"],
                     phone=r["Phone Number"], cv=r["Summary"]) for r in csv.DictReader(f)]
    cb = json.loads((FIXTURES / "seed" / "carbon_bank.json").read_text(encoding="utf-8"))
    for r in [*cb["pool"], cb["exec_band_L9"]]:
        out.append(dict(tenant="carbon_bank", name=r["name"], email=r.get("email") or "", phone=r.get("phone") or "", cv=r["cv"]))
    si = json.loads((FIXTURES / "seed" / "silico.json").read_text(encoding="utf-8"))
    out += [dict(tenant="silico", name=r["name"], email=r.get("email") or "", phone=r.get("phone") or "", cv=r["cv"])
            for r in si["engineers"]]
    return out


def test_existing_fixtures_unchanged():
    for name, digest in PINNED.items():
        assert hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest() == digest, f"fixtures/{name} was changed (Q1)"
    assert len(fixture_cvs()) == 121


def fixture_over_masking() -> tuple[list[int], Counter]:
    """(withheld row indexes, over-masked tokens per (tenant, kind)) over the 121. Every placeholder counts except the
    candidate's own name on the name line and, for a tenant that masks employers, a fixture employer on its line."""
    m = masking()
    withheld, over = [], Counter()
    for n, row in enumerate(fixture_cvs()):
        kv = m.KnownValues(names=(row["name"],) if row["name"] else (), emails=(row["email"],) if row["email"] else (),
                           phones=(row["phone"],) if row["phone"] else (), national_ids=())
        text = rule_mask(row["cv"], kv, row["tenant"])
        if find_leftovers(text, row["name"].split(), check_money=profile(row["tenant"])["salary"]):
            withheld.append(n)
        source = m._strip_boilerplate(m._normalise(row["cv"])).splitlines()
        masked = text.splitlines()
        assert len(source) == len(masked), "the masker changed the number of lines"
        for before, line in zip(source, masked):
            for kind in PLACEHOLDER.findall(line):
                if kind == "NAME" and line.startswith(NAME_LINE):
                    continue  # the candidate's own name on the name line is intended
                if kind == "EMPLOYER" and profile(row["tenant"])["employers"] and FIXTURE_EMPLOYER.match(before):
                    continue  # a real employer, masked as the profile asks
                over[(row["tenant"], kind)] += 1
    return withheld, over


def test_fixture_rates():
    """Rule level, every one of the 121: nothing withheld; over-masking per tenant and kind at most the measured figure."""
    withheld, over = fixture_over_masking()
    assert withheld == [], f"{len(withheld)} fixture CVs withheld (row indexes {withheld})"
    above = {key: n for key, n in over.items() if n > OVER_MASK_LIMITS.get(key, 0)}
    assert above == {}, f"over-masked above the limit: {above} (limits {OVER_MASK_LIMITS})"


def _candidate_values(conn, candidate_id) -> set[str]:
    """Every name, email and phone (in every form) the database holds for one candidate."""
    values: set[str] = set()
    name, email, phone, email_norm, phone_norm = conn.execute(
        "select full_name, email, phone, email_norm, phone_norm from candidates where id = %s", (candidate_id,)
    ).fetchone()
    values |= {name, email, email_norm}
    pii_scan._add_phone(values, phone, phone_norm)
    for email, phone, email_norm, phone_norm in conn.execute(
        "select email, phone, email_norm, phone_norm from candidate_sources where candidate_id = %s", (candidate_id,)
    ):
        values |= {email, email_norm}
        pii_scan._add_phone(values, phone, phone_norm)
    return {v for v in values if v and len(v) >= 4}


def test_fixture_cvs_mask_clean(fresh_db, client):
    """End to end through mask(): every candidate after the board imports, as the HR exec (all of Carbon Bank) and Pod A."""
    login(client, "cb_recruiter")
    import_fixtures(client)
    m = masking()
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        rows = admin.execute("select id::text, tenant_id from candidates order by tenant_id, id").fetchall()
        values = {cid: _candidate_values(admin, cid) for cid, _ in rows}
    failed = []
    for cid, tenant in rows:
        with as_persona("cb_hr_exec" if tenant == "carbon_bank" else "silico_pod_a") as conn:
            result = m.mask(conn, cid, purpose="preview")
        if not isinstance(result, m.Masked) or any(v in result.text for v in values[cid]):
            failed.append(cid)
    assert len(rows) >= 100
    assert failed == [], f"{len(failed)} candidates not masked clean (ids only): {failed[:10]}"


# fixtures/cv_pii --------------------------------------------------------------------------

def ensure_cv_pii(client) -> dict[str, str]:
    """Import the cases (once; again only if a reset wiped them) and return case_id -> candidate_id."""
    emails = {c["email"]: c["case_id"] for c in CASES}
    from scripts.cv_pii_board import board_csv

    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        have = admin.execute("select count(*) from candidates where email_norm = any(%s)", (list(emails),)).fetchone()[0]
    if have < len(CASES):
        for tenant, persona in TENANT_PERSONA.items():
            login(client, persona)
            upload_ok(client, "topdev", board_csv(tenant), f"cv_pii_{tenant}.csv")
        run_worker()
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        found = dict(admin.execute(
            "select email_norm, id::text from candidates where email_norm = any(%s)", (list(emails),)
        ).fetchall())
    assert len(found) == len(CASES), "every cv_pii case became one candidate"
    return {emails[e]: cid for e, cid in found.items()}


@pytest.fixture
def cv_pii(client, seeded_db):
    return ensure_cv_pii(client)


def masked_for(case: dict, candidate_id: str):
    with as_persona(TENANT_PERSONA[case["tenant"]]) as conn:
        return masking().mask(conn, candidate_id, purpose="preview")


def assert_masked_as_expected(case: dict, text: str):
    """Every absent value gone (as entered, upper case, folded), every placeholder minimum met, every kept value kept."""
    for value in case["absent"]:
        assert value not in text and value.upper() not in text.upper(), f"{case['case_id']}: a planted value is left"
        if " " in value or any(ch.isdigit() or ch in "@./" for ch in value):  # a full name or a contact: also folded
            assert fold(value) not in fold(text), f"{case['case_id']}: a planted value is left (folded)"
    for kind, minimum in case["placeholders"].items():
        assert text.count(f"[{kind}]") >= minimum, f"{case['case_id']}: fewer than {minimum} [{kind}]"
    for value in case.get("kept", []):  # CV-PII-17: business amounts are shown, not masked or withheld
        assert value in text, f"{case['case_id']}: a value that should be kept was masked"


@pytest.mark.parametrize("case", MASKED_CASES, ids=[c["case_id"] for c in MASKED_CASES])
def test_cv_pii_case(case, cv_pii):
    result = masked_for(case, cv_pii[case["case_id"]])
    assert isinstance(result, masking().Masked), f"{case['case_id']} was not masked: {result!r}"
    assert_masked_as_expected(case, result.text)


@pytest.mark.parametrize("case", CASES, ids=[c["case_id"] for c in CASES])
def test_rules_on_case(case):
    """Rule level, no database (C-08-003): the masker, then the check, as mask() runs them. A withheld case's planted
    value is really left by the masker, and the check's first code is the case's reason."""
    text = rule_mask(case["cv_text"], known(case), case["tenant"])
    found = find_leftovers(text, case["name"].split(), check_money=profile(case["tenant"])["salary"])
    if case["expect"] == "withheld":
        assert case["absent"][0] in text, f"{case['case_id']}: the masker caught it, so the check isn't tested"
        assert found[:1] == [case["reason"]], f"{case['case_id']}: {found}"
    else:
        assert found == [], f"{case['case_id']} would be withheld: {found}"
        assert_masked_as_expected(case, text)


def test_silico_keeps_salary_lines():
    """D1: Silico's profile doesn't mask salary, and its check doesn't look for money, so the line is shown."""
    case = next(c for c in CASES if c["case_id"] == "CV-PII-13")
    text = rule_mask(case["cv_text"], known(case), "silico")
    assert "Lương mong muốn / Expected salary: 45.000.000 VND" in text and "[SALARY]" not in text
    assert find_leftovers(text, case["name"].split(), check_money=profile("silico")["salary"]) == []


def test_carbon_bank_keeps_employer_names():
    """D1: Carbon Bank's profile doesn't mask employers."""
    case = next(c for c in CASES if c["case_id"] == "CV-PII-14")
    text = rule_mask(case["cv_text"], known(case), "carbon_bank")
    assert "Công ty TNHH Thử Nghiệm Số 7 / Test Co. No. 7 (2019–nay / present)" in text and "[EMPLOYER]" not in text
    assert find_leftovers(text, case["name"].split(), check_money=profile("carbon_bank")["salary"]) == []


HASH_ALL = r"""
import hashlib, sys
sys.path.insert(0, "tests")
import test_masking as tm
digest = hashlib.sha256()
for row in tm.fixture_cvs():
    kv = tm.masking().KnownValues(names=(row["name"],) if row["name"] else (), emails=(row["email"],) if row["email"] else (),
                                  phones=(row["phone"],) if row["phone"] else (), national_ids=())
    digest.update(tm.rule_mask(row["cv"], kv, row["tenant"]).encode("utf-8") + b"\0")
for case in tm.CASES:
    digest.update(tm.rule_mask(case["cv_text"], tm.known(case), case["tenant"]).encode("utf-8") + b"\0")
print(digest.hexdigest())
"""


def test_rules_deterministic_across_processes():
    """FR-08-07: the 121 fixtures and the 18 cases, masked in two processes with different hash seeds (set order),
    give byte-identical output."""
    import os
    import subprocess
    import sys

    digests = [subprocess.run([sys.executable, "-c", HASH_ALL], cwd=ROOT, capture_output=True, text=True, check=True,
                              env={**os.environ, "PYTHONHASHSEED": seed}).stdout.strip() for seed in ("1", "2")]
    assert len(digests[0]) == 64 and digests[0] == digests[1], digests


@pytest.mark.parametrize("case", MISS_CASES, ids=[c["case_id"] for c in MISS_CASES])
def test_cv_pii_masker_miss(case, cv_pii):
    """The masker really misses the planted value, and mask() withholds the CV for it."""
    left = rule_mask(case["cv_text"], known(case), case["tenant"])
    assert case["absent"][0] in left, f"{case['case_id']}: the masker caught it, so this case no longer tests the check"
    cid = cv_pii[case["case_id"]]
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        count = lambda: admin.execute(  # noqa: E731
            "select count(*) from events where event_name = 'cv_mask_withheld' and properties->>'candidate_id' = %s", (cid,)
        ).fetchone()[0]
        before = count()
        result = masked_for(case, cid)
        after = count()
    m = masking()
    assert isinstance(result, m.Withheld), f"{case['case_id']}: expected Withheld, got {type(result).__name__}"
    assert result.reason_code == case["reason"]
    assert not hasattr(result, "text")
    assert after == before + 1, "one cv_mask_withheld event per withheld view"


def test_tenant_profile_salary_and_employers():
    by_id = {c["case_id"]: c for c in CASES}
    for case_id in ("CV-PII-13", "CV-PII-14"):
        case = by_id[case_id]
        own = rule_mask(case["cv_text"], known(case), case["tenant"])
        other = rule_mask(case["cv_text"], known(case), case["kept_under"]["tenant"])
        assert all(v not in own for v in case["absent"]), f"{case_id}: masked under {case['tenant']}"
        assert all(v in other for v in case["kept_under"]["kept"]), f"{case_id}: kept under {case['kept_under']['tenant']}"


def test_mask_is_deterministic(cv_pii):
    case = CASES[0]
    first, second = masked_for(case, cv_pii[case["case_id"]]), masked_for(case, cv_pii[case["case_id"]])
    assert first.text == second.text and first.sha256 == second.sha256
    assert first.sha256 == hashlib.sha256(first.text.encode("utf-8")).hexdigest()
    assert first.rule_version == masking().MASK_RULES_VERSION


def test_mask_returns_typed_result(cv_pii, admin_conn):
    m = masking()
    assert [f.name for f in dataclasses.fields(m.Masked)] == ["text", "counts", "rule_version"]
    assert [f.name for f in dataclasses.fields(m.Withheld)] == ["reason_code"]
    assert not hasattr(m.Withheld(reason_code="leftover_digits"), "text")
    for case in (CASES[0], MISS_CASES[0]):
        result = masked_for(case, cv_pii[case["case_id"]])
        assert not isinstance(result, str) and isinstance(result, (m.Masked, m.Withheld))
    l9 = admin_conn.execute("select id::text from candidates where confidentiality_tier = 'exec_band_L9'").fetchone()[0]
    for persona, cid in (("cb_recruiter", str(uuid.uuid4())), ("cb_recruiter", l9), ("silico_pod_a", l9)):
        with as_persona(persona) as conn:
            with pytest.raises(m.CandidateNotVisible):
                m.mask(conn, cid, purpose="preview")


def test_tone_mark_styles_and_case():
    m = masking()
    kv = m.KnownValues(names=("Trần Thị Hoà",), emails=(), phones=(), national_ids=())
    text = m._mask_text("Gặp Hòa. HOÀ đến. hoà bình. trần thị hoà ký.", kv, profile("carbon_bank"))[0]
    assert "Hòa" not in text and "HOÀ" not in text, "Title-case and ALL CAPS lone parts, either tone style (A1, A2)"
    assert "hoà bình" in text, "a lowercase lone part is left (A2)"
    assert "trần thị hoà" not in text, "a full name sequence matches in any case"
    kv = m.KnownValues(names=("Nguyễn Văn Thúy",), emails=(), phones=(), national_ids=())
    assert "Thuý" not in m._mask_text("Gặp Thuý.", kv, profile("carbon_bank"))[0]


def test_strips_page_boilerplate(cv_pii):
    m = masking()
    case = next(c for c in CASES if c["case_id"] == "CV-PII-14")
    text = masked_for(case, cv_pii[case["case_id"]]).text
    assert "Trang 1 / Page 1" not in text and "Page 2 of 3" not in text
    assert "Trang 1 / Page 1" in m._mask_text(case["cv_text"], known(case), profile(case["tenant"]))[0], (
        "the stripping lives in mask(), not in the rules"
    )
    assert "trang" not in (ROOT / "app" / "core" / "leftover_check.py").read_text(encoding="utf-8").lower()


def test_mask_events_are_counts_and_codes(cv_pii):
    from app.core.events import check_event

    for case in CASES:
        masked_for(case, cv_pii[case["case_id"]])
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        events = admin.execute(
            "select event_name, ui_trigger, properties, properties::text from events "
            "where event_name in ('cv_masked', 'cv_mask_withheld')"
        ).fetchall()
        assert {e[0] for e in events} == {"cv_masked", "cv_mask_withheld"}
        for name, trigger, props, _ in events:
            check_event(name, trigger, props)  # raises on any key or value the allowlist doesn't permit
        planted = [v for c in CASES for v in [*c["absent"], c["name"], c["email"], c["phone"]]
                   if re.search(r"[^\W\d_]", v) or len(re.sub(r"\D", "", v)) >= 9]  # short digit runs could sit in a uuid
        assert not [1 for *_, text in events for v in planted if v in text], "a planted value is in an event"
        assert pii_scan.find_pii(admin) == []
