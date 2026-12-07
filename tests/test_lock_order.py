"""The one lock order for rows (CLAUDE.md Rules): outbox row → candidate row → hire row → submittals.

1. Structural: every row lock (`for update` / `for share` …) on `candidates`, `hires` or `import_rows` (SPEC-05) is inside
   `app.core.locks.lock_for_update`, which always takes the candidate first, then the hire. A source scan, like
   test_no_core_branching, fails on any other.
2. One true interleaving: Retry vs the worker, the pair whose order changed at C-03-006. The worker pauses just after its
   first lock (its outbox row) while Retry runs as far as it can; then both finish. With the right order Retry waits
   at its first lock (the same outbox row) and then succeeds. With the old order (hire before outbox row) each would hold
   a row the other needs: a deadlock, which this test must fail on (checked once against a copy with the old order).

The race tests in test_placement_lock.py prove the waiting and the end states of the other pairs.
"""

import ast
import re
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

from conftest import engineer_id, events_named, hire, login, place
from test_placement_lock import LOCK_TIMEOUT, assert_waits_on, web_in_thread

APP = Path(__file__).resolve().parent.parent / "app"
HELPER_FILE, HELPER = APP / "core" / "locks.py", "lock_for_update"
ROW_LOCK = re.compile(r"\bfor\s+(update|no\s+key\s+update|share|key\s+share)\b", re.IGNORECASE)
LOCK_ONLY = re.compile(r"^\s*for\s+(update|no\s+key\s+update|share|key\s+share)\b[\s\w]*$", re.IGNORECASE)
# import_rows: SPEC-05, Dec 5. shortlists and guest_links: row 09 (Hoang, PLAN-09 STOP: their locks go through the helper too).
LOCKED_TABLES = re.compile(r"\b(candidates|hires|import_rows|shortlists|guest_links)\b", re.IGNORECASE)


# 1. Structural ------------------------------------------------------------------------------------------------------


def _docstrings(tree) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                ids.add(id(first.value))
    return ids


def _strings(tree):
    """(node, text) for every string literal; an f-string's text is its literal parts joined. Adjacent literals
    ("select … " "from hires …") are one node already."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node, node.value
        elif isinstance(node, ast.JoinedStr):
            yield node, "".join(v.value for v in node.values if isinstance(v, ast.Constant))


def find_row_locks_outside_helper(folder: Path, helper_file: Path = HELPER_FILE) -> list[tuple[str, int]]:
    """(file, line) of every row lock on candidates or hires outside lock_for_update, and of every string that is only a
    lock clause (" for update", glued onto a query elsewhere, would dodge the first check)."""
    hits = []
    for path in sorted(folder.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        allowed = set()
        if path.resolve() == helper_file.resolve():
            for fn in ast.walk(tree):
                if isinstance(fn, ast.FunctionDef) and fn.name == HELPER:
                    allowed |= {id(n) for n in ast.walk(fn)}
        docs = _docstrings(tree)
        for node, text in _strings(tree):
            if id(node) in allowed or id(node) in docs:
                continue
            if (ROW_LOCK.search(text) and LOCKED_TABLES.search(text)) or LOCK_ONLY.match(text):
                hits.append((str(path.relative_to(folder)), node.lineno))
    return sorted(set(hits))  # an f-string and its literal part are both nodes: one hit per line


def test_lock_order_every_candidate_and_hire_lock_is_in_the_helper():
    assert find_row_locks_outside_helper(APP) == []


def test_lock_order_scan_catches_planted_locks(tmp_path):
    """The scan isn't vacuous: each way of writing a lock outside the helper is found; the allowed ones aren't."""
    (tmp_path / "core").mkdir()
    helper = tmp_path / "core" / "locks.py"
    helper.write_text(
        '"""Docs may say: every select … for update on candidates or hires is here."""\n'
        "def lock_for_update(conn, c, h=None):\n"
        "    conn.execute('select 1 from candidates where id = %s for update', (c,))\n"
        "def other(conn, h):\n"
        "    conn.execute('select 1 from hires where id = %s for update', (h,))\n"  # line 5: outside the helper
    )
    (tmp_path / "planted.py").write_text(
        "def a(conn, flag, cid):\n"
        "    lock = ' for update' if flag else ''\n"  # line 2: a bare clause
        "    conn.execute(f'select id from candidates where id = %s{lock}', (cid,))\n"
        "    conn.execute('select h.id from hires h join candidates c on c.id = h.candidate_id '\n"
        "                 'where h.id = %s for update of h', (cid,))\n"  # line 4: adjacent literals
        "    conn.execute(f'select 1 from hires where pod_id = {cid!r} FOR NO KEY UPDATE')\n"  # line 6: f-string
        "    conn.execute('select 1 from outbox where id = %s for update', (cid,))\n"  # allowed: not candidates/hires
        "    conn.execute('select 1 from import_rows where id = %s for update', (cid,))\n"  # line 8: an import row (SPEC-05)
        "    conn.execute('select 1 from shortlists where id = %s for update', (cid,))\n"  # line 9: a shortlist row (row 09)
        "    conn.execute('select id from guest_links where id = %s for no key update', (cid,))\n"  # line 10: a link row
        "    conn.execute('select 1 from shortlist_items where shortlist_id = %s', (cid,))\n"  # allowed: no lock
    )
    assert sorted(find_row_locks_outside_helper(tmp_path, helper)) == [
        ("core/locks.py", 5), ("planted.py", 2), ("planted.py", 4), ("planted.py", 6), ("planted.py", 8),
        ("planted.py", 9), ("planted.py", 10)]


class _Recorder:
    """A stand-in connection: records each statement lock_for_update runs and answers like a found row."""

    def __init__(self):
        self.sql = []

    def execute(self, sql, params=()):
        self.sql.append(" ".join(sql.split()))
        return self

    def fetchone(self):
        return ("00000000-0000-4000-8000-000000000001", "carbon_bank", None, None)


def test_lock_helper_takes_shortlist_link_import_candidate_hire_in_that_order():
    """Row 09 (Hoang, PLAN-09 STOP): shortlist row → link row → import row → candidate row → hire row, each only if given."""
    from app.core import locks

    conn = _Recorder()
    ids = {k: str(uuid.uuid4()) for k in ("shortlist", "link", "row", "candidate", "hire")}
    locks.lock_for_update(conn, ids["candidate"], ids["hire"], import_row_id=ids["row"],
                          shortlist_id=ids["shortlist"], link_id=ids["link"])
    tables = [next(t for t in ("shortlists", "guest_links", "import_rows", "candidates", "hires") if re.search(rf"\bfrom {t}\b", s))
              for s in conn.sql]
    assert tables == ["shortlists", "guest_links", "import_rows", "candidates", "hires"], conn.sql
    assert all(ROW_LOCK.search(s) for s in conn.sql), conn.sql
    only_link = _Recorder()
    assert locks.lock_for_update(only_link, link_id=ids["link"]) is None
    assert len(only_link.sql) == 1 and "guest_links" in only_link.sql[0]


# 2. One true interleaving: Retry vs the worker ----------------------------------------------------------------------


def deadlocks(admin_conn) -> int:
    admin_conn.execute("select pg_stat_clear_snapshot()")
    return admin_conn.execute("select deadlocks from pg_stat_database where datname = current_database()").fetchone()[0]


def test_lock_order_retry_and_the_worker_interleaved_finish_without_deadlock(bench, client, admin_conn, monkeypatch, capsys):
    """A Silico placement fails for good (the ERP refuses the signature): the work transaction marks the hire `failed`,
    then the worker opens the transaction that records the failure. It locks the outbox row (marking it dead) and
    pauses there, before it asks for the candidate and the hire (on_dead). Meanwhile Pod A presses Retry.

    Right order: Retry's first lock is that same outbox row, so it waits for the worker; the worker then takes the
    candidate and the hire, commits; Retry finds the row dead and requeues it. No deadlock, no error.
    Old order (hire before outbox row): Retry would hold the candidate and the hire while waiting for the outbox row, and
    the worker would hold the outbox row while waiting for the candidate: Postgres reports a deadlock."""
    from app.core import locks

    monkeypatch.setenv("PGOPTIONS", f"-c lock_timeout={LOCK_TIMEOUT}")  # every new connection, worker and web
    monkeypatch.setenv("BENCH_ERP_WEBHOOK_SECRET", "a-different-secret")  # the ERP answers 401: a permanent failure
    login(client, "silico_pod_a")
    cid = engineer_id(admin_conn, "ERP-ENG-136")
    assert place(client, cid).status_code == 303
    hid = str(admin_conn.execute("select id from hires where candidate_id = %s", (cid,)).fetchone()[0])
    oid = str(admin_conn.execute("select id from outbox where payload->>'hire_id' = %s", (hid,)).fetchone()[0])
    deadlocks_before = deadlocks(admin_conn)

    paused, go_on, worker_state = threading.Event(), threading.Event(), {}

    def pause_the_worker_after_its_first_lock(conn):
        """Only in the worker's failure-recording transaction: there its own outbox row already reads `dead`."""
        if threading.current_thread() is not worker:
            return
        if conn.execute("select status from outbox where id = %s", (oid,)).fetchone()[0] != "dead":
            return
        worker_state["pid"] = conn.info.backend_pid
        paused.set()
        go_on.wait(10)

    monkeypatch.setattr(locks, "before_locking", pause_the_worker_after_its_first_lock)

    def work():
        from app import worker as worker_module

        try:
            worker_module.run_once()  # ONE pass: this row's try and its failure record, nothing after Retry requeues it
        except Exception as exc:
            worker_state["error"] = type(exc).__name__

    worker = threading.Thread(target=work)
    worker.start()
    assert paused.wait(10), "the worker never reached its failure-recording transaction"
    assert hire(admin_conn, hid)["status"] == "failed"  # committed by the work transaction

    retry, out = web_in_thread(monkeypatch, "silico_pod_a", lambda c: c.post(f"/hires/{hid}/retry"))
    assert_waits_on(admin_conn, SimpleNamespace(pid=worker_state["pid"]))  # Retry is blocked by the paused worker
    go_on.set()
    worker.join(timeout=15)
    retry.join(timeout=15)
    assert not worker.is_alive() and not retry.is_alive(), "still waiting: a lock cycle"

    log = capsys.readouterr().out
    assert "error" not in worker_state and "error" not in out, (worker_state, out)
    assert "Deadlock" not in log and "on_dead failed" not in log, log
    time.sleep(1.2)  # a backend reports its stats within about a second
    assert deadlocks(admin_conn) == deadlocks_before

    assert out["response"].status_code == 200, out["response"].text
    assert hire(admin_conn, hid)["status"] == "queued"
    assert admin_conn.execute("select status, attempts from outbox where id = %s", (oid,)).fetchone() == ("pending", 0)
    assert [e["reason"] for e in events_named(admin_conn, "webhook_alert", hire_id=hid)] == ["bad_signature"]
    assert len(events_named(admin_conn, "hire_retried", hire_id=hid)) == 1
