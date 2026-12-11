from typing import Protocol


class ApprovalPort(Protocol):
    """Who must approve, and has an offer or placement been approved (row 10, SPEC-10 FR-10-02).

    - steps(): the steps that must all approve before a requisition opens; () means it opens at once.
    - step_for(role): the step a persona role decides, or None if that role approves nothing.
    - is_approved(): hires; still yes in both adapters until row 12.
    The database repeats steps() and step_for() in approval_steps (one login role per step); a test keeps them equal."""

    def steps(self) -> tuple[str, ...]: ...

    def offer_steps(self, in_band: bool) -> tuple[str, ...]: ...

    def step_for(self, role: str) -> str | None: ...

    def is_approved(self, tenant_id: str, subject_id: str) -> bool: ...
