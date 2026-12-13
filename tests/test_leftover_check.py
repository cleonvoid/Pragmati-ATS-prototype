"""Row 08 (SPEC-08 FR-08-08): the leftover check, written independently of the masker.

`app/core/leftover_check.py` `find_leftovers(text, name_parts, *, check_money)` returns codes only. It must catch each kind
on planted values, ignore what A1/A2 say it must ignore, and share no code or rule list with the masker (AC-08-05, AC-08-06).
Money (Dec 7): an amount counts only within the same line or ~6 words of a salary cue (the cue list lives in leftover_check.py),
and a thousand-grouped number next to a currency is an amount, not a 9+ digit id.
"""

import ast
import json
import re
import unicodedata
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent / "app"
CASES = json.loads((APP.parent / "fixtures" / "cv_pii" / "cases.json").read_text(encoding="utf-8"))["cases"]
CODES = {"leftover_name_part", "leftover_email", "leftover_digits", "leftover_url", "leftover_money", "leftover_label"}
STDLIB_OK = {"re", "unicodedata", "typing", "dataclasses", "__future__", "collections", "functools"}


def find_leftovers(*args, **kw):
    from app.core.leftover_check import find_leftovers as f  # imported here: a missing module fails one test, not collection

    return f(*args, **kw)


@pytest.mark.parametrize(
    "text, name, check_money, code",
    [
        ("Liên hệ Bình sau.", "Lý Minh Bình", False, "leftover_name_part"),  # with diacritics
        ("Contact Binh later.", "Lý Minh Bình", False, "leftover_name_part"),  # without diacritics, Title-case
        ("BINH", "Lý Minh Bình", False, "leftover_name_part"),  # ALL CAPS
        ("Gặp Hòa.", "Trần Thị Hoà", False, "leftover_name_part"),  # new tone style vs an old-style name (A1)
        ("Gặp Thuý.", "Nguyễn Văn Thúy", False, "leftover_name_part"),  # old tone style vs a new-style name (A1)
        ("Dương Lan ký hợp đồng.", "Dương Ngọc Lan", False, "leftover_name_part"),  # family + given (a sequence)
        ("gặp dương ngọc lan", "Dương Ngọc Lan", False, "leftover_name_part"),  # the full name, lower case
        ("Ngọc Lan Dương", "Dương Ngọc Lan", False, "leftover_name_part"),  # middle + given + family
        ("x test.cvpii.a@example.vn y", "", False, "leftover_email"),
        ("id 123456789 here", "", False, "leftover_digits"),
        ("ITviec: 0977 000 105", "", False, "leftover_digits"),  # A3: single spaces
        ("LinkedIn: 84-977-000-105", "", False, "leftover_digits"),  # A3: dashes
        ("Phone 0977.000.105", "", False, "leftover_digits"),  # A3: dots
        ("see https://x.example.vn/a", "", False, "leftover_url"),
        ("see www.example.vn", "", False, "leftover_url"),
        ("linkedin.com/in/test-a", "", False, "leftover_url"),
        ("github.com/test-a", "", False, "leftover_url"),
        ("facebook.com/test.a", "", False, "leftover_url"),
        ("Lương: 45.000.000 VND", "", True, "leftover_money"),
        ("Lương: 45,000,000 đ", "", True, "leftover_money"),
        ("Mong muốn 45 triệu", "", True, "leftover_money"),
        ("Salary 2,500 USD", "", True, "leftover_money"),
        ("Salary $2,500", "", True, "leftover_money"),
        ("Hiện nhận 35 triệu/tháng", "", True, "leftover_money"),  # a cue right after the amount
        ("Thu nhập hiện tại khoảng 40 triệu", "", True, "leftover_money"),  # a cue within ~6 words before it
        ("CCCD 001.299.000.108", "", False, "leftover_digits"),  # dotted, but no currency: still an id
        ("CCCD 079.095.001.234", "", False, "leftover_digits"),  # four dotted groups, but not an IPv4 address (leading 0)
        ("ĐT: (0977) 000 105", "", False, "leftover_digits"),  # C-08-003b: brackets around the first group
        ("Tel: (024) 3826 1234", "", False, "leftover_digits"),  # a landline in brackets
        # Audit, Dec 7: runs of spaces or tabs around one separator (PDF-to-text layout), and a slash
        ("Phone: 0977 - 000 - 105", "", False, "leftover_digits"),
        ("0977  000  105", "", False, "leftover_digits"),
        ("0977/000/105", "", False, "leftover_digits"),
        ("ĐT: 0977 – 000 – 105", "", False, "leftover_digits"),  # en dashes
        ("Mobile:	0977	000	105", "", False, "leftover_digits"),  # tabs
        # Labels (C-08-002, Hoang Dec 7): a known attribute or address label followed by anything but a placeholder
        ("Địa chỉ / Address: 12 Đường Thử Nghiệm", "", False, "leftover_label"),
        ("ĐỊA CHỈ: Quận 5", "", False, "leftover_label"),  # case-insensitive
        (unicodedata.normalize("NFD", "Nơi ở: Hà Nội"), "", False, "leftover_label"),  # NFD text
        ("Năm sinh / Birth year: 1995", "", False, "leftover_label"),
        ("Ngày sinh: [BIRTH_DATE], Quận 5", "", False, "leftover_label"),  # a placeholder, then more
        ("Địa chỉ: 12 Lê Lợi", "", False, "leftover_label"),
        ("| Giới tính | Nữ |", "", False, "leftover_label"),  # a table row
        ("DOB  01/02/1998", "", False, "leftover_label"),  # 2+ spaces (PDF table layout)
        ("• Tôn giáo: Phật giáo", "", False, "leftover_label"),  # a bullet
        ("Nơi ở - Quận 5\tHà Nội", "", False, "leftover_label"),  # a dash
        ("Địa chỉ:\n12 Lê Lợi, Quận 1", "", False, "leftover_label"),  # C-08-003b: the value on the next line
        ("Ngày sinh 01/02/1998", "", False, "leftover_label"),  # a date right after a birth label
        ("Sinh ngày 01/02/1998", "", False, "leftover_label"),
        ("Birthday: 01/02/1998", "", False, "leftover_label"),
        ("Date of birth: 01/01/1995", "", False, "leftover_label"),
        ("Giới tính / Gender: Nam", "", False, "leftover_label"),
        ("Dân tộc / Ethnicity: Kinh", "", False, "leftover_label"),
        ("Tôn giáo / Religion: Không", "", False, "leftover_label"),
        ("Tình trạng hôn nhân / Marital status: Độc thân", "", False, "leftover_label"),
    ],
)
def test_catches_each_kind(text, name, check_money, code):
    found = find_leftovers(text, name.split(), check_money=check_money)
    assert code in found, f"{code} not found"


@pytest.mark.parametrize(
    "text, name, check_money",
    [
        # Every detector has at least three realistic prose lines that must not fire (Hoang, Dec 7): the 121 fixtures
        # are no evidence against false alarms for words they never contain.
        # name parts
        ("Số năm kinh nghiệm / Years of experience: 4", "Lê Hoài Nam", False),  # năm ≠ Nam (A1)
        ("trung bình và bình thường", "Lý Minh Bình", False),  # lowercase lone name part (A2)
        ("Phát triển hệ thống thanh toán cho ngân hàng.", "Nguyễn Văn Thanh", False),
        # email
        ("Used @Transactional and @Async in Spring Boot services.", "", False),
        ("Hỗ trợ khách hàng 24/7 @ chi nhánh Hà Nội.", "", False),
        ("Tagged @devops.team in Slack for each release.", "", False),
        # digits
        ("Phiên bản 2.3.1 lên 3.0.0, Java 17, Spring 6.1.", "", False),
        ("Đạt chứng chỉ ISO 27001:2013 năm 2020.", "", False),
        ("Xử lý 120 000 giao dịch mỗi ngày.", "", False),
        ("VLAN 10.10.100.254", "", False),  # C-08-003b: an IPv4 address
        ("Kinh nghiệm 01.2019-12.2021", "", False),  # a date range
        ("Kinh nghiệm 01/2019 - 12/2021", "", False),  # audit, Dec 7: slashes and spaced dash are still a date range
        ("Kinh nghiệm 01.2019  –  12.2021", "", False),  # runs of spaces around an en dash
        ("Cấp ngày 01/02/2015 tại Hà Nội", "", False),  # one date: 8 digits
        # URLs
        ("Built a GitHub Actions pipeline for 12 services.", "", False),
        ("Quảng cáo trên Facebook và LinkedIn cho chiến dịch tuyển dụng.", "", False),
        ("Dùng HTTP/2 và HTTPS cho API nội bộ.", "", False),
        ("binh", "Lý Minh Bình", False),  # lowercase, no diacritics (A2)
        ("Lý do nghỉ việc: An ninh mạng.", "Lý An", False),  # a lone family name, and a given name under 3 letters
        ("Được giới thiệu bởi gia đình Dương.", "Dương Ngọc Lan", False),  # a lone family name (Dec 7)
        ("Đại học Tôn Đức Thắng (2015-2019)", "Tôn Thị Mai", False),  # a school named after a Tôn
        ("THPT Trần Phú, đường Trần Hưng Đạo", "Trần Văn Khoa", False),  # a school and a street
        ("Mã 12345678", "", False),  # 8 digits
        ("(2014 - 2018)", "", False),  # two years, not one number
        ("Lương: 45.000.000 VND", "", False),  # money only when the profile masks salary
        ("Đạt doanh số 2.000.000.000 VND năm 2023.", "", True),  # a business amount: no salary cue, and not a 10-digit id
        ("Kinh nghiệm: quản lý 50 tỷ dư nợ tại chi nhánh.", "", True),  # no salary cue
        ("Triển khai hệ thống thanh toán xử lý 3 tỷ đồng mỗi ngày.", "", True),
        # labels: only at the start of a line and followed by a separator
        ("Configured the IP address table for 3 branches", "", False),
        ("Led a gender diversity program", "", False),
        ("Địa chỉ IP: 10.0.0.1", "", False),  # the label isn't followed by a separator
        ("Respect for religion and culture in teams", "", False),
        ("- Address customer complaints within 24h", "", False),
        ("Address-space layout randomization (ASLR) hardening.", "", False),  # C-08-003b: a dash glued to the label
        ("Reference-counted cache in Rust.", "", False),
        ("Địa chỉ:\n[ADDRESS]", "", False),  # the next-line value is a placeholder
        ("Địa chỉ / Address: [ADDRESS]", "", False),  # labels followed by placeholders only
        ("Giới tính / Gender: [GENDER]", "", False),
        ("Ngày sinh / Date of birth: [BIRTH_DATE] ([AGE])", "", False),
        ("Tình trạng hôn nhân / Marital status: [MARITAL_STATUS]", "", False),
        ("Địa chỉ:", "", False),  # a label with nothing after it
    ],
)
def test_ignores(text, name, check_money):
    assert find_leftovers(text, name.split(), check_money=check_money) == []


def test_returns_codes_only():
    planted = "Bình test.cvpii.a@example.vn 0977000105 https://github.com/test-a 45.000.000 VND"
    found = find_leftovers(planted, ["Lý", "Minh", "Bình"], check_money=True)
    assert set(found) <= CODES and found, found
    assert all(value not in planted for value in found), "a returned value is text from the CV"


MONEY = {"carbon_bank": True, "silico": False}  # D1: the money check runs only where salary is masked
NAME_OR_PAGE_LINE = re.compile(r"^(?:-+ .* -+|Page \d+ of \d+|Họ tên / Name:.*)$")


def test_check_alone_on_planted_items():
    """The check on each raw case (name line and page markers removed). Not caught, on purpose: employers (14, 26-28),
    handles (20, lowercase, so A2 leaves them to the masker), a lone family name (15, 31: never personal on its own, Dec 7)
    and the cases that plant nothing for the check (17, 23)."""
    missed = set()
    for case in CASES:
        text = "\n".join(line for line in case["cv_text"].splitlines() if not NAME_OR_PAGE_LINE.match(line))
        if not find_leftovers(text, case["name"].split(), check_money=MONEY[case["tenant"]]):
            missed.add(case["case_id"])
    expected = {"CV-PII-14", "CV-PII-15", "CV-PII-17", "CV-PII-20", "CV-PII-23", "CV-PII-26", "CV-PII-27", "CV-PII-28",
                "CV-PII-31"}
    assert len(CASES) == 33 and missed == expected, f"not caught by the check alone: {sorted(missed)}"


def test_source_text_only_recovers_the_name():
    """source_text (the pre-mask CV) is read only to recover an accented name; every flag comes from the masked text."""
    name = ["Ly", "Minh", "Binh"]
    source = "Lý Minh Bình dẫn dắt. Gọi 0977 000 105, test.cvpii.x@example.vn, https://github.com/x, Lương 45 triệu"
    masked = "[NAME] dẫn dắt. Gọi [PHONE], [EMAIL], [URL], [SALARY]"
    assert find_leftovers(masked, name, check_money=True, source_text=source) == [], "values only in source_text"
    left = "Gọi 0977000105. Bình làm backend."
    found = find_leftovers(left, name, check_money=True, source_text="Unrelated text, nothing personal.")
    assert {"leftover_digits", "leftover_name_part"} <= set(found), found


def test_lone_middle_name_is_not_flagged():
    """A middle or family name is personal only inside a name sequence (Hoang, Dec 7); a lone given name still is."""
    assert find_leftovers("Thành tích / Achievements", ["Nguyễn", "Thành", "Long"], check_money=False) == []
    assert find_leftovers("Long dẫn dắt team.", ["Nguyễn", "Thành", "Long"], check_money=False) == ["leftover_name_part"]
    assert find_leftovers("Gia đình Nguyễn.", ["Nguyễn", "Thành", "Long"], check_money=False) == [], "a lone family name"
    assert find_leftovers("Nguyễn Long ký.", ["Nguyễn", "Thành", "Long"], check_money=False)[:1] == ["leftover_name_part"]


def test_leftover_codes_match_the_event_allowlist():
    """The codes find_leftovers returns are exactly the ones cv_mask_withheld may carry (besides mask_error)."""
    from app.core.events import LEFTOVER_CODES
    from app.core.leftover_check import ORDER

    assert set(ORDER) == LEFTOVER_CODES


def _imports(path: Path) -> list[tuple[str, list[str]]]:
    """(module, names) for every import in a file."""
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out += [(alias.name, []) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            out.append((node.module or "", [alias.name for alias in node.names]))
    return out


def test_is_independent():
    check_file, masking_file = APP / "core" / "leftover_check.py", APP / "core" / "masking.py"
    assert check_file.exists(), "app/core/leftover_check.py does not exist yet"
    assert masking_file.exists(), "app/core/masking.py does not exist yet"
    bad = [m for m, _ in _imports(check_file) if m.split(".")[0] not in STDLIB_OK]
    assert bad == [], f"leftover_check imports more than the standard library: {bad}"
    from_check = [(m, names) for m, names in _imports(masking_file) if m.endswith("leftover_check")]
    assert from_check == [("app.core.leftover_check", ["find_leftovers"])], (
        f"masking.py must import only find_leftovers from leftover_check, got {from_check}"
    )
    # No shared rule list: no module-level constant of the check is referenced by the masker.
    tree = ast.parse(check_file.read_text(encoding="utf-8"))
    constants = {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    used = {n.attr for n in ast.walk(ast.parse(masking_file.read_text(encoding="utf-8"))) if isinstance(n, ast.Attribute)}
    assert not (constants & used), f"masking.py uses the check's constants: {constants & used}"
