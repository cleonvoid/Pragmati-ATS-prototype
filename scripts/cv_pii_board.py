"""Turn fixtures/cv_pii/cases.json into a TopDev board export for one tenant (row 08, SPEC-08 FR-08-13).

Used by the tests, scripts/proof_08.sh and the browser checks (PLAN-08 H-08-005-2). Prints the CSV to stdout, or writes it
to --out. Only the cases whose "tenant" matches are written; the 121 fixture CVs elsewhere in fixtures/ are not touched.

    python scripts/cv_pii_board.py --tenant carbon_bank > /tmp/cv_pii_cb.csv          # in the app container
    python scripts/cv_pii_board.py --tenant silico --out /tmp/cv_pii_si.csv
    docker compose -p ats-fullapp exec -T app python scripts/cv_pii_board.py --tenant silico > cv_pii.csv   # host
"""

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path

CASES = Path(__file__).resolve().parent.parent / "fixtures" / "cv_pii" / "cases.json"
COLUMNS = ["topdev_id", "full_name", "email", "phone", "skills", "years_experience", "cv_text"]


def load_cases() -> list[dict]:
    return json.loads(CASES.read_text(encoding="utf-8"))["cases"]


def board_csv(tenant: str) -> bytes:
    """The TopDev CSV (UTF-8) of every case for this tenant, one row each, in case order."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    for case in load_cases():
        if case["tenant"] == tenant:
            number = case["case_id"].removeprefix("CV-PII-")
            writer.writerow([f"TD-PII-{number}", case["name"], case["email"], case["phone"], "Go;SQL", 3, case["cv_text"]])
    return out.getvalue().encode("utf-8")


LONG = {"name": "Lương Thị Dài", "email": "test.cvpii.long@example.vn", "phone": "0977000150"}  # planted, obviously fake
LONG_CHARS = 25_000
FIXTURE_BOARD = CASES.parent.parent / "topdev_export.csv"


def long_cv() -> str:
    """A bilingual CV of at least LONG_CHARS characters, for the latency check (PLAN-08, Dec 7): a page with the planted
    name, email and phone, then pages 2+ of the fixture TopDev CVs (page 1, the other person's header, is left out),
    renumbered, with the planted values written again in the middle and at the end. Deterministic."""
    pages = [f"Họ tên / Name: {LONG['name']}\nEmail: {LONG['email']}\nĐiện thoại / Phone: {LONG['phone']}\n"
             "Vị trí mong muốn / Target role: Kỹ sư phần mềm / Software Engineer\n"]
    rows = list(csv.DictReader(FIXTURE_BOARD.open(encoding="utf-8")))
    for page in (p for row in rows for p in re.split(r"^--- Trang \d+ / Page \d+ ---\n", row["cv_text"], flags=re.M)[2:]):
        pages.append(page)
        if sum(map(len, pages)) >= LONG_CHARS:
            break
    middle = len(pages) // 2
    pages.insert(middle, f"Tham chiếu / Contact: {LONG['name']} ({LONG['email']}, {LONG['phone']}) dẫn dắt nhóm 6 người.\n")
    pages.append(f"Liên hệ / Contact again: {LONG['email']} · {LONG['phone']}. {LONG['name']} sẵn sàng phỏng vấn.\n")
    return "".join(f"--- Trang {n} / Page {n} ---\n{p}\n" for n, p in enumerate(pages, 1))


def long_csv() -> bytes:
    """The TopDev CSV with the one long CV (Carbon Bank)."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    writer.writerow(["TD-PII-LONG", LONG["name"], LONG["email"], LONG["phone"], "Go;SQL", 7, long_cv()])
    return out.getvalue().encode("utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tenant", required=True, choices=["carbon_bank", "silico"])
    parser.add_argument("--long", action="store_true", help="only the one ~25,000-character CV (carbon_bank), for latency")
    parser.add_argument("--out", help="write here instead of stdout")
    args = parser.parse_args()
    data = long_csv() if args.long else board_csv(args.tenant)
    if args.out:
        Path(args.out).write_bytes(data)
    else:
        sys.stdout.buffer.write(data)


if __name__ == "__main__":
    main()
