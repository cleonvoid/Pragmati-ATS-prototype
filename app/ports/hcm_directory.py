from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class HireCheck:
    ok: bool
    reason: str | None = None  # a reason code for the recruiter, e.g. "national_id_duplicate_hcm"; the core maps it to fixed text


class DirectoryUnavailable(Exception):
    """The client's HR system couldn't be asked (down, timed out, refused the key). Not the same as "invalid":
    the core answers 503 and leaves the hire as it was. The message holds no values."""


class HcmDirectoryPort(Protocol):
    """Is this hire valid in the client's HR system? Reads only, so it is allowed during a payroll lock.

    SPEC-02 FR-02-10: `hire_ref` is the hire's id, so re-validation just before sending recognises the client system's
    own record of this hire and doesn't call it a duplicate. Each client's adapter decides what it requires:
    a missing national ID or branch is the adapter's reason code, not a database error (ADR-2026-001).
    Raises DirectoryUnavailable if the system can't be reached."""

    def check_hire(self, national_id: str | None, branch_code: str | None, hire_ref: str) -> HireCheck: ...

    def check_branch(self, branch_code: str | None) -> HireCheck:
        """Is this branch one the client's HR system knows? (row 10, a requisition's branch). Raises DirectoryUnavailable."""
        ...
