"""ApprovalPort stub for both clients: every offer counts as approved.

Real approval flows (the hiring manager at Carbon Bank; recruiter then client at Silico) are out of scope. This exists
so the core step "confirm to offer after the approval says yes" is in the code and a real approver can replace it.
"""


class AutoApprove:
    def is_approved(self, tenant_id: str, subject_id: str) -> bool:
        return True
