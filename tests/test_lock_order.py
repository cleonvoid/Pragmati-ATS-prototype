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

import pytest

from conftest import engineer_id, events_named, hire, login, make_link, make_shortlist, place, set_persona, standard_candidates
from test_placement_lock import LOCK_TIMEOUT, assert_waits_on, web_in_thread

APP = Path(__file__).resolve().parent.parent / "app"
HELPER_FILE, HELPER = APP / "core" / "locks.py", "lock_for_update"
ROW_LOCK = re.compile(r"\bfor\s+(update|no\s+key\s+update|share|key\s+share)\b", re.IGNORECASE)
LOCK_ONLY = re.compile(r"^\s*for\s+(update|no\s+key\s+update|share|key\s+share)\b[\s\w]*$", re.IGNORECASE)
# import_rows: SPEC-05, Dec 5. shortlists and guest_links: row 09 (Hoang, PLAN-09 STOP: their locks go through the helper too).
# interviews: row 11 (rank 15); offers: row 12 (rank 1, before candidate/hire); job_postings: row 13 (rank 5);
# import jobs: FIX-09 (rank 6).
LOCKED_TABLES = re.compile(r"\b(candidates|hires|import_rows|shortlists|guest_links|interviews|offers|job_postings)\b", re.IGNORECASE)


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


# 1b. Row 09 (Hoang, C-09-001 STOP): no path takes the link row and then the shortlist row ------------------------------

KIND_OF_KEYWORD = {"shortlist_id": "shortlist", "link_id": "link"}  # lock_for_update takes them in this order in one call
KIND_OF_TABLE = {"shortlists": "shortlist", "guest_links": "link"}


def _is_helper_call(node) -> bool:
    return isinstance(node, ast.Call) and HELPER in (getattr(node.func, "id", None), getattr(node.func, "attr", None))


def find_link_then_shortlist(folder: Path) -> list[tuple[str, int, str]]:
    """(file, line, function) of every function that locks a guest link row and later a shortlist row: a lock_for_update
    call with link_id= before one with shortlist_id=, or a lock clause on guest_links before one on shortlists (as in the
    helper itself). One call with both keywords is in order: the helper takes the shortlist first.
    shortcut: per function, in source order; a path that spreads the two locks over two functions is covered by the
    database (the guest role can't lock a shortlist row, test_guest_role.py) and the per-path table at C-09-003's STOP."""
    hits = []
    for path in sorted(folder.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = _docstrings(tree)
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            seq = []  # (line, column, order within one call, kind)
            for node in ast.walk(fn):
                if _is_helper_call(node):
                    given = {k.arg for k in node.keywords}
                    seq += [(node.lineno, node.col_offset, n, kind) for n, (kw, kind) in enumerate(KIND_OF_KEYWORD.items())
                            if kw in given]
            for node, text in _strings(fn):
                if id(node) in docs or not ROW_LOCK.search(text):
                    continue
                seq += [(node.lineno, node.col_offset, 0, kind) for table, kind in KIND_OF_TABLE.items()
                        if re.search(rf"\b{table}\b", text)]
            kinds = [kind for *_, kind in sorted(seq)]
            if "link" in kinds and "shortlist" in kinds[kinds.index("link"):]:
                hits.append((str(path.relative_to(folder)), fn.lineno, fn.name))
    return sorted(set(hits))


def test_no_function_locks_a_link_then_its_shortlist():
    assert find_link_then_shortlist(APP) == []


def test_link_then_shortlist_scan_catches_planted_sequences(tmp_path):
    """The check isn't vacuous: each way of taking the link row before the shortlist row is found; the right orders aren't."""
    (tmp_path / "planted.py").write_text(
        "from app.core import locks\n"
        "from app.core.locks import lock_for_update\n"
        "def revoke_backwards(conn, s, l):\n"  # line 3: two helper calls, link first
        "    lock_for_update(conn, link_id=l)\n"
        "    lock_for_update(conn, shortlist_id=s)\n"
        "def decide_then_touch(conn, s, l):\n"  # line 6: the module-qualified form, link then shortlist (and link)
        "    locks.lock_for_update(conn, link_id=l)\n"
        "    locks.lock_for_update(conn, shortlist_id=s, link_id=l)\n"
        "def helper_backwards(conn, s, l):\n"  # line 9: raw lock clauses in the wrong order
        "    conn.execute('select 1 from guest_links where id = %s for update', (l,))\n"
        "    conn.execute('select 1 from shortlists where id = %s for update', (s,))\n"
        "def revoke_right(conn, s, l):\n"  # allowed: one call, the helper orders it
        "    lock_for_update(conn, shortlist_id=s, link_id=l)\n"
        "def two_calls_right(conn, s, l):\n"  # allowed: shortlist, then link
        "    lock_for_update(conn, shortlist_id=s)\n"
        "    lock_for_update(conn, link_id=l)\n"
        "def guest_only(conn, l):\n"  # allowed: the link alone
        "    lock_for_update(conn, link_id=l)\n"
        "    conn.execute('select id from shortlists where id = %s', (l,))\n"  # a plain read is no lock
        "def helper_right(conn, s, l):\n"  # allowed: the helper's own order
        "    conn.execute('select 1 from shortlists where id = %s for update', (s,))\n"
        "    conn.execute('select 1 from guest_links where id = %s for update', (l,))\n"
    )
    assert find_link_then_shortlist(tmp_path) == [
        ("planted.py", 3, "revoke_backwards"), ("planted.py", 6, "decide_then_touch"), ("planted.py", 9, "helper_backwards")]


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
    taken = [s for s in conn.sql if ROW_LOCK.search(s)]  # the other statement reads the transaction id (runtime check)
    tables = [next(t for t in ("shortlists", "guest_links", "import_rows", "candidates", "hires") if re.search(rf"\bfrom {t}\b", s))
              for s in taken]
    assert tables == ["shortlists", "guest_links", "import_rows", "candidates", "hires"], conn.sql
    assert len(conn.sql) == len(taken) + 1, conn.sql
    only_link = _Recorder()
    assert locks.lock_for_update(only_link, link_id=ids["link"]) is None
    assert [s for s in only_link.sql if ROW_LOCK.search(s)] == ["select 1 from guest_links where id = %s for update"]


# 1c. The runtime check (Hoang, C-09-003 approval): lock_for_update remembers the highest rank it has locked in the current
# transaction and raises LockOrderViolation, before locking, when a lower-ranked lock follows. It sees what the source scan
# can't: a path that spreads its locks over two functions.


def _one_link(admin):
    return make_link(admin, make_shortlist(admin, "carbon_bank", "cb-ta", standard_candidates(admin, "carbon_bank", 1)), mint=False)


def _as_cb_exec(conn):
    set_persona(conn, "carbon_bank", "cb-ta", "hr_exec")


def test_runtime_check_catches_link_then_shortlist_split_over_two_functions(fresh_db, admin_conn, app_conn):
    from app.core import locks

    link = _one_link(admin_conn)

    def f2(conn):
        locks.lock_for_update(conn, shortlist_id=link["shortlist_id"])

    def f1(conn):
        locks.lock_for_update(conn, link_id=link["link_id"])
        f2(conn)

    assert not [h for h in find_link_then_shortlist(Path(__file__).parent) if h[2] in ("f1", "f2")], \
        "the source scan can't see it: one lock per function"
    with app_conn.transaction():
        _as_cb_exec(app_conn)
        with pytest.raises(locks.LockOrderViolation) as exc:
            f1(app_conn)
    assert "shortlist" in str(exc.value) and "guest link" in str(exc.value)


def test_runtime_check_allows_the_right_order_split_over_two_functions(fresh_db, admin_conn, app_conn):
    from app.core import locks

    link = _one_link(admin_conn)
    with app_conn.transaction():
        _as_cb_exec(app_conn)
        locks.lock_for_update(app_conn, shortlist_id=link["shortlist_id"])
        locks.lock_for_update(app_conn, link_id=link["link_id"])
        locks.lock_for_update(app_conn, link_id=link["link_id"])  # the same rank again is fine


def test_runtime_check_allows_a_row_already_held_but_not_another(fresh_db, admin_conn, app_conn):
    """Re-locking a row the transaction holds never waits (revoke twice, then create a link, in one transaction); a
    different shortlist after a link would."""
    from app.core import locks

    link = _one_link(admin_conn)
    other = make_shortlist(admin_conn, "carbon_bank", "cb-ta", [])["shortlist_id"]
    with app_conn.transaction():
        _as_cb_exec(app_conn)
        locks.lock_for_update(app_conn, shortlist_id=link["shortlist_id"], link_id=link["link_id"])
        locks.lock_for_update(app_conn, shortlist_id=link["shortlist_id"], link_id=link["link_id"])
        locks.lock_for_update(app_conn, shortlist_id=link["shortlist_id"])
        with pytest.raises(locks.LockOrderViolation):
            locks.lock_for_update(app_conn, shortlist_id=other)


def test_runtime_check_starts_again_in_each_transaction(fresh_db, admin_conn, app_conn):
    """Ranks are kept per transaction: a connection that locked a link, committed, then locks a shortlist is in order."""
    from app.core import locks

    link = _one_link(admin_conn)
    with app_conn.transaction():
        _as_cb_exec(app_conn)
        locks.lock_for_update(app_conn, link_id=link["link_id"])
    with app_conn.transaction():
        _as_cb_exec(app_conn)
        locks.lock_for_update(app_conn, shortlist_id=link["shortlist_id"])


def test_runtime_check_catches_the_older_kinds_too(fresh_db, admin_conn, app_conn):
    """A candidate after a hire's lock (candidate → hire is the rule), across two calls."""
    from app.core import locks

    cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    with app_conn.transaction():
        _as_cb_exec(app_conn)
        locks.lock_for_update(app_conn, cid)
        with pytest.raises(locks.LockOrderViolation):
            locks.lock_for_update(app_conn, shortlist_id=str(uuid.uuid4()))


def test_runtime_check_catches_an_outbox_row_after_a_candidate(fresh_db, admin_conn, app_conn):
    """Hoang, C-09-004 approval: the outbox row (rank 3) and submittals (rank 7) report to the same check."""
    from app.core import locks, outbox, placements

    cid = standard_candidates(admin_conn, "carbon_bank", 1)[0]
    with app_conn.transaction():
        _as_cb_exec(app_conn)
        locks.lock_for_update(app_conn, cid)
        with pytest.raises(locks.LockOrderViolation, match="outbox row"):
            outbox.lock(app_conn, str(uuid.uuid4()))
    with app_conn.transaction():
        _as_cb_exec(app_conn)
        placements.release(app_conn, str(uuid.uuid4()))  # submittals (7), a no-op here
        with pytest.raises(locks.LockOrderViolation, match="candidate"):
            locks.lock_for_update(app_conn, cid)


def find_untracked_outbox_locks(folder: Path) -> list[tuple[str, int]]:
    """(file, line) of every outbox row lock in a function that doesn't call note_locks (the runtime check's hook)."""
    hits = []
    for path in sorted(folder.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = _docstrings(tree)
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            tracked = any(isinstance(n, ast.Call) and "note_locks" in (getattr(n.func, "id", None), getattr(n.func, "attr", None))
                          for n in ast.walk(fn))
            hits += [(str(path.relative_to(folder)), node.lineno) for node, text in _strings(fn)
                     if id(node) not in docs and ROW_LOCK.search(text) and re.search(r"\boutbox\b", text) and not tracked]
    return sorted(set(hits))


def test_every_outbox_row_lock_reports_its_rank(tmp_path):
    assert find_untracked_outbox_locks(APP) == []
    (tmp_path / "planted.py").write_text(
        "from app.core.locks import note_locks\n"
        "def untracked(conn, i):\n"
        "    conn.execute('select 1 from outbox where id = %s for update', (i,))\n"  # line 3
        "def tracked(conn, i):\n"
        "    note_locks(conn, ('outbox row', i))\n"
        "    conn.execute('select 1 from outbox where id = %s for update', (i,))\n"
    )
    assert find_untracked_outbox_locks(tmp_path) == [("planted.py", 3)]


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
