"""C-10-002: ApprovalPort's adapters and the database's approval_steps agree (SPEC-10 FR-10-02, 03, 08; AC-10-12).

Name keywords for `pytest -k`: approval_port.
"""

import importlib.util

from app.config import tenants


def test_approval_port_adapters_by_tenant():
    cb = tenants.adapter("carbon_bank", "approval")
    si = tenants.adapter("silico", "approval")
    assert type(cb).__name__ == "MatrixApproval" and type(si).__name__ == "ClientErpApproval"
    assert cb.steps() == ("branch", "hq_risk")
    assert cb.offer_steps(True) == ("branch",) and cb.offer_steps(False) == ("branch", "hq_risk")
    assert (cb.step_for("branch_manager"), cb.step_for("risk_approver"), cb.step_for("recruiter"),
            cb.step_for("hr_exec")) == ("branch", "hq_risk", None, None)
    assert si.steps() == () and si.offer_steps(True) == () and si.offer_steps(False) == () and si.step_for("recruiter") is None
    assert cb.is_approved("carbon_bank", "x") and si.is_approved("silico", "x"), "hires unchanged until row 12 (Q2)"


def test_approval_port_auto_approve_is_gone():
    assert importlib.util.find_spec("app.adapters.auto_approve") is None


def test_approval_port_approval_steps_match_the_adapters(admin_conn):
    rows = set(admin_conn.execute("select tenant_id, step, db_role from approval_steps").fetchall())
    expected = set()
    for tenant_id in tenants.TENANTS:
        approval = tenants.adapter(tenant_id, "approval")
        for persona in tenants.PERSONAS.values():
            if persona["tenant_id"] != tenant_id:
                continue
            step = approval.step_for(persona["role"])
            if step is not None:
                expected.add((tenant_id, step, tenants.approver_db_role(persona["role"])))
        assert {s for t, s, _ in expected if t == tenant_id} == set(approval.steps()), tenant_id
    assert rows == expected
