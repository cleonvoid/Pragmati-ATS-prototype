"""Ceiling fallbacks (code that runs on a demo DB held below a row's migration) are marked CEILING-SHORTCUT-<row>.

They exist only while docker-compose.yml holds the demo DB below the row's first migration. Once that row's PROOF deletes
MIGRATIONS_MAX (or raises it far enough), any of its markers left in app/ fails this test, so a fallback can't outlive its
ceiling. A marker for a row not listed in NEEDS fails too.
"""

import re
from pathlib import Path

import pytest

from test_pages_at_each_migration import compose_ceiling

ROOT = Path(__file__).resolve().parents[1]
MARKER = re.compile(r"CEILING-SHORTCUT-(\d+)")
NEEDS = {  # row -> the first migration its fallbacks stand in for
    "14": 18,  # 018_erasure.sql (fallbacks deleted at PROOF-14)
    "16": 21,  # 021_demo_controls.sql
    "17": 24,  # 024_screening_disagreements.sql
    "18": 36,  # 036_submittal_acknowledgements.sql
}


def markers() -> list[tuple[str, str]]:
    """(file:line, row) for every marker in app/."""
    return [(f"{p.relative_to(ROOT)}:{n}", m.group(1)) for p in sorted((ROOT / "app").rglob("*.py"))
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) for m in MARKER.finditer(line)]


def marked_lines(row: str) -> list[str]:
    return [where for where, r in markers() if r == row]


def test_every_ceiling_shortcut_names_a_known_row():
    unknown = [where for where, row in markers() if row not in NEEDS]
    assert unknown == [], f"CEILING-SHORTCUT-<row> markers for a row missing from NEEDS: {unknown}"


@pytest.mark.parametrize("row", sorted(NEEDS))
def test_no_ceiling_shortcut_outlives_its_ceiling(row):
    ceiling, marker = compose_ceiling(), f"CEILING-SHORTCUT-{row}"
    if ceiling is None or int(ceiling) >= NEEDS[row]:  # int(): "016" is 16, compared as a number
        assert marked_lines(row) == [], f"MIGRATIONS_MAX is {ceiling}: delete the {marker} fallbacks"
    else:  # below the row's migration the fallback is needed: a misspelled marker would make the check above pass vacuously
        assert marked_lines(row), f"MIGRATIONS_MAX is {ceiling} but no {marker} marker was found in app/"
