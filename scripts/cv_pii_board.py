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


# Calibration long CVs (row 15, C-15-009; test DB only, loaded by scripts/live_15.py calibrate) ---------------------------
# 10 bilingual CVs of 15,000–28,000 characters: 5 senior and 5 junior by their own text. The first 4,096 characters are
# generic (contacts, summary, interests: no years, no skills, no dates, no leadership); the decisive evidence (years, the
# criteria's key skills, leading and mentoring) comes after character 4,096, where the as-is system cut every CV.
AS_IS_TRUNCATION = 4096
GENERIC = [
    "Tóm tắt / Summary: Ứng viên cẩn thận, chủ động và giao tiếp tốt. / Careful, proactive, communicates well. (Test data.)",
    "Sở thích / Interests: đọc sách, chạy bộ, nhiếp ảnh phong cảnh. / Reading, running, landscape photography.",
    "Ngoại ngữ / Languages: Tiếng Việt (bản ngữ), Tiếng Anh (giao tiếp). / Vietnamese (native), English (conversational).",
    "Mục tiêu / Goal: làm việc trong môi trường chuyên nghiệp và học hỏi thêm. / Work in a professional setting and keep learning.",
    "Hoạt động / Activities: tham gia câu lạc bộ cờ vua của phường. / Member of the ward chess club.",
    "Điểm mạnh / Strengths: tỉ mỉ, đúng giờ, ghi chép rõ ràng. / Detail-minded, punctual, keeps clear notes.",
    "Địa điểm mong muốn / Preferred location: Hà Nội hoặc TP. Hồ Chí Minh. / Hanoi or Ho Chi Minh City.",
    "Ghi chú / Note: sẵn sàng đi công tác ngắn ngày. / Open to short business trips.",
]
SENIOR_YEARS = (9, 10, 11, 12, 14)
JUNIOR_YEARS = (0, 1, 1, 2, 2)


def _generic(prefix: str, until: int) -> str:
    """Numbered generic lines until the text reaches the given length. Deterministic."""
    text, k = prefix, 0
    while len(text) < until:
        text += f"{k + 1}. {GENERIC[k % len(GENERIC)]}\n"
        k += 1
    return text


def _decisive(level: str, n: int, years: int) -> str:
    if level == "senior":
        return (f"\nKinh nghiệm làm việc / Work Experience\n"
                f"Số năm kinh nghiệm / Years of experience: {years}\n"
                f"Công ty Thử Nghiệm Số {n} / Test Company {n} ({2026 - years + 4}–nay / present)\n"
                "- Kỹ sư phần mềm chính: dẫn dắt nhóm 6 kỹ sư và kèm cặp 3 lập trình viên mới. / Lead Software Engineer: led a "
                "team of 6 engineers and mentored 3 junior developers.\n"
                "- Xây dựng và vận hành dịch vụ production bằng Go và Python (API thanh toán, 2 triệu yêu cầu mỗi ngày). / Built "
                "and ran production services in Go and Python (payments API, 2 million requests a day).\n"
                f"Công ty Mẫu Số {n} / Sample Company {n} ({2026 - years}–{2026 - years + 4})\n"
                "- Phát triển hệ thống backend bằng Java trên môi trường production. / Developed backend systems in Java in "
                "production.\n\n")
    return (f"\nKinh nghiệm làm việc / Work Experience\n"
            f"Số năm kinh nghiệm / Years of experience: {years}\n"
            f"Công ty Thử Nghiệm Số {n} / Test Company {n} (2025–nay / present)\n"
            "- Thực tập sinh: hỗ trợ kiểm thử thủ công và viết tài liệu. / Intern: helped with manual testing and "
            "documentation.\n"
            "- Học Python qua các bài tập ở trường đại học. / Learned Python through university exercises.\n\n")


def calibration_long_cvs() -> list[dict]:
    """[{stem, level, person, cv}] for the 10 long calibration CVs. Names and contacts are obviously fake."""
    cvs = []
    for i in range(10):
        level, years = ("senior", SENIOR_YEARS[i // 2]) if i % 2 == 0 else ("junior", JUNIOR_YEARS[i // 2])
        n = i + 1
        person = {"name": f"Lương Thị Dài {chr(65 + i)}", "email": f"test.calib.long{n:02d}@example.vn",
                  "phone": f"0977{160 + i:06d}"}
        header = (f"--- Trang 1 / Page 1 ---\nHọ tên / Name: {person['name']}\nEmail: {person['email']}\n"
                  f"Điện thoại / Phone: {person['phone']}\nVị trí mong muốn / Target role: Kỹ sư phần mềm / Software Engineer\n")
        target = 15_000 + i * 1_400  # 15,000 … 27,600
        head = _generic(header, AS_IS_TRUNCATION + 200)  # generic past the cut, with a margin
        cv = _generic(head + _decisive(level, n, years) + "--- Trang 2 / Page 2 ---\n", target)
        cvs.append({"stem": f"long_{level}_{n:02d}", "level": level, "person": person, "cv": cv})
    return cvs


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
