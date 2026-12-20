"""Generate every fake fixture, deterministically (fixed random seed).

    python scripts/make_fixtures.py

Writes:
  fixtures/itviec_export.json      ITviec board export (JSON, Vietnamese field names)
  fixtures/itviec_export.zip       the same JSON inside a ZIP, as ITviec hands it out (byte-for-byte repeatable)
  fixtures/topdev_export.csv       TopDev board export (CSV)
  fixtures/linkedin_export.csv     LinkedIn board export (CSV)
  fixtures/seed/carbon_bank.json   Carbon Bank: branches, people already in the pool, hires, PeopleCore workers
  fixtures/seed/silico.json        Silico: engineers (ATS + Bench ERP), submittals
  fixtures/clinic_task2_ids.md     clinic task 2 sheet: 5 candidates from the board exports, each with a valid ID and a typo

Everything is obviously fake: emails @example.vn, phones +84 900 000 xxx, national IDs start
with 999, companies are "Test Co." names. CV text never contains an email or phone.
The files are committed; app/seed.py only loads them.
"""

import csv
import json
import random
import unicodedata
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
rng = random.Random(20261203)

FAMILY = ["Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Huỳnh", "Phan", "Vũ", "Đặng", "Bùi", "Đỗ", "Hồ", "Ngô", "Dương", "Lý"]
MIDDLE = ["Văn", "Thị", "Minh", "Đức", "Thu", "Ngọc", "Quang", "Hải", "Thanh", "Gia", "Bảo", "Hoài"]
GIVEN = ["An", "Bình", "Châu", "Dũng", "Giang", "Hà", "Hùng", "Khánh", "Lan", "Linh", "Long", "Mai", "Nam",
         "Phúc", "Quân", "Sơn", "Tâm", "Thảo", "Trang", "Tuấn", "Vy", "Yến", "Huy", "Nhi", "Phong", "Kiên"]
RESERVED_NAMES = {"Vũ Minh Khải"}  # the exec_band_L9 candidate; never generated at random

CB_ROLES = [
    ("Chuyên viên Phân tích Tín dụng", "Credit Analyst", ["Credit Risk", "Excel", "IFRS 9", "SQL"]),
    ("Chuyên viên Quan hệ Khách hàng", "Relationship Manager", ["Sales", "KYC", "CRM", "Negotiation"]),
    ("Giao dịch viên", "Bank Teller", ["Cash Handling", "Customer Service", "Core Banking"]),
    ("Kỹ sư Phần mềm", "Software Engineer", ["Java", "Spring", "Oracle", "Microservices"]),
    ("Chuyên viên Tuân thủ", "Compliance Officer", ["AML", "Basel III", "Policy Writing"]),
    ("Kiểm toán viên Nội bộ", "Internal Auditor", ["Audit", "COSO", "Risk Assessment"]),
    ("Chuyên viên Phân tích Dữ liệu", "Data Analyst", ["Python", "SQL", "Power BI", "Statistics"]),
    ("Chuyên viên An ninh Mạng", "Security Analyst", ["SIEM", "ISO 27001", "Incident Response"]),
]
ENG_STACKS = [
    ["Go", "Kubernetes", "PostgreSQL"], ["Go", "gRPC", "AWS"], ["Java", "Spring", "Kafka"],
    ["Python", "Django", "PostgreSQL"], ["React", "TypeScript", "Node.js"], ["Kotlin", "Android"],
    [".NET", "C#", "Azure"], ["Python", "PyTorch", "MLOps"], ["Swift", "iOS"], ["Java", "AWS", "Terraform"],
]
CITIES = [("HN", "Hà Nội", 12), ("HCM", "TP. Hồ Chí Minh", 12), ("DN", "Đà Nẵng", 4), ("HP", "Hải Phòng", 4),
          ("CT", "Cần Thơ", 4), ("NT", "Nha Trang", 2), ("HUE", "Huế", 2), ("QN", "Quảng Ninh", 2)]
SILICO_CLIENTS = ["Test Client Nordlys (fake)", "Test Client Kestrel (fake)", "Test Client Ottawa Labs (fake)",
                  "Test Client Bremen Freight (fake)", "Test Client Sakura Pay (fake)"]


# --- small helpers ---------------------------------------------------------------------------

def ascii_slug(name: str) -> str:
    plain = unicodedata.normalize("NFD", name.replace("Đ", "D").replace("đ", "d"))
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    return ".".join(plain.lower().split())


_used_names: set[str] = set()


def new_name() -> str:
    while True:
        name = f"{rng.choice(FAMILY)} {rng.choice(MIDDLE)} {rng.choice(GIVEN)}"
        if name not in _used_names and name not in RESERVED_NAMES:
            _used_names.add(name)
            return name


_phone_counter = iter(range(101, 999))


def new_phone() -> str:
    """Local format 0900000NNN: the +84 900 000 xxx range, obviously fake."""
    return f"0900000{next(_phone_counter):03d}"


def phone_as(local: str, style: str) -> str:
    rest = local[1:]  # 900000NNN
    return {
        "local": f"{local[:4]} {local[4:7]} {local[7:]}",          # 0900 000 123
        "e164": f"+84{rest}",                                        # +84900000123
        "dashed": f"84-{rest[:3]}-{rest[3:6]}-{rest[6:]}",          # 84-900-000-123
    }[style]


_national_ids: set[str] = set()


def new_cccd() -> str:
    while True:
        cccd = "999" + "".join(rng.choice("0123456789") for _ in range(9))
        if cccd not in _national_ids:
            _national_ids.add(cccd)
            return cccd


def cv_text(name: str, role_vn: str, role_en: str, skills: list[str], years: int) -> str:
    """A bilingual VN/EN CV of 4-9 "pages". No email or phone, ever."""
    pages = rng.randint(4, 9)
    out = []
    for n in range(1, pages + 1):
        lines = [f"--- Trang {n} / Page {n} ---"]
        if n == 1:
            lines += [
                f"Họ tên / Name: {name}",
                f"Vị trí mong muốn / Target role: {role_vn} / {role_en}",
                f"Số năm kinh nghiệm / Years of experience: {years}",
                f"Kỹ năng / Skills: {', '.join(skills)}",
                "Tóm tắt: Ứng viên có nền tảng vững, chủ động và cẩn thận trong công việc.",
                "Summary: Solid foundation, proactive and careful at work. (Test data.)",
            ]
        elif n == 2:
            co = rng.randint(1, 99)
            lines += [
                "Kinh nghiệm làm việc / Work Experience",
                f"Công ty TNHH Thử Nghiệm Số {co} / Test Co. No. {co} ({2026 - years}–nay / present)",
                f"- Đảm nhiệm vai trò {role_vn}, phối hợp với các phòng ban liên quan.",
                f"- Worked as {role_en}, coordinating with related departments.",
                f"- Ứng dụng {skills[0]} để cải thiện quy trình, giảm 20% thời gian xử lý.",
                f"- Applied {skills[0]} to improve a process, cutting handling time by 20%.",
            ]
        elif n == 3:
            lines += [
                "Học vấn / Education",
                f"Đại học Thử Nghiệm Quốc gia / National Test University, {2026 - years - 4}",
                "Chuyên ngành / Major: " + rng.choice(["Tài chính / Finance", "Công nghệ thông tin / IT",
                                                       "Kinh tế / Economics", "Kỹ thuật phần mềm / Software Engineering"]),
                "Chứng chỉ / Certificates: " + rng.choice(["IELTS 7.0 (test)", "TOEIC 850 (test)", "AWS SAA (test)", "CFA L1 (test)"]),
            ]
        else:
            topic = rng.choice(["Dự án / Projects", "Hoạt động / Activities", "Thành tích / Achievements",
                                "Kinh nghiệm bổ sung / Additional Experience"])
            lines += [
                topic,
                f"- Dự án nội bộ số {rng.randint(1, 50)}: triển khai {rng.choice(skills)} cho nhóm {rng.randint(3, 12)} người.",
                f"- Internal project no. {rng.randint(1, 50)}: rolled out {rng.choice(skills)} for a team of {rng.randint(3, 12)}.",
                "- Tham gia đào tạo nội bộ, hướng dẫn nhân sự mới. / Ran internal training and onboarding.",
            ]
        out.append("\n".join(lines))
    return "\n\n".join(out)


def make_person(role=None, email_domain="example.vn") -> dict:
    name = new_name()
    role_vn, role_en, skills = role or rng.choice(CB_ROLES)
    years = rng.randint(1, 15)
    return {
        "name": name,
        "email": f"test.{ascii_slug(name)}@{email_domain}",
        "phone": new_phone(),
        "role_vn": role_vn,
        "role_en": role_en,
        "skills": skills,
        "years": years,
        "cv": cv_text(name, role_vn, role_en, skills, years),
    }


# --- board exports ---------------------------------------------------------------------------

def build_board_exports():
    """46 real people + the email changer + 2 malformed rows = 65 rows; 11 people on 2-3 boards."""
    people = [make_person() for _ in range(46)]
    boards = {"itviec": [], "topdev": [], "linkedin": []}
    order = ["itviec", "topdev", "linkedin"]

    # 10 cross-board people: 4 on all three boards, 6 on two. Some match only by email
    # (phone missing on one board), some only by phone (different email on one board).
    multi = people[:10]
    for i, p in enumerate(multi):
        on = order if i < 4 else rng.sample(order, 2)
        for j, board in enumerate(on):
            row = dict(p)
            if j > 0 and i % 3 == 1:
                row["phone"] = ""                                   # match by email only
            if j > 0 and i % 3 == 2:
                row["email"] = f"test.{ascii_slug(p['name'])}.work@example.vn"  # match by phone only
            if board == "linkedin" and row["email"]:
                row["email"] = row["email"].title()                 # case differs, same person
            boards[board].append(row)
    # Everyone else appears once; fill the boards to 22 / 20 / 20.
    singles = people[10:]
    targets = {"itviec": 22, "topdev": 19, "linkedin": 19}  # + 1 malformed each for topdev / linkedin
    for p in singles:
        board = min(targets, key=lambda b: len(boards[b]) - targets[b])
        boards[board].append(dict(p))
    # The email changer (SPEC-01, AC-01-19): matched by phone, the newer TopDev export brings a NEW email;
    # the later LinkedIn export has only the OLD email and no phone. Dedupe must still find one person,
    # because it matches against every email and phone ever seen (candidate_sources), not just the newest.
    changer = make_person()
    boards["itviec"].append(dict(changer))
    boards["topdev"].append(dict(changer, email=changer["email"].replace("@", ".new@")))
    boards["linkedin"].append(dict(changer, phone=""))
    for board in ("topdev", "linkedin"):
        cv = cv_text("(không rõ / unknown)", "Không rõ", "Unknown", ["N/A"], 0)
        boards[board].append({"name": "", "email": "", "phone": "", "skills": [], "years": 0,
                              "role_vn": "", "role_en": "", "cv": cv})
    for rows in boards.values():
        rng.shuffle(rows)
    return people, boards


def write_itviec_zip(json_bytes: bytes):
    """The ITviec JSON inside a ZIP. The timestamp, the OS flag and the file mode are fixed, so a rerun writes the same bytes."""
    info = zipfile.ZipInfo("itviec_export.json", date_time=(2026, 12, 3, 8, 0, 0))
    info.create_system = 3  # Unix, whatever machine this runs on
    info.external_attr = 0o644 << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(FIXTURES / "itviec_export.zip", "w") as archive:
        archive.writestr(info, json_bytes, compresslevel=9)


def write_board_exports(boards):
    FIXTURES.mkdir(exist_ok=True)
    itviec = {
        "export_id": "ITV-TEST-20261203-01",
        "generated_at": "2026-12-03T08:00:00+07:00",
        "note": "Mock ITviec export shape (our own). Real ITviec ZIP exports expire after 48 hours.",
        "candidates": [
            {
                "itviec_id": f"ITV-{1000 + n}",
                "ho_ten": r["name"],
                "email": r["email"],
                "so_dien_thoai": phone_as(r["phone"], "local") if r["phone"] else "",
                "ky_nang": r["skills"],
                "kinh_nghiem_nam": r["years"],
                "cv_text": r["cv"],
            }
            for n, r in enumerate(boards["itviec"])
        ],
    }
    (FIXTURES / "itviec_export.json").write_text(json.dumps(itviec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_itviec_zip((FIXTURES / "itviec_export.json").read_bytes())

    with open(FIXTURES / "topdev_export.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["topdev_id", "full_name", "email", "phone", "skills", "years_experience", "cv_text"])
        for n, r in enumerate(boards["topdev"]):
            w.writerow([f"TD-{5000 + n}", r["name"], r["email"],
                        phone_as(r["phone"], "e164") if r["phone"] else "",
                        ";".join(r["skills"]), r["years"], r["cv"]])

    with open(FIXTURES / "linkedin_export.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Profile URL", "First Name", "Last Name", "Email Address", "Phone Number", "Headline", "Skills", "Summary"])
        for n, r in enumerate(boards["linkedin"]):
            first, _, last = r["name"].rpartition(" ") if r["name"] else ("", "", "")
            w.writerow([f"https://linkedin.example.vn/in/test-{n:03d}", first, last, r["email"],
                        phone_as(r["phone"], "dashed") if r["phone"] else "",
                        r["role_en"], ", ".join(r["skills"]), r["cv"]])


# --- Carbon Bank seed ------------------------------------------------------------------------

def build_carbon_bank(board_people):
    branches = [{"code": f"CB-{code}-{n:02d}", "name": f"Chi nhánh {city} {n:02d} (test)"}
                for code, city, count in CITIES for n in range(1, count + 1)]
    assert len(branches) == 42

    # 15 people already in the pool: 5 also in today's board exports (picked from the
    # people who appear on one board only), 10 who are not.
    overlap = board_people[10:15]
    pool = [{"name": p["name"], "email": p["email"], "phone": p["phone"], "skills": p["skills"],
             "seniority": None, "cv": p["cv"], "in_board_exports": True} for p in overlap]
    for _ in range(10):
        p = make_person()
        pool.append({"name": p["name"], "email": p["email"], "phone": p["phone"], "skills": p["skills"],
                     "seniority": None, "cv": p["cv"], "in_board_exports": False})

    exec_l9 = {
        "name": "Vũ Minh Khải",
        "email": "test.vu.minh.khai.exec@example.vn",
        "phone": new_phone(),
        "skills": ["Treasury", "ALM", "Executive Leadership"],
        "cv": cv_text("Vũ Minh Khải", "Giám đốc Khối Nguồn vốn", "Head of Treasury",
                      ["Treasury", "ALM", "Executive Leadership"], 18),
    }

    workers = [{"national_id": new_cccd(), "name": new_name(), "branch_code": rng.choice(branches)["code"]}
               for _ in range(30)]

    # 3 accepted offers, for people in the pool who are not in the board exports.
    hires = [
        {"pool_index": 5, "national_id": new_cccd(), "branch_code": "CB-HN-01", "start_in_days": 14,
         "case": "valid"},
        {"pool_index": 6, "national_id": "99900012345", "branch_code": "CB-HCM-03", "start_in_days": 14,
         "case": "bad_cccd_11_digits"},
        {"pool_index": 7, "national_id": new_cccd(), "branch_code": "CB-DN-02", "start_in_days": 21,
         "case": "payroll_lock_demo"},
    ]
    return {"branches": branches, "pool": pool, "exec_band_L9": exec_l9, "hires": hires,
            "peoplecore_workers": workers}


# --- Silico seed -----------------------------------------------------------------------------

# The demo's first choice (ERP-ENG-111), written by hand: the random CV said 2 years and a Finance degree for a senior.
SENIOR_GO_CV = """\
--- Trang 1 / Page 1 ---
Họ tên / Name: {name}
Vị trí mong muốn / Target role: Kỹ sư Backend Go cao cấp / Senior Go Backend Engineer
Số năm kinh nghiệm / Years of experience: 6
Kỹ năng / Skills: Go, gRPC, AWS
Tóm tắt: Sáu năm phát triển backend bằng Go, chuyên thiết kế dịch vụ gRPC và vận hành trên AWS.
Summary: Six years of backend development in Go, focused on designing gRPC services and running them on AWS. (Test data.)

--- Trang 2 / Page 2 ---
Kinh nghiệm làm việc / Work Experience
Công ty TNHH Thử Nghiệm Số 2 / Test Co. No. 2 (2023–nay / present)
Kỹ sư Backend Go cao cấp / Senior Go Backend Engineer
- Thiết kế 12 dịch vụ Go giao tiếp qua gRPC cho hệ thống đơn hàng, xử lý 8.000 yêu cầu mỗi giây.
- Designed 12 Go services communicating over gRPC for an order system, handling 8,000 requests a second.
- Giảm độ trễ p99 của dịch vụ thanh toán từ 450 xuống 120 mili giây.
- Cut the p99 latency of the payment service from 450 to 120 milliseconds.
- Hướng dẫn ba kỹ sư và chủ trì review thiết kế hằng tuần.
- Mentored three engineers and led the weekly design review.

--- Trang 3 / Page 3 ---
Kinh nghiệm làm việc (tiếp) / Work Experience (continued)
Công ty TNHH Thử Nghiệm Số 14 / Test Co. No. 14 (2020–2023)
Kỹ sư Backend / Backend Engineer
- Phát triển API bằng Go cho ứng dụng giao hàng, triển khai trên AWS (ECS, RDS, SQS).
- Built Go APIs for a delivery app, deployed on AWS (ECS, RDS, SQS).
- Chuyển bốn API nội bộ từ REST sang gRPC, giảm 30% thời gian phản hồi.
- Moved four internal APIs from REST to gRPC, cutting response time by 30%.

--- Trang 4 / Page 4 ---
Học vấn / Education
Đại học Thử Nghiệm Quốc gia / National Test University, 2016–2020
Chuyên ngành / Major: Khoa học Máy tính / Computer Science
Chứng chỉ / Certificates: AWS SAA (test)"""

def build_silico():
    engineers = []
    for n in range(40):
        stack = ENG_STACKS[n % len(ENG_STACKS)]
        seniority = ["junior", "mid", "senior"][n % 3]
        name = new_name()
        engineers.append({
            "erp_id": f"ERP-ENG-{100 + n}",
            "name": name,
            "email": f"test.{ascii_slug(name)}@silico.example.vn",
            "phone": new_phone(),
            "skills": stack,
            "seniority": seniority,
            "availability": "assigned",
            "current_client": SILICO_CLIENTS[n % len(SILICO_CLIENTS)],
            "rolloff_in_days": None,
            "cv": cv_text(name, "Kỹ sư Phần mềm", "Software Engineer", stack, rng.randint(1, 12)),
        })

    # 8 engineers on the bench already: none of them is a Senior Go engineer.
    bench = [e for e in engineers if not ("Go" in e["skills"] and e["seniority"] == "senior")][:8]
    for e in bench:
        e["availability"] = "available"
        e["current_client"] = None

    # 5 still assigned, rolling off soon. Exactly one Senior Go engineer: the clinic task 3 answer.
    assigned = [e for e in engineers if e["availability"] == "assigned"]
    senior_go = [e for e in assigned if "Go" in e["skills"] and e["seniority"] == "senior"]
    senior_go[0]["cv"] = SENIOR_GO_CV.format(name=senior_go[0]["name"])  # after every random draw, so no other fixture moves
    others = [e for e in assigned if not ("Go" in e["skills"] and e["seniority"] == "senior")]
    rolling = [senior_go[0]] + others[-4:]
    for i, e in enumerate(rolling):
        e["rolloff_in_days"] = 3 + i

    # Active submittals. One rolling-off engineer is active in both Pod A and Pod B (the collision case).
    collision = rolling[1]
    submittals = [
        {"erp_id": collision["erp_id"], "pod_id": "pod-a", "contacted_days_ago": 2},
        {"erp_id": collision["erp_id"], "pod_id": "pod-b", "contacted_days_ago": 9},
    ]
    for e, pod in zip(bench[:4], ["pod-a", "pod-b", "pod-c", "pod-c"]):
        submittals.append({"erp_id": e["erp_id"], "pod_id": pod, "contacted_days_ago": rng.randint(1, 10)})
    return {"engineers": engineers, "submittals": submittals}


# --- clinic task 2 sheet ---------------------------------------------------------------------

SHEET_STEPS = """\
# Clinic task 2: hand an accepted offer over to PeopleCore

One row of the table below is yours. Everything here is fake. Do these steps in order:

1. Open your candidate (Pool, search the name) and use **Record accepted offer** with the typo ID from your row.
   Pick any branch and any start date. The ID is rejected at once, with a reason.
2. Open the PeopleCore simulator (http://localhost:8001/sim/peoplecore) and turn the payroll lock on (press **on**).
3. Back on the candidate, fix the ID: type the valid ID from your row into the form that is shown again, and record the offer.
4. Look at the Hires page: your hire is validated, then held (waiting for the payroll lock to lift).
5. In the simulator, turn the payroll lock off (press **off**). Within a few seconds your hire is sent.

At the end the Hires page has one row for your candidate, and the event console shows the same hire through every state.

"""


def build_clinic_sheet(board_people):
    """Five people who exist after the three exports are imported, appear on one board only (so they are created, not
    merged) and are not in the seeded pool, each with a valid fake CCCD and the same ID with one digit dropped.
    Its own random generator, so adding or changing the sheet never moves any other fixture."""
    sheet_rng = random.Random(20261204)
    taken = set(_national_ids)  # every ID the seed already uses
    rows = []
    for person in board_people[15:20]:  # people[0:10] are on several boards, [10:15] are in the seeded pool
        while True:
            valid = "999" + "".join(sheet_rng.choice("0123456789") for _ in range(9))
            cut = sheet_rng.randrange(3, 12)  # never drop one of the leading 999
            typo = valid[:cut] + valid[cut + 1:]
            if valid not in taken and typo not in taken:
                taken |= {valid, typo}
                break
        rows.append((person["name"], valid, typo))
    table = ["| # | Candidate | Valid ID | Typo |", "| --- | --- | --- | --- |"]
    table += [f"| {n} | {name} | `{valid}` | `{typo}` |" for n, (name, valid, typo) in enumerate(rows, start=1)]
    (FIXTURES / "clinic_task2_ids.md").write_text(SHEET_STEPS + "\n".join(table) + "\n", encoding="utf-8")


def main():
    board_people, boards = build_board_exports()
    write_board_exports(boards)
    seed_dir = FIXTURES / "seed"
    seed_dir.mkdir(parents=True, exist_ok=True)
    for name, data in [("carbon_bank.json", build_carbon_bank(board_people)), ("silico.json", build_silico())]:
        (seed_dir / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    build_clinic_sheet(board_people)
    print({b: len(r) for b, r in boards.items()}, "rows written to fixtures/")


if __name__ == "__main__":
    main()
