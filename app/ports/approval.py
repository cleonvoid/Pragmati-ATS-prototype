from typing import Protocol


class ApprovalPort(Protocol):
    """Who must approve a requisition or an offer (rows 10 and 12, SPEC-10 FR-10-02).

    - steps(): the steps that must all approve before a requisition opens; () means it opens at once.
    - step_for(role): the step a persona role decides, or None if that role approves nothing.
    The database repeats steps() and step_for() in approval_steps (one login role per step); a test keeps them equal."""

    def steps(self) -> tuple[str, ...]: ...

    def offer_steps(self, in_band: bool) -> tuple[str, ...]: ...

    def step_for(self, role: str) -> str | None: ...

