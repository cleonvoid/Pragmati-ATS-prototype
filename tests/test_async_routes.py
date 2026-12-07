"""An async def route never runs a DB transaction on the event loop (CLAUDE.md Rules, Dec 7, C-09-007).

A transaction blocks: while it waits (a row lock, a slow query) the whole event loop waits with it, and every other request
stalls. proof_09's revoke race found this in the guest approve route. An async route may open a transaction only through
run_in_threadpool (passing the function, not calling it); otherwise it must be a plain def, which FastAPI already runs in
the threadpool.

The scan reads app/web and app/adapters/inbound with ast. For each async route it collects the names it calls (not inside
nested functions: those run only when something calls them), and fails on a *_tx helper or a module function that opens
one, directly or through other module functions.
shortcut: calls into another module's functions aren't followed; upgrade to a cross-module call graph if routes start
calling transaction code in another web module.
"""

import ast
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
DIRS = ("web", "adapters/inbound")
ROUTE_METHODS = {"get", "post", "put", "patch", "delete", "api_route"}


def _called(node) -> set[str]:
    out, stack = set(), list(ast.iter_child_nodes(node))
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(n, ast.Call):
            f = n.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            if name:
                out.add(name)
        stack.extend(ast.iter_child_nodes(n))
    return out


def _is_route(decorator) -> bool:
    return isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute) and decorator.func.attr in ROUTE_METHODS


def blocking_async_routes(source: str, filename: str) -> list[str]:
    funcs = {n.name: n for n in ast.parse(source).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    opens = {name for name, f in funcs.items() if any(c.endswith("_tx") for c in _called(f))}
    grew = True
    while grew:
        grew = False
        for name, f in funcs.items():
            if name not in opens and _called(f) & opens:
                opens.add(name)
                grew = True
    bad = []
    for f in funcs.values():
        if isinstance(f, ast.AsyncFunctionDef) and any(_is_route(d) for d in f.decorator_list):
            hits = sorted(c for c in _called(f) if c.endswith("_tx") or c in opens)
            if hits:
                bad.append(f"{filename}:{f.lineno} {f.name} calls {hits}")
    return bad


def test_no_async_route_runs_a_transaction_on_the_event_loop():
    files = [p for d in DIRS for p in (APP / d).rglob("*.py")]
    assert len(files) > 5
    bad = [hit for p in files for hit in blocking_async_routes(p.read_text(encoding="utf-8"), str(p.relative_to(APP)))]
    assert bad == [], bad


PLANTED = '''
@router.post("/a")
async def direct(request):
    with guest_tx("t", "l") as conn:
        pass

def _helper(request):
    with tenant_tx(request) as conn:
        return 1

def _outer(request):
    return _helper(request)

@router.post("/b")
async def through_helpers(request):
    body = await request.body()
    return _outer(request)

@router.post("/c")
async def in_threadpool(request):
    def work(conn):
        return conn
    return await run_in_threadpool(_outer, request)

@router.post("/d")
def plain(request):
    with tenant_tx(request) as conn:
        pass
'''


def test_the_scan_catches_planted_cases():
    """Planted-case check: a direct *_tx, one reached through two module functions (the old approve line), and not the
    threadpool form or a plain def."""
    bad = blocking_async_routes(PLANTED, "planted.py")
    assert [b.split(" ")[1] for b in bad] == ["direct", "through_helpers"], bad
