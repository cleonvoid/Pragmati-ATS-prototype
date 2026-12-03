from typing import Protocol


class ApprovalPort(Protocol):
    """Has this offer or placement been approved? Stub only in this prototype (AutoApprove)."""

    def is_approved(self, tenant_id: str, subject_id: str) -> bool: ...
