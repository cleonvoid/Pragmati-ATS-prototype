"""AC-00-11: the core has no client branches (Week 2 ADR-2026-001, graded).

Fails if a tenant id, a tenant display name, or "carbon" / "silico" appears
anywhere in app/core/. Which adapter a tenant uses belongs in app/config/tenants.py.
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
