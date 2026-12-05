"""Which tenant uses which adapter. The only place client differences live (ADR-2026-001).

The core never asks "which client is this?"; it asks this map for the tenant's adapter.
Adapter paths are strings: each adapter is built in the roadmap row that first uses it
(PeopleCore*: row 02, BenchErpEvents: row 03, AutoApprove: row 02).

"hire_handoff" means "this tenant's hand-off adapters exist" (decided Dec 4, SPEC-02), not "a Carbon Bank feature":
Silico's flag flips to True in row 03 (C-03-005), when NoHcmDirectory and BenchErpEvents are built.

Row 03 (SPEC-03) adds, per tenant:
- "placement_locks_candidate": confirming a hire also places the candidate (the multi-pod lock: other pods withdrawn,
  availability 'placed'). The web layer passes it to the core as an argument; Carbon Bank is False, so its hire flow
  stays exactly as PROOF-02 proved it.
- "hire_ui": the words and fields of the hires pages (nav label, the form's title, which fields it asks for).
- "handoff_events": which event names a hand-off emits when it is sent or fails for good.
- "availability_source" / "erp_events_secret_env": where roll-off events come from (candidate_sources.board) and the
  env var holding the secret that signs them. Only a tenant with both receives POST /v1/erp/events.

Row 06 (SPEC-06) adds, per tenant, the words of the withdrawn-submittals banner on the Pool page:
- "withdrawn_banner_days": how many days back the banner counts withdrawals (the list page keeps everything).
- "withdrawn_row_text": the "Why" of every row of the list. The web layer passes both on; the core and the templates
  hold neither.
"""

from importlib import import_module

TENANTS = {
    "carbon_bank": {
        "name": "Carbon Bank",
        "pods": ["cb-ta"],
        "pod_names": {"cb-ta": "Talent Acquisition"},
        "hire_handoff": True,
        "placement_locks_candidate": False,
        "withdrawn_banner_days": 14,
        "withdrawn_row_text": "Withdrawn when another pod placed this candidate",
        "hire_ui": {
            "nav": "Hires",
            "tab": "Hire",  # the candidate page's tab for this person's hire
            "form_title": "Record accepted offer",
            "submit": "Record offer",
            "fields": ["national_id", "branch_code", "start_date"],
        },
        "handoff_events": {"sent": "handoff_sent", "failed": "handoff_failed"},
        "handoff_system_name": "PeopleCore",  # what messages call the client's system; the core never names it
        "held_message": "Waiting for the payroll lock to lift",  # what a held hire says; the core holds no client word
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
        "hire_handoff": True,  # since C-03-005: NoHcmDirectory and BenchErpEvents exist
        "placement_locks_candidate": True,
        "withdrawn_banner_days": 14,
        "withdrawn_row_text": "Withdrawn when another pod placed this candidate",
        "hire_ui": {
            "nav": "Placements",
            "tab": "Placement",
            "form_title": "Record placement (client confirmed)",
            "submit": "Record placement",
            "fields": ["start_date"],
        },
        "handoff_events": {"sent": "webhook_delivered", "failed": "webhook_alert"},
        "availability_source": "bench_erp",
        "erp_events_secret_env": "BENCH_ERP_EVENTS_SECRET",
        "handoff_system_name": "Bench ERP",
        "held_message": "Waiting for the Bench ERP to accept hand-offs again",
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
    """How this tenant's messages name its hand-off system ("PeopleCore", "Bench ERP")."""
    return TENANTS[tenant_id]["handoff_system_name"]


def message_names(tenant_id: str) -> dict:
    """The words a tenant's messages are filled with: {system} and {held_message} (the whole text a held hire
    shows: "Waiting for the payroll lock to lift"). The core's messages are templates; the web layer fills them with
    `describe(code, **message_names(tenant_id))`, so no client's system is named in app/core/."""
    cfg = TENANTS[tenant_id]
    return {"system": cfg["handoff_system_name"], "held_message": cfg["held_message"]}


def handoff_events(tenant_id: str) -> dict:
    """The event names a hand-off emits: {"sent": ..., "failed": ...}. The worker passes them to the core."""
    return dict(TENANTS[tenant_id]["handoff_events"])


def hire_ui(tenant_id: str) -> dict:
    """The hires pages' words and fields for this tenant: {"nav", "form_title", "submit", "fields"}."""
    return TENANTS[tenant_id]["hire_ui"]


def locks_candidate(tenant_id: str) -> bool:
    """Whether confirming a hire places the candidate (the multi-pod lock). The web layer passes it to the core."""
    return bool(TENANTS[tenant_id].get("placement_locks_candidate", False))


def withdrawn_banner_days(tenant_id: str) -> int:
    """How many days back the Pool banner counts withdrawn submittals. The web layer passes it to the core."""
    return int(TENANTS[tenant_id]["withdrawn_banner_days"])


def withdrawn_row_text(tenant_id: str) -> str:
    """The "Why" shown on every row of /pool/withdrawn. The web layer passes it to the template."""
    return TENANTS[tenant_id]["withdrawn_row_text"]


def erp_event_tenants() -> list[tuple[str, str, str]]:
    """(tenant_id, availability_source, secret env var name) for every tenant that receives roll-off events."""
    return [
        (tenant_id, cfg["availability_source"], cfg["erp_events_secret_env"])
        for tenant_id, cfg in TENANTS.items()
        if cfg.get("availability_source") and cfg.get("erp_events_secret_env")
    ]


def adapter(tenant_id: str, port: str):
    """A new instance of the adapter this tenant uses for `port` ("hcm_directory", "hiring_events" or "approval").
    The path in TENANTS is "package.module.ClassName"; the class is imported only when asked for."""
    module_path, class_name = TENANTS[tenant_id]["adapters"][port].rsplit(".", 1)
    return getattr(import_module(module_path), class_name)()
