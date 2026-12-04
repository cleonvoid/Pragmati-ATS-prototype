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
    """Row 02 builds the first outbound adapters; an empty scan would prove nothing."""
    names = {p.name for p in outbound_modules(ADAPTERS)}
    assert {"peoplecore.py", "auto_approve.py"} <= names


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
