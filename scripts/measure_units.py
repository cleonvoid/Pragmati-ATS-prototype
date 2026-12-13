#!/usr/bin/env python3
"""Counts the app in the Data Room's units (docs/clinic Data Room v2.0, section 4 and line 19): modules, workflows,
services, API contracts and UI components, per capability layer, split Shared core | Carbon Bank | Silico.
Method (README, section 4): config counts on the client side, so a workflow that is "core + config" is one shared
engine unit plus one config unit per client that uses it; an "adapter" workflow is one shared engine unit plus one
adapter unit per client. Workflows are read from the README capability table (one source of truth).
The simulators (app/sims) are outside systems and are left out. Run: python3 scripts/measure_units.py
A file with no layer below is an error, so the mapping stays complete."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAYERS = {1: "Ingestion, parsing and AI trust", 2: "Privacy, redaction and security",
          3: "Candidate master, workflows and reviews", 4: "External ports and sync"}

# module path (under app/, without .py) -> layer; the client is read from the path or listed in CLIENT
MODULES = {
    1: "adapters/inbound/boards adapters/inbound/rest_api adapters/inbound/review_fix adapters/inbound/unified_import "
       "adapters/scoring/openrouter adapters/scoring/sim adapters/scoring/standin core/ai_switch core/imports "
       "core/screening core/spend ports/scoring web/imports web/screening web/settings_ai",
    2: "core/erasure core/events core/identity core/leftover_check core/locks core/masking core/retention db/migrate "
       "db/session retention web/access_log web/auth web/erasure web/guest_auth",
    3: "adapters/carbon_bank/approval adapters/silico/approval config/tenants core/impact core/interviews core/offers "
       "core/placements core/pool core/requisitions core/shortlists main ports/approval settings web/guest web/impact "
       "web/inspector web/interviews web/offers web/pool web/requisitions web/routes web/shortlists",
    4: "adapters/carbon_bank/peoplecore adapters/silico/bench_erp adapters/inbound/erp_events adapters/job_boards/sim_boards "
       "adapters/signing core/availability core/hires core/outbox core/postings ports/hcm_directory ports/hiring_events "
       "ports/job_boards web/careers web/hires worker",
}
CLIENT = {"adapters/inbound/erp_events": "silico"}  # the Bench ERP inbound adapter; the rest comes from the folder name

TEMPLATES = {
    1: "_band_justification _evidence_card_body _evidence_panel _fault_status _fix_status _import_panel _review_row "
       "_screening_confirm _screening_results imports screening_run",
    2: "_erase_panel _events blind_cv erase_confirm login",
    3: "_collision_warning _inspector _inspector_ai _job_row _journey _offer_form _pool_chips _pool_results base "
       "candidate candidate_missing guest_base guest_error guest_item guest_list home impact interview interviews job "
       "job_missing link_created offer offers pool pool_withdrawn requisition requisitions shortlist shortlists",
    4: "_held_row _hire_row careers hire_missing hires",
}
CSS = {"app": (3, None), "tokens": (3, None), "silico-theme": (3, "silico")}
SERVICES = {"app": 3, "worker": 4, "db": 2, "init": 2}  # compose services; sims is an outside system
# outbound calls to a client's own system: one contract each (the adapter's HTTP paths)
CONTRACTS = {"carbon_bank": ["/api/directory/check", "/api/hires"], "silico": ["/api/placements"]}
PORTS = {"approval": 3, "hcm_directory": 4, "hiring_events": 4, "job_boards": 4, "scoring": 1}

counts = {}  # (layer, column, unit type) -> n; column is "shared", "carbon_bank" or "silico"
def add(layer, column, kind, n=1):
    counts[(layer, column or "shared", kind)] = counts.get((layer, column or "shared", kind), 0) + n

def client_of(path):
    if path in CLIENT: return CLIENT[path]
    return next((c for c in ("carbon_bank", "silico") if f"adapters/{c}/" in path), None)

layer_of = {m: layer for layer, names in MODULES.items() for m in names.split()}
files = sorted(str(p.relative_to(ROOT / "app"))[:-3] for p in (ROOT / "app").rglob("*.py")
               if p.name != "__init__.py" and "sims" not in p.parts and p.name != "seed.py")
for f in files:
    if f not in layer_of: sys.exit(f"no layer for module {f}")
    add(layer_of[f], client_of(f), "modules")
    n = len(re.findall(r"^@router\.(?:get|post|put|delete|patch)", (ROOT / "app" / f"{f}.py").read_text(), re.M))
    add(layer_of[f], client_of(f), "API contracts", n)
for m in layer_of:
    if m not in files: sys.exit(f"layer given for a module that does not exist: {m}")

for port, layer in PORTS.items():
    if not (ROOT / f"app/ports/{port}.py").exists(): sys.exit(f"no port {port}")
    add(layer, None, "API contracts")
for client, paths in CONTRACTS.items(): add(4, client, "API contracts", len(paths))

tpl_layer = {t: layer for layer, names in TEMPLATES.items() for t in names.split()}
for p in sorted((ROOT / "app/web/templates").glob("*.html")):
    if p.stem not in tpl_layer: sys.exit(f"no layer for template {p.name}")
    add(tpl_layer[p.stem], None, "UI components")
for p in sorted((ROOT / "app/web/static").glob("*.css")):
    layer, client = CSS[p.stem]
    add(layer, client, "UI components")

for s, layer in SERVICES.items(): add(layer, None, "services")

rows = re.findall(r"^\| (\d+) \| .*? \| (\d) \| (Core \+ config|Core|Adapter) \| (Both|Silico only|Carbon Bank only) \|",
                  (ROOT / "README.md").read_text(), re.M)
if len(rows) != 26: sys.exit(f"expected 26 capabilities in the README table, found {len(rows)}")
for _, layer, cls, used in rows:
    add(int(layer), None, "workflows")  # the shared engine
    if cls == "Core": continue
    for client, name in (("carbon_bank", "Carbon Bank"), ("silico", "Silico")):
        if used in ("Both", f"{name} only"): add(int(layer), client, "workflows")

COLS = ("shared", "carbon_bank", "silico")
KINDS = ("modules", "workflows", "services", "API contracts", "UI components")
def total(layer=None, kind=None):
    return [sum(n for (l, c, k), n in counts.items() if c == col and (layer is None or l == layer) and (kind is None or k == kind)) for col in COLS]
def line(label, t):
    s = sum(t)
    return f"| {label} | " + " | ".join(f"{n} ({100 * n / s:.1f}%)" for n in t) + f" | {s} |"
head = "| {} | Shared core | Carbon Bank | Silico | Total |\n| --- | ---: | ---: | ---: | ---: |"
print(head.format("Capability layer"))
for l, name in LAYERS.items(): print(line(f"{l}. {name}", total(layer=l)))
print(line("**All layers**", total()))
print()
print(head.format("Unit type"))
for k in KINDS: print(line(k, total(kind=k)))
print(line("**All units**", total()))
print()
print("| Layer | " + " | ".join(f"{c}: {k}" for c in COLS for k in KINDS) + " |")
for l in LAYERS: print(f"| {l} | " + " | ".join(str(counts.get((l, c, k), 0)) for c in COLS for k in KINDS) + " |")
