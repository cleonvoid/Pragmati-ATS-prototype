"""Which tenant uses which adapter. The only place client differences live (ADR-2026-001).

The core never asks "which client is this?"; it asks this map for the tenant's adapter.
Adapter paths are strings: each adapter is built in the roadmap row that first uses it
(PeopleCore*: row 02, BenchErpEvents: row 03, AutoApprove: row 02).

"hire_handoff" means "this tenant's hand-off adapters exist" (decided Dec 4, SPEC-02), not "a Carbon Bank feature":
Silico's flag flips to True in row 03, when NoHcmDirectory and BenchErpEvents are built.
"""

from importlib import import_module

TENANTS = {
    "carbon_bank": {
        "name": "Carbon Bank",
        "pods": ["cb-ta"],
        "pod_names": {"cb-ta": "Talent Acquisition"},
        "hire_handoff": True,
        "handoff_system_name": "PeopleCore",  # what messages call the client's system; the core never names it
        "adapters": {
            "hcm_directory": "app.adapters.carbon_bank.PeopleCoreDirectory",
            "hiring_events": "app.adapters.carbon_bank.PeopleCoreHandoff",
            "approval": "app.adapters.auto_approve.AutoApprove",
        },
    },
    "silico": {
        "name": "Silico",
        "pods": ["pod-a", "pod-b", "pod-c"],
        "pod_names": {"pod-a": "Pod A", "pod-b": "Pod B", "pod-c": "Pod C"},
        "hire_handoff": False,
        "handoff_system_name": "Bench ERP",
        "adapters": {
            "hcm_directory": "app.adapters.silico.NoHcmDirectory",
            "hiring_events": "app.adapters.silico.BenchErpEvents",
            "approval": "app.adapters.auto_approve.AutoApprove",
        },
    },
}

# The header picker. A JWT is only accepted if its (tenant_id, pod_id, role) is one of these.
PERSONAS = {
    "cb_recruiter": {"label": "Carbon Bank · Recruiter", "tenant_id": "carbon_bank", "pod_id": "cb-ta", "role": "recruiter"},
    "cb_hr_exec": {"label": "Carbon Bank · HR exec", "tenant_id": "carbon_bank", "pod_id": "cb-ta", "role": "hr_exec"},
    "silico_pod_a": {"label": "Silico · Pod A", "tenant_id": "silico", "pod_id": "pod-a", "role": "recruiter"},
    "silico_pod_b": {"label": "Silico · Pod B", "tenant_id": "silico", "pod_id": "pod-b", "role": "recruiter"},
    "silico_pod_c": {"label": "Silico · Pod C", "tenant_id": "silico", "pod_id": "pod-c", "role": "recruiter"},
}


def find_persona(tenant_id: str, pod_id: str, role: str) -> str | None:
    """The persona key for this exact combination, or None if it isn't one we issue."""
    for key, p in PERSONAS.items():
        if (p["tenant_id"], p["pod_id"], p["role"]) == (tenant_id, pod_id, role):
            return key
    return None


def system_name(tenant_id: str) -> str:
    """How this tenant's messages name its hand-off system ("PeopleCore", "Bench ERP"). The core's messages are templates
    with a {system} slot; the web layer and the worker fill it from here, so no client's system is named in app/core/."""
    return TENANTS[tenant_id]["handoff_system_name"]


def adapter(tenant_id: str, port: str):
    """A new instance of the adapter this tenant uses for `port` ("hcm_directory", "hiring_events" or "approval").
    The path in TENANTS is "package.module.ClassName"; the class is imported only when asked for."""
    module_path, class_name = TENANTS[tenant_id]["adapters"][port].rsplit(".", 1)
    return getattr(import_module(module_path), class_name)()
