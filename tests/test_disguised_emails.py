"""FIX-04: disguised emails. The blind-CV masker replaces them with [EMAIL], and the leftover check, on its own, finds
them in unmasked text. Prose with the same words ("chấm công", "dot-com era", "meet at the office") fires neither.

Assumptions these tests add (FIX-04, Hoang Dec 9):
- An explicit at sign ("[at]", "(at)", "a còng", or "@" with a spelled dot) takes any ending of 2-6 letters
  ("chấm ai", "dot dev"). A plain " at " needs a known ending: com, vn, net, org, edu, io (possibly two, "com chấm vn").
- "@" and a plain " at " count when the domain is spelled with "dot", "chấm", "[dot]" or "(dot)" somewhere.
- The masker: a plain " at " with a written dot ("x at host.vn") counts only when the left part has a dot, underscore,
  plus or digit ("nguyen.van.a", "huy98"), or the host is a webmail provider (gmail, yahoo, outlook, hotmail, icloud).
- The check is broader on purpose: any lowercase word, " at ", a dotted host with a 2-6 letter ending
  ("nguyenvana at company.vn", "engineer at Tiki.vn"), so an unclear case is held back, not shown.
- Screening criteria are refused for the explicit forms and a plain " at " with a spelled dot.
"""

import re

import pytest

from app.config.tenants import TENANTS
from app.core import masking
from app.core.leftover_check import find_leftovers

NO_ONE = masking.KnownValues(names=(), emails=(), phones=(), national_ids=())

# (CV line, the parts that must not survive masking)
PLANTED = [
    ("Email: test.cvpii.a[at]example.vn", ["cvpii.a", "example"]),
    ("Email: test.cvpii.b [at] example [dot] com", ["cvpii.b", "example"]),
    ("Liên hệ: test.cvpii.c(at)example.com", ["cvpii.c", "example"]),
    ("Contact: TEST.CVPII.D (AT) EXAMPLE (DOT) VN", ["CVPII.D", "EXAMPLE"]),
    ("Mail: test.cvpii.e at example dot com", ["cvpii.e", "example"]),
    ("Mail: test.cvpii.f at example.vn", ["cvpii.f", "example"]),  # " at " between name-like parts
    ("Personal mail: testcvpiig at gmail.com", ["testcvpiig", "gmail"]),  # plain left part, webmail host
    ("Email: test.cvpii.h@example dot com", ["cvpii.h", "example"]),
    ("Email: test.cvpii.i a còng example chấm com", ["cvpii.i", "example"]),
    ("Liên hệ qua test.cvpii.j a còng gmail chấm vn nhé", ["cvpii.j", "gmail"]),
    ("Thư: test.cvpii.k@example chấm com chấm vn", ["cvpii.k", "example"]),
    ("Email cá nhân: test.cvpii.l A CÒNG example CHẤM VN", ["cvpii.l", "example"]),
    ("Email: huy [at] startup chấm ai", ["huy", "startup"]),  # any 2-6 letter ending after an explicit at sign
    ("Liên hệ: lan (at) studio dot dev", ["lan", "studio"]),
]

# An address split over two lines (Hoang, Dec 9): the masker and the check join a trigger line with its neighbour.
SPLIT = [
    ("Email: huy [at]\ngmail chấm com", ["huy", "gmail"]),
    ("Liên hệ: nguyen.van.a\n@gmail.com", ["nguyen.van.a", "gmail"]),
]

# Only the check catches these: the masker leaves them, so the CV is held back (Hoang, Dec 9).
CHECK_ONLY = [
    "Email: nguyenvana at company.vn",
    "Senior engineer at Tiki.vn, then team lead at FPT.com.vn.",
]

PROSE = [
    "Chấm công hằng ngày bằng vân tay cho 200 nhân viên.",
    "Khởi nghiệp trong thời kỳ dot-com era cuối thập niên 90.",
    "Started my career in the dot-com era and the dot com boom.",
    "Meet at the office every Monday for sprint planning.",
    "Ký hiệu @ trong email được đọc là a còng trong tiếng Việt.",
    "Hướng dẫn khách hàng gõ a còng (@) khi nhập email.",
    "Flagged tickets [at] risk in Jira and reviewed them at standup.",
    "Chấm điểm code review cho 5 bạn intern, chấm vòng phỏng vấn.",
    "Used @Transactional and @Async in Spring Boot services.",
]


def mask_line(line: str) -> str:
    return masking._mask_text(masking._normalise(line), NO_ONE, TENANTS["carbon_bank"]["masking"])[0]


@pytest.mark.parametrize("line, parts", PLANTED, ids=[p[0] for p in PLANTED])
def test_masker_replaces_a_disguised_email(line, parts):
    out = mask_line(line)
    assert "[EMAIL]" in out and not any(p.casefold() in out.casefold() for p in parts), out
    assert "leftover_email" not in find_leftovers(out, [], check_money=False), out


@pytest.mark.parametrize("line, parts", PLANTED, ids=[p[0] for p in PLANTED])
def test_check_finds_a_disguised_email(line, parts):
    assert "leftover_email" in find_leftovers(line, [], check_money=False)


@pytest.mark.parametrize("line", PROSE)
def test_prose_fires_neither(line):
    assert mask_line(line) == line
    assert "leftover_email" not in find_leftovers(line, [], check_money=False)


@pytest.mark.parametrize("line", CHECK_ONLY)
def test_check_holds_back_a_plain_at_with_a_host(line):
    assert mask_line(line) == line
    assert "leftover_email" in find_leftovers(line, [], check_money=False)


def test_criteria_refuse_a_disguised_email():
    from app.core.screening import criteria_refusal

    assert criteria_refusal(["Java 17", "Gửi CV cho huy [at] startup chấm ai"]) == "looks_personal"


def test_criteria_with_the_same_words_are_kept():
    from app.core.screening import criteria_refusal

    assert criteria_refusal(["Kinh nghiệm chấm công và dot-com era", "Meet at the office, Spring @Async"]) is None


@pytest.mark.parametrize("text, parts", SPLIT, ids=["at-then-host", "local-then-at"])
def test_masker_replaces_an_email_split_over_two_lines(text, parts):
    out = mask_line(text)
    assert "[EMAIL]" in out and not any(p.casefold() in out.casefold() for p in parts), out


@pytest.mark.parametrize("text, parts", SPLIT, ids=["at-then-host", "local-then-at"])
def test_check_finds_an_email_split_over_two_lines(text, parts):
    assert "leftover_email" in find_leftovers(text, [], check_money=False)


class Spy:
    """Wraps a compiled pattern and records every text it is run on."""

    def __init__(self, pattern):
        self.pattern, self.seen = pattern, []

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.seen.append(next(a for a in args if isinstance(a, str)))
            return getattr(self.pattern, name)(*args, **kwargs)

        return call


PROSE_PARAGRAPH = (
    "Built data pipelines that management relied on for monthly reporting.\n"
    "Data quality metrics that matter: freshness, completeness, accuracy.\n"
    "Managed a team of data engineers; automated what was manual.\n"
    "Chấm công hằng ngày cho 200 nhân viên, chấm điểm KPI theo quý."
)


def test_prose_paragraph_triggers_nothing(monkeypatch):
    """Hoang, Dec 9: "data", "that", "management", "chấm công" are not triggers; the email patterns never run."""
    spies = {"_DISGUISED_EMAIL": Spy(masking._DISGUISED_EMAIL)}
    monkeypatch.setattr(masking, "_DISGUISED_EMAIL", spies["_DISGUISED_EMAIL"])
    from app.core import leftover_check

    for name in ("EMAIL", "SPOKEN_EMAIL", "LOWERCASE_AT_HOST"):
        spies[name] = Spy(getattr(leftover_check, name))
        monkeypatch.setattr(leftover_check, name, spies[name])
    assert mask_line(PROSE_PARAGRAPH) == PROSE_PARAGRAPH
    assert find_leftovers(PROSE_PARAGRAPH, [], check_money=False) == []
    assert {name: spy.seen for name, spy in spies.items() if spy.seen} == {}


def test_lines_three_apart_are_not_joined():
    """Only pairs are read together: a name three lines above "[at] team chấm vn" is not one address."""
    text = "Liên hệ (Zalo): lan\n\n\n[at] team chấm vn"
    assert mask_line(text) == text
    assert "leftover_email" not in find_leftovers(text, [], check_money=False)
