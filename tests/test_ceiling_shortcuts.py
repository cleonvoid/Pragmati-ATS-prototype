"""Row 14's ceiling fallbacks (code that runs on a demo DB held below migration 018) are marked CEILING-SHORTCUT-14.

They exist only while docker-compose.yml holds the demo DB below 018. Once PROOF-14 deletes MIGRATIONS_MAX (or raises it
to 018 or more), any marker left in app/ fails this test, so the fallback can't outlive its ceiling.
"""

from pathlib import Path

from test_pages_at_each_migration import compose_ceiling

ROOT = Path(__file__).resolve().parents[1]
MARKER = "CEILING-SHORTCUT-14"
NEEDS = 18  # 018_erasure.sql: the first migration the fallbacks stand in for


def marked_lines() -> list[str]:
    return [f"{p.relative_to(ROOT)}:{n}" for p in sorted((ROOT / "app").rglob("*.py"))
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if MARKER in line]


def test_no_ceiling_shortcut_outlives_its_ceiling():
    ceiling = compose_ceiling()
    if ceiling is None or int(ceiling) >= NEEDS:  # int(): "016" is 16, compared as a number
        assert marked_lines() == [], f"MIGRATIONS_MAX is {ceiling}: delete the {MARKER} fallbacks"
    else:  # below 018 the fallback is needed: a misspelled marker would make the check above pass vacuously
        assert marked_lines(), f"MIGRATIONS_MAX is {ceiling} but no {MARKER} marker was found in app/"
