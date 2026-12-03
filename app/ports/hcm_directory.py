from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class HireCheck:
    ok: bool
    reason: str | None = None  # a short reason code for the recruiter, e.g. "national_id_duplicate"


class HcmDirectoryPort(Protocol):
    """Is this hire valid in the client's HR system? (Reads only; allowed during a payroll lock.)"""

    def check_hire(self, national_id: str, branch_code: str) -> HireCheck: ...
