"""Carbon Bank's ApprovalPort: a requisition needs the branch manager and HQ/Risk (SPEC-10 FR-10-03)."""


class MatrixApproval:
    STEPS = {"branch_manager": "branch", "risk_approver": "hq_risk"}

    def steps(self) -> tuple[str, ...]:
        return ("branch", "hq_risk")

    def offer_steps(self, in_band: bool) -> tuple[str, ...]:
        # Cross-reference: db/migrations/024_offers.sql::offers_check_send_approval mirrors this CL-3 rule
        # ('branch' only when in_band, all tenant approval_steps when out-of-band). Keep both in sync if steps change.
        return ("branch",) if in_band else ("branch", "hq_risk")

    def step_for(self, role: str) -> str | None:
        return self.STEPS.get(role)

    def is_approved(self, tenant_id: str, subject_id: str) -> bool:
        return True  # hires: unchanged until row 12 (SPEC-10 Q2)
