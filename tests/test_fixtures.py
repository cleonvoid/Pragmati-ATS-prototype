"""AC-00-14 (fixtures side): the three board exports match the seed brief.

Field names are our own mock shapes (documented in the README):
- ITviec JSON: {"export_id", "generated_at", "candidates": [{"itviec_id", "ho_ten", "email",
  "so_dien_thoai", "ky_nang", "kinh_nghiem_nam", "cv_text"}]}
- TopDev CSV: topdev_id, full_name, email, phone, skills, years_experience, cv_text
- LinkedIn CSV: Profile URL, First Name, Last Name, Email Address, Phone Number, Headline, Skills, Summary
"""

import csv
import json
import re
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
PAGE_MARK = re.compile(r"--- Trang (\d+) / Page \1 ---")


def load_all_rows():
    """Every row from the three files as {board, name, email, phone, cv}."""
    rows = []
    data = json.loads((FIXTURES / "itviec_export.json").read_text(encoding="utf-8"))
    for r in data["candidates"]:
        rows.append(
            {"board": "itviec", "name": r["ho_ten"], "email": r["email"],
             "phone": r["so_dien_thoai"], "cv": r["cv_text"]}
        )
    with open(FIXTURES / "topdev_export.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append(
                {"board": "topdev", "name": r["full_name"], "email": r["email"],
                 "phone": r["phone"], "cv": r["cv_text"]}
            )
    with open(FIXTURES / "linkedin_export.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            name = f'{r["First Name"]} {r["Last Name"]}'.strip()
            rows.append(
                {"board": "linkedin", "name": name, "email": r["Email Address"],
                 "phone": r["Phone Number"], "cv": r["Summary"]}
            )
    return rows


def _people_on_several_boards(rows):
    """Group rows that share a normalized email or phone; return groups seen on 2+ boards."""
    from app.core.identity import normalize_email, normalize_phone_vn

    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen = {}
    for i, r in enumerate(rows):
        for key in (("e", normalize_email(r["email"])), ("p", normalize_phone_vn(r["phone"]))):
            if key[1] is None:
                continue
            if key in seen:
                parent[find(i)] = find(seen[key])
            else:
                seen[key] = i
    groups = {}
    for i, r in enumerate(rows):
        groups.setdefault(find(i), set()).add(r["board"])
    return [boards for boards in groups.values() if len(boards) >= 2]


def test_fixtures_about_sixty_rows_in_three_files():
    rows = load_all_rows()
    assert 55 <= len(rows) <= 65
    assert {r["board"] for r in rows} == {"itviec", "topdev", "linkedin"}


def test_fixtures_about_ten_people_on_several_boards():
    assert 8 <= len(_people_on_several_boards(load_all_rows())) <= 12


def test_fixtures_two_malformed_rows():
    bad = [r for r in load_all_rows() if not r["name"].strip() and not r["email"] and not r["phone"]]
    assert len(bad) == 2


def test_fixtures_bilingual_cv_four_to_nine_pages():
    for r in load_all_rows():
        pages = [int(n) for n in PAGE_MARK.findall(r["cv"])]
        assert 4 <= len(pages) <= 9, r["name"]
        assert pages == list(range(1, len(pages) + 1))
        assert "Kinh nghiệm" in r["cv"] and "Experience" in r["cv"], "CV must be VN + EN"


def test_fixtures_obviously_fake_and_no_contacts_in_cv():
    for r in load_all_rows():
        if r["email"]:
            assert r["email"].strip().lower().endswith("@example.vn"), r["email"]
        assert "@" not in r["cv"]
        assert "+84" not in r["cv"]
