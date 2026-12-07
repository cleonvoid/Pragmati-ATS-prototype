"""Row 08 (SPEC-08): masking CVs for guests and model calls.

`app/core/masking.py` has one entry point, mask(conn, candidate_id, *, purpose) -> Masked | Withheld. Its rule functions
are private (_strip_boilerplate, _mask_text, KnownValues); only this test file and masking.py may use them.

Interfaces these tests pin (C-08-002 to C-08-004 build them):
  masking.KnownValues(names, emails, phones, national_ids)        tuples of strings
  masking._normalise(text) -> str                                 NFC, Unicode spaces -> space, zero-width removed
  masking._strip_boilerplate(text) -> str                         page header and footer lines removed
  masking._mask_text(text, known, profile) -> (str, dict)         masked text, count per placeholder kind
  masking.mask(conn, candidate_id, *, purpose, profile) -> Masked | Withheld; raises CandidateNotVisible
    (profile: the tenant's TENANTS[...]["masking"], passed by the web layer: app/core/ never reads app.config)
  masking.Masked(text, counts, rule_version) with a sha256 property; masking.Withheld(reason_code)
  TENANTS[tenant]["masking"] = {"salary": bool, "employers": bool}
The 121 fixture CVs are never edited (Q1): test_existing_fixtures_unchanged pins their files. fixtures/cv_pii holds 26 cases (CV-PII-17 and 18 added Dec 7
for the money check; 19-26 by C-08-003b, from the review of C-08-003).
"""

import csv
import dataclasses
import io
import hashlib
import json
import re
import types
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
PERSONA_TENANT = {"cb_recruiter": "carbon_bank", "cb_hr_exec": "carbon_bank", "silico_pod_a": "silico"}
PLACEHOLDER = re.compile(r"\[([A-Z_]+)\]")
NAME_LINE = "Họ tên / Name:"
# Over-masked tokens per (tenant, placeholder kind) over the 121, measured by C-08-003b; more is a failure to look at.
# A kind missing here has a limit of 0.
# The same run with every stored name stripped of its diacritics (as a LinkedIn import stores it): withheld and
# over-masked per (tenant, kind), measured by C-08-003b.
PLAIN_NAME_WITHHELD = 0
PLAIN_NAME_OVER_MASK_LIMITS: dict[tuple[str, str], int] = {
    ("carbon_bank", "NAME"): 16,  # the same 16 as with accents: the CV's accented name is recovered from its header
}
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


def rule_check(source: str, masked: str, name: str, tenant: str) -> list[str]:
    """The check as mask() calls it: on the masked text, with the pre-mask text for recovering an accented name."""
    m = masking()
    return find_leftovers(masked, name.split(), check_money=profile(tenant)["salary"],
                          source_text=m._strip_boilerplate(m._normalise(source)))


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


def strip_accents(name: str) -> str:
    """'Lý Văn Sơn' -> 'Ly Van Son' (case kept), as a board without diacritics stores it."""
    name = name.replace("đ", "d").replace("Đ", "D")
    return unicodedata.normalize("NFC", "".join(c for c in unicodedata.normalize("NFD", name) if unicodedata.category(c) != "Mn"))


def fixture_over_masking(plain_names: bool = False) -> tuple[list[int], Counter]:
    """(withheld row indexes, over-masked tokens per (tenant, kind)) over the 121. Every placeholder counts except the
    candidate's own name on the name line and, for a tenant that masks employers, a fixture employer on its line.
    plain_names: every stored name without diacritics (the CVs are unchanged)."""
    m = masking()
    withheld, over = [], Counter()
    for n, row in enumerate(fixture_cvs()):
        name = strip_accents(row["name"]) if plain_names else row["name"]
        kv = m.KnownValues(names=(name,) if name else (), emails=(row["email"],) if row["email"] else (),
                           phones=(row["phone"],) if row["phone"] else (), national_ids=())
        text = rule_mask(row["cv"], kv, row["tenant"])
        if rule_check(row["cv"], text, name, row["tenant"]):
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


def test_fixture_rates_with_plain_stored_names():
    """The 121 again, every stored name without diacritics (a LinkedIn-style import): withheld and over-masked as pinned."""
    withheld, over = fixture_over_masking(plain_names=True)
    assert len(withheld) == PLAIN_NAME_WITHHELD, f"{len(withheld)} withheld with plain names (pinned {PLAIN_NAME_WITHHELD})"
    above = {key: n for key, n in over.items() if n > PLAIN_NAME_OVER_MASK_LIMITS.get(key, 0)}
    assert above == {}, f"over-masked above the limit: {above} (limits {PLAIN_NAME_OVER_MASK_LIMITS})"


@pytest.mark.parametrize("text", ["Phone: 0977 - 000 - 105", "0977  000  105", "0977/000/105", "ĐT: 0977 – 000 – 105",
                                  "Mobile:\t0977\t000\t105", "+84 977 - 000 - 105"])
def test_spaced_phone_separators_are_masked(text):
    """Audit, Dec 7: runs of spaces or tabs around one separator (PDF-to-text layout), en dashes and slashes are still
    a phone: the whole number becomes [PHONE], no digit is left."""
    from collections import Counter

    out = masking()._vn_phones(text, Counter())
    assert "[PHONE]" in out and not re.search(r"\d", out), out


def test_middle_name_only_in_a_sequence():
    """FR-08-03 (Hoang, Dec 7): a lone middle name is never masked; inside middle + given (either order) or the full name
    it is."""
    m = masking()
    kv = m.KnownValues(names=("Nguyễn Thành Long",), emails=(), phones=(), national_ids=())
    out = m._mask_text("Thành tích. Long dẫn dắt. Thành Long ký. Long Thành ký. Nguyễn Thành Long.", kv,
                       profile("carbon_bank"))[0]
    assert out == "Thành tích. [NAME] dẫn dắt. [NAME] ký. [NAME] ký. [NAME].", out


def test_plain_stored_name_rules():
    """C-08-003b (Hoang, Dec 7). A name stored without diacritics: the CV's accented full name is recovered and used;
    without it, the full sequence matches folded but a lone part matches only an unaccented word. The check recovers the
    same way in its own code and, without a recovered name, folds (so a lone accented part holds the CV back)."""
    m = masking()

    def run(name: str, text: str) -> tuple[str, list]:
        kv = m.KnownValues(names=(name,), emails=(), phones=(), national_ids=())
        out = m._mask_text(m._normalise(text), kv, profile("carbon_bank"))[0]
        return out, find_leftovers(out, name.split(), check_money=True, source_text=m._normalise(text))

    out, left = run("Nguyen Thanh Long", "Nguyễn Thành Long\nNăm 2020: Long dẫn dắt team.")  # (a)
    assert "Long" not in out and "Năm 2020" in out and left == [], (out, left)
    out, left = run("Ly Minh Binh", "Lý Minh Bình, Bình làm backend. Ly Minh Binh.")  # (b)
    assert "Bình" not in out and "Binh" not in out and left == [], (out, left)
    out, left = run("Nguyen Van Nam", "Năm 2020 tham gia dự án.\nNam phụ trách backend.")  # (c): no full name in the CV
    assert "Năm 2020" in out and "Nam phụ" not in out, out
    assert left[:1] == ["leftover_name_part"], "the check folds without a recovered name: 'Năm' holds the CV back"
    out, left = run("Nguyen Van Nam", "NGUYỄN VĂN NAM\nNăm 2020 tham gia dự án.")  # the full name in capitals is recovered
    assert "NGUYỄN VĂN NAM" not in out and "Năm 2020" in out and left == [], (out, left)
    out, left = run("Ly Minh Binh", "Bình làm backend.")  # known limit: a lone accented part, no full name to recover
    assert "Bình" in out and left[:1] == ["leftover_name_part"], (out, left)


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
            result = m.mask(conn, cid, purpose="preview", profile=profile(tenant))
        if not isinstance(result, m.Masked) or any(v in result.text for v in values[cid]):
            failed.append(cid)
    assert len(rows) == 98, "121 CVs: 2 malformed board rows go to review, and board duplicates merge into one candidate"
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
        return masking().mask(conn, candidate_id, purpose="preview", profile=profile(case["tenant"]))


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
    found = rule_check(case["cv_text"], text, case["name"], case["tenant"])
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
                m.mask(conn, cid, purpose="preview", profile=profile(PERSONA_TENANT[persona]))


def test_tone_mark_styles_and_case():
    m = masking()
    kv = m.KnownValues(names=("Trần Thị Hoà",), emails=(), phones=(), national_ids=())
    text = m._mask_text("Gặp Hòa. HOÀ đến. hoà bình. trần thị hoà ký.", kv, profile("carbon_bank"))[0]
    assert "Hòa" not in text and "HOÀ" not in text, "Title-case and ALL CAPS lone parts, either tone style (A1, A2)"
    assert "hoà bình" in text, "a lowercase lone part is left (A2)"
    assert "trần thị hoà" not in text, "a full name sequence matches in any case"
    kv = m.KnownValues(names=("Nguyễn Văn Thúy",), emails=(), phones=(), national_ids=())
    assert "Thuý" not in m._mask_text("Gặp Thuý.", kv, profile("carbon_bank"))[0]


# C-08-004: mask() itself --------------------------------------------------------------------

def import_topdev(client, persona: str, rows: list[dict]) -> None:
    """One TopDev upload as this persona, then the worker. rows: full_name, email, phone, cv_text."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["topdev_id", "full_name", "email", "phone", "skills", "years_experience", "cv_text"])
    for n, r in enumerate(rows):
        writer.writerow([f"TD-M-{uuid.uuid4().hex[:8]}-{n}", r["full_name"], r["email"], r["phone"], "Go", 3, r["cv_text"]])
    login(client, persona)
    upload_ok(client, "topdev", out.getvalue().encode("utf-8"), f"mask_{uuid.uuid4().hex[:6]}.csv")
    run_worker()


def test_mask_reads_through_the_callers_connection(cv_pii):
    """mask() and _known_values use only the connection they are given (the caller's RLS); masking.py opens none."""
    source = (ROOT / "app" / "core" / "masking.py").read_text(encoding="utf-8")
    for forbidden in ("connect(", "settings", "admin_dsn", "worker_dsn", "integration"):
        assert forbidden not in source, f"masking.py must not use {forbidden!r}: it reads through the caller's session"
    # Row 09's one exception (FR-09-16, Hoang, PLAN STOP): purpose="guest" reads through its own pragmati_masker connection.
    assert source.count("app.db") == 1 and "from app.db.session import masker_tx" in source
    cb_case = next(c for c in CASES if c["tenant"] == "carbon_bank")
    cid = cv_pii[cb_case["case_id"]]
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        before = admin.execute("select count(*) from events where properties->>'candidate_id' = %s", (cid,)).fetchone()[0]
    with as_persona("silico_pod_a") as conn:  # another tenant: RLS hides the row, so there is nothing to mask
        with pytest.raises(masking().CandidateNotVisible):
            masking().mask(conn, cid, purpose="preview", profile=profile("silico"))
        with pytest.raises(masking().CandidateNotVisible):
            masking().mask(conn, "not-a-uuid", purpose="preview", profile=profile("silico"))
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        after = admin.execute("select count(*) from events where properties->>'candidate_id' = %s", (cid,)).fetchone()[0]
    assert after == before, "a candidate the caller can't see writes no event"


def test_old_contacts_from_a_merge_are_masked(client, seeded_db):
    """Known values include every email and phone ever recorded (candidate_sources), not only the displayed ones: an
    email replaced on merge, written in the CV as an address and as a handle, is masked."""
    tag = uuid.uuid4().hex[:6]
    old, new, phone = f"old.handle.{tag}@example.vn", f"new.{tag}@example.vn", f"0966{int(tag, 16) % 1_000_000:06d}"
    import_topdev(client, "cb_recruiter", [{"full_name": "Quách Gia Bảo", "email": old, "phone": phone, "cv_text": "First CV."}])
    cv = f"Họ tên / Name: Quách Gia Bảo\nEmail cũ / Old email: {old}\nSkype: old.handle.{tag}\n"
    import_topdev(client, "cb_recruiter", [{"full_name": "Quách Gia Bảo", "email": new, "phone": phone, "cv_text": cv}])
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        cid, shown = admin.execute("select id::text, email from candidates where phone_norm = %s", (f"+84{phone[1:]}",)).fetchone()
    assert shown == new, "the merge replaced the displayed email"
    with as_persona("cb_recruiter") as conn:
        known = masking()._known_values(conn, cid)[1]
        result = masking().mask(conn, cid, purpose="preview", profile=profile("carbon_bank"))
    assert old in known.emails
    assert isinstance(result, masking().Masked), result
    assert old not in result.text and f"old.handle.{tag}" not in result.text


def test_mask_withholds_when_the_check_fails(cv_pii, monkeypatch):
    """The check is the gate: if it raises, the result is Withheld with a code, never Masked."""
    m = masking()

    def broken(*args, **kwargs):
        raise RuntimeError("check down")

    monkeypatch.setattr(m, "find_leftovers", broken)
    case = CASES[0]
    result = masked_for(case, cv_pii[case["case_id"]])
    assert isinstance(result, m.Withheld) and result.reason_code == "mask_error"
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        reason = admin.execute(
            "select properties->>'reason' from events where event_name = 'cv_mask_withheld' "
            "and properties->>'candidate_id' = %s order by id desc limit 1", (cv_pii[case["case_id"]],)
        ).fetchone()[0]
    assert reason == "mask_error"


def test_check_runs_on_the_final_text(cv_pii, monkeypatch):
    """Masked is returned only after the check ran on exactly the text that is returned."""
    m = masking()
    seen = []
    real = m.find_leftovers
    monkeypatch.setattr(m, "find_leftovers", lambda text, *a, **kw: seen.append(text) or real(text, *a, **kw))
    case = CASES[0]
    result = masked_for(case, cv_pii[case["case_id"]])
    assert isinstance(result, m.Masked) and seen == [result.text]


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



# Hoang, Dec 7: no cache. Words are folded once per call into local dicts; nothing may outlive mask() ----------------

def _held_strings(value, found: set, seen: dict, module_names: set) -> None:
    """Every string reachable from value: into dicts, lists, sets, tuples and frozensets, a function's defaults, attributes
    and closure, and the attributes of a class defined in one of module_names. Other modules are not entered."""
    if id(value) in seen or isinstance(value, types.ModuleType):
        return
    seen[id(value)] = value  # keep it alive, so its id isn't reused during the walk
    if isinstance(value, str):
        found.add(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            _held_strings(key, found, seen, module_names)
            _held_strings(item, found, seen, module_names)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            _held_strings(item, found, seen, module_names)
    elif isinstance(value, types.FunctionType):
        cells = [c.cell_contents for c in value.__closure__ or () if c.cell_contents is not None]
        for part in (value.__defaults__, value.__kwdefaults__, value.__dict__, cells):
            _held_strings(part, found, seen, module_names)
    elif isinstance(value, type) and value.__module__ in module_names:
        _held_strings(dict(vars(value)), found, seen, module_names)


def _module_strings(modules) -> set[str]:
    found: set[str] = set()
    names = {mod.__name__ for mod in modules}
    for mod in modules:
        _held_strings(dict(vars(mod)), found, {}, names)
    return found


def test_nothing_outlives_mask(client, seeded_db):
    """After mask() returns, no module-level value of masking.py or leftover_check.py holds a string it didn't hold
    before (so no CV word, folded or not, and no planted value), and no function there is wrapped in a cache
    (functools.lru_cache and functools.cache both add cache_info)."""
    from app.core import leftover_check

    m = masking()
    modules = (m, leftover_check)
    for mod in modules:
        cached = [name for name, value in vars(mod).items() if callable(value) and hasattr(value, "cache_info")]
        assert cached == [], f"{mod.__name__}: cached functions {cached} would keep CV words in memory"
    planted = {"name": "Phạm Lưu Vết", "email": "test.cvpii.trace@example.vn", "phone": "0977000152"}
    cv = (f"Họ tên / Name: {planted['name']}\nEmail: {planted['email']}\nĐiện thoại / Phone: {planted['phone']}\n"
          "Kinh nghiệm / Experience\nZyxquorbit Đượmlàng (2019 - 2022)\n- Vexlantra Ọckhuê pipelines.\n"
          f"Liên hệ {planted['name']}. Vết sẵn sàng phỏng vấn.\n")
    import_topdev(client, "cb_recruiter", [dict(full_name=planted["name"], email=planted["email"],
                                                phone=planted["phone"], cv_text=cv)])
    with psycopg.connect(admin_dsn(), autocommit=True) as admin:
        cid = admin.execute("select id::text from candidates where email_norm = %s", (planted["email"],)).fetchone()[0]
    before = _module_strings(modules)
    with as_persona("cb_recruiter") as conn:
        result = m.mask(conn, cid, purpose="preview", profile=profile("carbon_bank"))
    assert isinstance(result, m.Masked)
    after = _module_strings(modules)
    assert after - before == set(), "a module-level value now holds strings from the call (a cache of CV words?)"
    assert not [s for s in after for v in planted.values() if v in s], "a planted value is held at module level"
