"""AC-00-11: the core has no client branches (Week 2 ADR-2026-001, graded).

Fails if a tenant id, a tenant display name, or "carbon" / "silico" appears
anywhere in app/core/. Which adapter a tenant uses belongs in app/config/tenants.py.

It also fails if app/core/ names a client's system: PeopleCore, VN-PaySync, Bench ERP or payroll (Hoang, Dec 4). A
message that needs the name is a template with a {system} slot, filled from the tenant's `handoff_system_name`.
"""

from pathlib import Path

CORE = Path(__file__).resolve().parent.parent / "app" / "core"


def forbidden_words():
    from app.config.tenants import TENANTS

    words = {"carbon", "silico"}
    for tenant_id, cfg in TENANTS.items():
        words.add(tenant_id.lower())
        words.add(cfg["name"].lower())
    return words


def find_tenant_names(folder):
    """Return (file, line number, word) for every tenant name found under folder."""
    words = forbidden_words()
    hits = []
    for path in sorted(Path(folder).rglob("*.py")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for word in words:
                if word in line.lower():
                    hits.append((str(path), n, word))
    return hits


def test_core_branching_none_in_app_core():
    assert CORE.is_dir(), "app/core/ must exist"
    assert find_tenant_names(CORE) == []


def test_core_branching_check_catches_a_planted_name(tmp_path):
    (tmp_path / "planted.py").write_text('if tenant == "silico":\n    pass\n')
    assert find_tenant_names(tmp_path) != []


# A client's system is as much a client difference as its name (Hoang, Dec 4).
SYSTEM_WORDS = ("peoplecore", "vn-paysync", "bench erp", "payroll")


def find_system_names(folder):
    """Return (file, line number, word) for every client-system word under folder (case-insensitive, comments included)."""
    hits = []
    for path in sorted(Path(folder).rglob("*.py")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for word in SYSTEM_WORDS:
                if word in line.lower():
                    hits.append((str(path), n, word))
    return hits


def test_core_branching_no_client_system_named_in_app_core():
    assert find_system_names(CORE) == []


def test_core_branching_system_check_catches_planted_words(tmp_path):
    (tmp_path / "planted.py").write_text(
        'MESSAGE = "Sent to PeopleCore"\n# VN-PaySync\nTEXT = "the Bench ERP says no"\nLOCK = "Payroll locked"\n'
    )
    assert {h[2] for h in find_system_names(tmp_path)} == set(SYSTEM_WORDS)


# Row 15 (AC-15-28): the core names no AI vendor either; it sees a ScoringPort and the prices the adapter declares.
VENDOR_WORDS = ("openrouter", "anthropic", "deepseek")


def find_vendor_names(folder):
    """(file, line number, word) for every AI vendor word under folder (case-insensitive, comments included)."""
    hits = []
    for path in sorted(Path(folder).rglob("*.py")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            hits += [(str(path), n, word) for word in VENDOR_WORDS if word in line.lower()]
    return hits


def test_core_branching_no_ai_vendor_named_in_app_core():
    assert find_vendor_names(CORE) == []


def test_core_branching_vendor_check_catches_planted_words(tmp_path):
    (tmp_path / "planted.py").write_text('URL = "https://openrouter.ai"\n# Anthropic\nMODEL = "deepseek-flash"\n')
    assert {h[2] for h in find_vendor_names(tmp_path)} == set(VENDOR_WORDS)


def test_core_branching_every_tenant_names_its_handoff_system():
    """The messages' words come from config: each tenant has handoff_system_name and held_message."""
    from app.config.tenants import TENANTS, message_names

    assert {t: message_names(t) for t in TENANTS} == {
        "carbon_bank": {"system": "PeopleCore", "held_message": "Waiting for the payroll lock to lift"},
        "silico": {"system": "Bench ERP", "held_message": "Waiting for the Bench ERP to accept hand-offs again"},
    }


def test_core_branching_messages_are_templates_filled_from_config():
    """The core's messages carry {system}, never a system's name; describe() fills it for the tenant at hand."""
    from app.config.tenants import message_names
    from app.core.hires import MESSAGES, describe

    assert any("{system}" in m for m in MESSAGES.values())
    for tenant, system in (("carbon_bank", "PeopleCore"), ("silico", "Bench ERP")):
        assert describe("http_error", **message_names(tenant)) == f"{system} refused this hand-off, contact HR"
    assert describe("system_locked", **message_names("carbon_bank")) == "Waiting for the payroll lock to lift"
    assert describe("system_locked", **message_names("silico")) == "Waiting for the Bench ERP to accept hand-offs again"
