"""Which tenant uses which adapter. The only place client differences live (ADR-2026-001).

The core never asks "which client is this?"; it asks this map for the tenant's adapter.
Adapter paths are strings: each adapter is built in the roadmap row that first uses it
(PeopleCore*: row 02, BenchErpEvents: row 03, MatrixApproval / ClientErpApproval: row 10).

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

Row 07 (SPEC-07) adds, per tenant, what its impact panel (GET /impact) shows:
- "impact_tiles": which tiles, in order ("import", "handoff", "rolloff", "pii").
- "impact_static": a fixed line per tile, a figure measured by a proof script and not stored in `events`; each line
  names its script.
- "impact_labels": the exact label of a live figure, where the SPEC fixes one.
- "impact_empty_notes": a line a tile shows only while it has no events, saying why this data has none.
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
            "nav": "Accepted offers",
            "tab": "Hire",  # the candidate page's tab for this person's hire
            "form_title": "Record accepted offer",
            "submit": "Record offer",
            "fields": ["national_id", "branch_code", "start_date"],
            "hint": "Only for accepted offers ready for PeopleCore hand-off. National IDs are masked.",
        },
        "handoff_events": {"sent": "handoff_sent", "failed": "handoff_failed"},
        "impact_tiles": ["import", "handoff", "pii"],
        "impact_static": {"handoff": "After the lock lifts, sent within 5 s — measured in proof_02 (AC-02-21)."},
        "impact_labels": {},
        "impact_empty_notes": {},
        "masking": {"salary": True, "employers": False},  # row 08 (D1): what a guest's blind CV hides beyond PII
        # Row 10: the requisition pages. create_in_app: recruiters and HR execs start requisitions here (with a branch);
        # step_labels: the words for each approval step (the core knows only the step codes).
        "requisition_ui": {"create_in_app": True, "branch_field": True,
                           "step_labels": {"branch": "Branch manager", "hq_risk": "HQ / Risk"},
                           "hint": "Open roles waiting for parallel Branch manager and HQ / Risk approval, or ready for AI screening.",
                           "empty_hint": "Create a new requisition below to start approvals.",
                           "close_label": "Close requisition & remove ads"},
        "interview_ui": {"default_timezone": "Asia/Ho_Chi_Minh", "has_internal_panelists": True},
        "offer_ui": {"branch_field": True, "step_labels": {"branch": "Branch manager", "hq_risk": "HQ / Risk"}},
        "erasure_roles": ["hr_exec"],  # row 14 (FR-14-06): tenant-wide roles that may erase a candidate
        # Row 16 (FR-16-06): who may pause AI screening, and how messages name them. Migration 021 seeds the same role.
        "ai_switch_role": "hr_exec",
        "ai_switch_label": "the HR exec",
        "spend_pill_roles": ["hr_exec"],  # row 21 (FR-21-01): admin roles always see the top-bar spend pill
        "payroll_lock_banner": True,  # row 19 (FR-19-04): DB-only banner when a held hire exists
        "ui_theme": {
            "data_tenant": "",
            "theme_css": None,
            "brand_name": "Pragmati ATS",
            "brand_tagline": "Recruiting workbench",
            "guest_brand": "Candidate review",
            "guest_header": False,
            "shell_layout": "left_rail",
            "show_recruiter_cost": True,
            "terms": {
                "requisition": "Requisition",
                "requisitions": "Requisitions",
                "pod": "Pod",
                "pods": "Pods",
                "bench": "Pool",
                "hiring_manager": "Hiring manager",
                "downstream_sync": "PeopleCore",
            },
        },
        # Row 17 (FR-17-11): one-click shortlist sharing wording.
        "share_ui": {"button": "Share with hiring manager", "default_label": "Hiring manager"},
        "handoff_system_name": "PeopleCore",  # what messages call the client's system; the core never names it
        "held_message": "Waiting for the payroll lock to lift",  # what a held hire says; the core holds no client word
        "posting_channels": ["itviec", "topdev", "linkedin", "careers"],  # row 13: outbound board syndication channels
        "adapters": {
            "hcm_directory": "app.adapters.carbon_bank.PeopleCoreDirectory",
            "hiring_events": "app.adapters.carbon_bank.PeopleCoreHandoff",
            "approval": "app.adapters.carbon_bank.MatrixApproval",
            "job_boards": "app.adapters.job_boards.SimJobBoards",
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
            "hint": "Confirmed client placements synced to Bench ERP.",
        },
        "handoff_events": {"sent": "webhook_delivered", "failed": "webhook_alert"},
        "impact_tiles": ["import", "rolloff", "pitch", "pii"],
        "impact_static": {"rolloff": "ATS reply to the ERP (the 202): p95 19 ms, n = 23 — measured in proof_03."},
        "impact_labels": {
            "rolloff.searchable": "roll-off received → worker makes the engineer searchable (the commit adds a few ms)",
            "pitch.acknowledged": "Double-pitch warnings acknowledged",
            "pitch.blocked": "Double-pitches blocked",
        },
        "impact_empty_notes": {
            "import": "No Silico board import in this data (the fixtures are Carbon Bank board exports).",
        },
        "availability_source": "bench_erp",
        "erp_events_secret_env": "BENCH_ERP_EVENTS_SECRET",
        "masking": {"salary": False, "employers": True},
        "requisition_ui": {"create_in_app": False, "branch_field": False, "step_labels": {},
                           "hint": "Client seats opened by Bench ERP for your pod, ready for AI screening.",
                           "empty_hint": "Seats arrive automatically when a client opens one in Bench ERP.",
                           "close_label": "Close in ATS (the Bench ERP seat stays open)"},  # seats come from the ERP
        "interview_ui": {"default_timezone": "America/New_York", "has_internal_panelists": False},
        "offer_ui": {"branch_field": False, "step_labels": {}},
        "erasure_roles": ["delivery_lead"],  # the pod-less persona (FR-14-16, C-14-006)
        "ai_switch_role": "delivery_lead",
        "ai_switch_label": "the Delivery lead",
        "spend_pill_roles": ["delivery_lead"],
        "payroll_lock_banner": False,
        "ui_theme": {
            "data_tenant": "silico",
            "theme_css": "/static/silico-theme.css",
            "brand_name": "Silico Talent Platform",
            "brand_tagline": "Standalone Pod Workbench",
            "guest_brand": "Silico Talent Platform",
            "guest_header": True,
            "shell_layout": "top_nav",
            "show_recruiter_cost": False,
            "terms": {
                "requisition": "Pod Demand",
                "requisitions": "Pod Demands",
                "pod": "Client Pod",
                "pods": "Client Pods",
                "bench": "Internal Bench (Rolling Off)",
                "hiring_manager": "Client reviewer",
                "downstream_sync": "Bench ERP",
            },
        },
        "share_ui": {"button": "Share with client", "default_label": "Client reviewer"},
        "handoff_system_name": "Bench ERP",
        "held_message": "Waiting for the Bench ERP to accept hand-offs again",
        "posting_channels": ["linkedin", "careers"],  # row 13: Silico posts only to LinkedIn and Careers
        "adapters": {
            "hcm_directory": "app.adapters.silico.NoHcmDirectory",
            "hiring_events": "app.adapters.silico.BenchErpEvents",
            "approval": "app.adapters.silico.ClientErpApproval",
            "job_boards": "app.adapters.job_boards.SimJobBoards",
        },
    },
}

# The header picker. A JWT is only accepted if its (tenant_id, pod_id, role) is one of these.
PERSONAS = {
    "cb_recruiter": {"label": "Carbon Bank · Recruiter", "tenant_id": "carbon_bank", "pod_id": "cb-ta", "role": "recruiter"},
    "cb_hr_exec": {"label": "Carbon Bank · HR exec", "tenant_id": "carbon_bank", "pod_id": "cb-ta", "role": "hr_exec"},
    # Row 10: approvers. Their requests connect as their own login role (APPROVER_DB_ROLES) and reach only /requisitions*.
    "cb_branch_manager": {"label": "Carbon Bank · Branch manager", "tenant_id": "carbon_bank", "pod_id": "cb-ta", "role": "branch_manager"},
    "cb_risk_approver": {"label": "Carbon Bank · HQ/Risk approver", "tenant_id": "carbon_bank", "pod_id": "cb-ta", "role": "risk_approver"},
    # Row 11: panelists. Their requests connect as their own login role (PANELIST_DB_ROLES) and reach only /interviews*.
    "cb_panelist_1": {"label": "Carbon Bank · Branch interviewer", "tenant_id": "carbon_bank", "pod_id": "cb-ta", "role": "panelist_1"},
    "cb_panelist_2": {"label": "Carbon Bank · Technical interviewer", "tenant_id": "carbon_bank", "pod_id": "cb-ta", "role": "panelist_2"},
    "silico_pod_a": {"label": "Silico · Pod A", "tenant_id": "silico", "pod_id": "pod-a", "role": "recruiter"},
    "silico_pod_b": {"label": "Silico · Pod B", "tenant_id": "silico", "pod_id": "pod-b", "role": "recruiter"},
    "silico_pod_c": {"label": "Silico · Pod C", "tenant_id": "silico", "pod_id": "pod-c", "role": "recruiter"},
    # Row 14 (FR-14-16, D9): tenant-wide, no pod. Reads the pool and candidate pages, erases; every pod action is a 403.
    "silico_delivery_lead": {"label": "Silico · Delivery lead", "tenant_id": "silico", "pod_id": "", "role": "delivery_lead"},
}


# Row 10: an approver persona's role → the DB login role its requests connect as (migration 013, approval_steps).
APPROVER_DB_ROLES = {"branch_manager": "pragmati_branch_approver", "risk_approver": "pragmati_risk_approver"}


def approver_db_role(role: str) -> str | None:
    """The login role an approver persona connects as, or None for a role that isn't an approver."""
    return APPROVER_DB_ROLES.get(role)


# Row 11: a panelist persona's role → the DB login role its requests connect as (migration 024, panelists).
PANELIST_DB_ROLES = {"panelist_1": "pragmati_panelist_1", "panelist_2": "pragmati_panelist_2"}


def panelist_db_role(role: str) -> str | None:
    """The login role a panelist persona connects as, or None for a role that isn't a panelist."""
    return PANELIST_DB_ROLES.get(role)


def can_see_spend_pill(tenant_id: str, role: str, inspector_on: bool) -> bool:
    """Row 21 (FR-21-01): the ledger is one platform-wide row (all clients), so the top-bar pill is FDE Inspector only:
    DEMO_INSPECTOR=1 and an admin role, or a recruiter of a tenant that allows recruiter cost (never Silico recruiters)."""
    cfg = TENANTS.get(tenant_id)
    if not cfg or not inspector_on:
        return False
    if role in cfg.get("spend_pill_roles", ()):
        return True
    return bool(cfg["ui_theme"].get("show_recruiter_cost") and role == "recruiter")


def ui_theme(tenant_id: str | None) -> dict:
    """Row 19 (FR-19-08, 09, 10): design system & white-label theme config (zero tenant branching in templates)."""
    if tenant_id and tenant_id in TENANTS:
        return TENANTS[tenant_id]["ui_theme"]
    return TENANTS["carbon_bank"]["ui_theme"]


def interview_ui(tenant_id: str) -> dict:
    """The interview pages' defaults for this tenant (row 11)."""
    return dict(TENANTS[tenant_id]["interview_ui"])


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


def requisition_ui(tenant_id: str) -> dict:
    """The requisition pages' words and fields for this tenant (row 10): {"create_in_app", "branch_field", "step_labels"}."""
    return dict(TENANTS[tenant_id]["requisition_ui"])


def offer_ui(tenant_id: str) -> dict:
    """The offer pages' fields and step labels for this tenant (row 12)."""
    return dict(TENANTS[tenant_id]["offer_ui"])


def posting_channels(tenant_id: str) -> list[str]:
    """The job board channels configured for this tenant (row 13, SPEC-13 FR-13-01)."""
    return list(TENANTS[tenant_id]["posting_channels"])


def masking_profile(tenant_id: str) -> dict:
    """What a blind CV hides beyond personal data (row 08, D1): {"salary": bool, "employers": bool}."""
    return dict(TENANTS[tenant_id]["masking"])


def erasure_roles(tenant_id: str) -> list[str]:
    """Who may erase a candidate (row 14, FR-14-06). The web layer decides; the core never sees a role it must trust."""
    return list(TENANTS[tenant_id]["erasure_roles"])


def ai_switch_role(tenant_id: str) -> str:
    """The persona role that may pause or resume this tenant's AI screening (row 16). The DB enforces the seeded copy."""
    return TENANTS[tenant_id]["ai_switch_role"]


def ai_switch_label(tenant_id: str) -> str:
    """How a message names that role: "Ask the HR exec to resume it." """
    return TENANTS[tenant_id]["ai_switch_label"]


def share_ui(tenant_id: str) -> dict:
    """Shortlist share button and default reviewer label (row 17, FR-17-11)."""
    return dict(TENANTS[tenant_id]["share_ui"])


def locks_candidate(tenant_id: str) -> bool:
    """Whether confirming a hire places the candidate (the multi-pod lock). The web layer passes it to the core."""
    return bool(TENANTS[tenant_id].get("placement_locks_candidate", False))


def withdrawn_banner_days(tenant_id: str) -> int:
    """How many days back the Pool banner counts withdrawn submittals. The web layer passes it to the core."""
    return int(TENANTS[tenant_id]["withdrawn_banner_days"])


def withdrawn_row_text(tenant_id: str) -> str:
    """The "Why" shown on every row of /pool/withdrawn. The web layer passes it to the template."""
    return TENANTS[tenant_id]["withdrawn_row_text"]


def impact_tiles(tenant_id: str) -> list[str]:
    """The tiles GET /impact shows for this tenant, in order (row 07)."""
    return list(TENANTS[tenant_id]["impact_tiles"])


def impact_static(tenant_id: str) -> dict:
    """{tile: fixed line} for this tenant's impact panel: figures a proof script measured, each naming its script."""
    return dict(TENANTS[tenant_id]["impact_static"])


def impact_labels(tenant_id: str) -> dict:
    """{"<tile>.<figure>": label} where SPEC-07 fixes a live figure's exact words."""
    return dict(TENANTS[tenant_id]["impact_labels"])


def impact_empty_notes(tenant_id: str) -> dict:
    """{tile: line} shown only while that tile has no events (row 07, AC-07-15)."""
    return dict(TENANTS[tenant_id]["impact_empty_notes"])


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
