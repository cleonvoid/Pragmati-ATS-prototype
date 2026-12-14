"""FIX-18: masking gaps that leaked past both the masker and the leftover check (review C-2, H-12.1-2).

Each case was shown leaking on Dec 14 (`_mask_text` left the value and `find_leftovers` found nothing). The masker now
masks it, and where the form is simple the check also holds it back on its own (it is written apart on purpose).

Name keyword for `pytest -k`: fix18.
"""

import pytest

# (raw line, the personal value that must not be in the masked text)
LEAKS = {
    "pipe_columns_address": ("Skills: Python | Địa chỉ: 123 Lê Lợi, Q1 | Giới tính: Nam", "123 Lê Lợi"),
    "pipe_columns_birth": ("Skills: Python | Ngày sinh: 01/02/1995 | Giới tính: Nam", "01/02/1995"),
    "pipe_columns_gender": ("Skills: Go | Giới tính: Nam", "Nam"),
    "spaced_at_and_dots": ("Email: dev.ops @ acme . vn", "acme"),
    "spaced_at": ("Liên hệ dev.ops @ acme.vn", "acme"),
    "spaced_last_dot": ("Liên hệ dev.ops@acme . vn", "acme"),
    "long_ending": ("bob [at] acme [dot] digital", "acme"),
    "underscore_phone": ("SĐT 0912_345_678", "345"),
    "comma_phone": ("SĐT 0912,345,678", "345"),
    "underscore_cccd": ("CCCD 001_299_012_001", "299"),
    "address_line_two": ("Địa chỉ: 12 Lê Lợi\nPhường Bến Nghé, Quận 1, TP HCM", "Bến Nghé"),
    "sinh_nam": ("Sinh năm 1995 tại Hà Nội", "1995"),
    "born_iso_date": ("born 1995-05-15", "05-15"),
    "telegram": ("Telegram t.me/devops_vn", "devops_vn"),
    "x_handle": ("x.com/devopsvn", "devopsvn"),
}
# The check finds these in the raw text by itself (address line two and an ISO date are masker-only: see FIX-18.md).
CHECK_CATCHES = [k for k in LEAKS if k not in ("address_line_two", "born_iso_date", "pipe_columns_gender")]


def masked(text: str, tenant: str = "carbon_bank") -> str:
    from app.config.tenants import TENANTS
    from app.core import masking as m

    known = m.KnownValues(names=(), emails=(), phones=(), national_ids=())
    return m._mask_text(m._normalise(text), known, TENANTS[tenant]["masking"])[0]


@pytest.mark.parametrize("case", LEAKS)
@pytest.mark.parametrize("tenant", ["carbon_bank", "silico"])
def test_fix18_the_masker_masks_it(case, tenant):
    raw, value = LEAKS[case]
    out = masked(raw, tenant)
    assert value not in out, out


@pytest.mark.parametrize("case", CHECK_CATCHES)
def test_fix18_the_check_holds_it_back_on_its_own(case):
    from app.core.leftover_check import find_leftovers

    assert find_leftovers(LEAKS[case][0], [], check_money=False) != []


@pytest.mark.parametrize("text", ["Revenue grew 3x in 2021", "Go | Python | Kubernetes", "Address: [ADDRESS]",
                                  "Lead at FPT (2019 – 2023)", "IP 10.10.100.254", "01.2019 - 12.2021",
                                  "Tagged @devops.team in Slack", "Codility (92/100, 2024)"])
def test_fix18_ordinary_lines_are_left_alone(text):
    from app.core.leftover_check import find_leftovers

    assert masked(text) == text
    assert find_leftovers(text, [], check_money=False) == []


@pytest.mark.parametrize("line", ["Call 0912-345-678 first", "Ask t.me/devops_vn", "Mail dev.ops @ acme . vn",
                                  "ID 001_299_012_001"])
def test_fix18_criteria_with_a_contact_are_refused(line):
    from app.core.screening import criteria_refusal

    assert criteria_refusal([line]) == "looks_personal"
