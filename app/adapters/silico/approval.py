"""Silico's ApprovalPort: the client opened the seat in its own ERP, so a requisition opens at once (SPEC-10 FR-10-03)."""


class ClientErpApproval:
    def steps(self) -> tuple[str, ...]:
        return ()

    def offer_steps(self, in_band: bool) -> tuple[str, ...]:
        return ()

    def step_for(self, role: str) -> str | None:
        return None

    def is_approved(self, tenant_id: str, subject_id: str) -> bool:
        return True  # placements: unchanged until row 12 (SPEC-10 Q2)
