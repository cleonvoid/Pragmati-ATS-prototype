"""PROOF scan of the container logs: personal data must not appear in `docker compose logs` either (C-01-014).

Run from the host, so the logs of the running services are checked against the people in the demo database:

    docker compose -p ats-fullapp logs --no-color app sims worker db | docker compose -p ats-fullapp exec -T app python tests/scan_logs.py

The db service is scanned too (B-83): Postgres runs with log_error_verbosity=terse and log_min_error_statement=panic.

It reads the log text from stdin and looks for every name, email, phone (all forms) and national ID that is in the database
right now (the same list `pii_scan` uses for events). It prints only how many values it found, never the values, so a
failing run does not copy the leak into the PROOF log. Exit 0 = clean, 1 = a leak, 2 = nothing to scan.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run as a script, `app` is one folder up

import psycopg  # noqa: E402

import pii_scan  # noqa: E402

KEY_PREFIX = "sk-or-"  # OpenRouter API keys start with it (row 15, SPEC-15 Security)


def main() -> int:
    logs = sys.stdin.read()
    if not logs.strip():
        print("scan_logs: no log text on stdin, nothing was scanned")
        return 2
    dsn = (f"host={os.environ.get('DB_HOST', 'db')} dbname={os.environ.get('DB_NAME', 'pragmati')} "
           f"user=postgres password={os.environ['POSTGRES_PASSWORD']}")
    with psycopg.connect(dsn, autocommit=True) as conn:
        pii = pii_scan.current_pii(conn)
    found = sorted(value for value in pii if value in logs)
    keys = logs.count(KEY_PREFIX)  # row 15: an OpenRouter key must never reach a log
    print(f"scan_logs: {len(logs.splitlines())} log lines, {len(pii)} personal values checked, {len(found)} found, "
          f"{keys} API key prefixes ({KEY_PREFIX!r}) found")
    return 1 if found or keys else 0


if __name__ == "__main__":
    sys.exit(main())
