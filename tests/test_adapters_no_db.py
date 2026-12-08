"""AC-02-16: outbound adapters never receive a database connection (CLAUDE.md Rules, decided Dec 4).

Inbound adapters (app/adapters/inbound/: the REST API and the unified import) open the transaction and set the tenant
context (Week 2: "tenant context set per transaction at the inbound port"), so they are not scanned. Every other module
under app/adapters/ is an outbound adapter: it gets what the core read for it, in memory, and nothing else. So it must
not import psycopg or the app's database layer, and no function in it may take a parameter named `conn`.
"""

import ast
from pathlib import Path

ADAPTERS = Path(__file__).resolve().parent.parent / "app" / "adapters"
DB_MODULES = ("psycopg", "app.db")


def outbound_modules(folder: Path) -> list[Path]:
    return [p for p in sorted(folder.rglob("*.py")) if "inbound" not in p.relative_to(folder).parts]


def find_db_use(folder: Path) -> list[tuple[str, int, str]]:
    """(file, line, what) for every database import or `conn` parameter in an outbound adapter."""
    hits = []
    for path in outbound_modules(folder):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""] + [f"{node.module}.{a.name}" for a in node.names]
            else:
                names = []
            for name in names:
                if any(name == m or name.startswith(m + ".") for m in DB_MODULES):
                    hits.append((str(path), node.lineno, f"imports {name}"))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                params = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
                if any(a.arg == "conn" for a in params):
                    hits.append((str(path), node.lineno, f"{node.name}() takes conn"))
    return hits


def test_adapters_outbound_ones_exist():
    """Row 02 builds the first outbound adapters, row 03 Silico's; an empty scan would prove nothing."""
    names = {p.name for p in outbound_modules(ADAPTERS)}
    assert {"peoplecore.py", "approval.py", "bench_erp.py"} <= names



def test_adapters_scoring_ones_exist():
    """Row 15 (FR-15-06): the scoring adapters are outbound too, so the scan below covers them; it must find them."""
    names = {p.relative_to(ADAPTERS).as_posix() for p in outbound_modules(ADAPTERS)}
    assert {"scoring/standin.py", "scoring/openrouter.py"} <= names, "app/adapters/scoring/ arrives with C-15-003, 005"


def test_adapters_outbound_never_touch_the_database():
    assert find_db_use(ADAPTERS) == []


def test_adapters_check_catches_a_planted_import(tmp_path):
    (tmp_path / "carbon_bank").mkdir()
    (tmp_path / "carbon_bank" / "planted.py").write_text("import psycopg\n")
    (tmp_path / "silico").mkdir()
    (tmp_path / "silico" / "planted.py").write_text("from app.db.session import tenant_tx\n\ndef send(conn, payload):\n    pass\n")
    (tmp_path / "inbound").mkdir()
    (tmp_path / "inbound" / "allowed.py").write_text("import psycopg\n")
    hits = find_db_use(tmp_path)
    assert {h[2] for h in hits} == {"imports psycopg", "imports app.db.session", "imports app.db.session.tenant_tx", "send() takes conn"}
    assert not any("inbound" in h[0] for h in hits)


# Delivery.retryable (Hoang, Dec 4): no default, every adapter sets it ---------------------------------------------


def deliveries_without_retryable(folder: Path) -> list[tuple[str, int]]:
    """(file, line) of every `Delivery(...)` call in an outbound adapter that doesn't pass `retryable`
    (as a keyword, or as the third positional argument)."""
    hits = []
    for path in outbound_modules(folder):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "Delivery":
                if "retryable" not in {k.arg for k in node.keywords} and len(node.args) < 3:
                    hits.append((str(path), node.lineno))
    return hits


def test_adapters_every_delivery_sets_retryable():
    assert deliveries_without_retryable(ADAPTERS) == []


def test_adapters_delivery_check_catches_a_missing_flag(tmp_path):
    (tmp_path / "carbon_bank").mkdir()
    (tmp_path / "carbon_bank" / "planted.py").write_text(
        "def send():\n    a = Delivery('failed', 5, detail='x')\n    b = Delivery('delivered', 5, retryable=False)\n"
        "    c = Delivery('held', 5, False)\n    return a, b, c\n"
    )
    assert deliveries_without_retryable(tmp_path) == [(str(tmp_path / "carbon_bank" / "planted.py"), 2)]


def test_adapters_delivery_without_retryable_is_a_type_error():
    """No default: a missing value fails at once, at runtime too."""
    import pytest

    from app.ports import Delivery

    with pytest.raises(TypeError):
        Delivery("failed", 5)
    assert Delivery("failed", 5, retryable=False).retryable is False
