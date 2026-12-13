"""`python -m app.retention [--now YYYY-MM-DD] [--dry-run]`: one retention sweep of every tenant (SPEC-14 FR-14-12).

`--now` only moves the comparison date (a demo of "a year later"); `--dry-run` counts what is due and erases nothing.
Prints counts only: never a name, contact or candidate id.
"""

import argparse
from datetime import datetime, timezone

from app.core import retention


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.retention")
    parser.add_argument("--now", type=lambda d: datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=timezone.utc),
                        default=None, help="compare against this date instead of today (YYYY-MM-DD)")
    parser.add_argument("--dry-run", action="store_true", help="count what is due, erase nothing")
    args = parser.parse_args()
    now = args.now or datetime.now(timezone.utc)
    counts = retention.sweep(now, dry_run=args.dry_run)
    label = "due (dry run, nothing erased)" if args.dry_run else "erased"
    for tenant_id, c in counts.items():
        print(f"{tenant_id}: {label} {c['erased']}, skipped hire {c['skipped_hire']}, bench {c['skipped_bench']}, "
              f"screening {c['skipped_screening']}, import {c['skipped_import']}, failed {c['failed']}")


if __name__ == "__main__":
    main()
