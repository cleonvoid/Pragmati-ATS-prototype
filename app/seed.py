"""`python -m app.seed`: apply migrations, then seed only if the database is empty.
`python -m app.seed --reset`: wipe the schema, migrate and seed again (deliberate only).

(C-00-003: migrations only. C-00-008 adds the seed data.)
"""

import sys

from app.db import migrate


def run(reset: bool = False) -> None:
    applied = migrate.migrate(reset=reset)
    print(f"migrations applied: {applied or 'none pending'}")


if __name__ == "__main__":
    run(reset="--reset" in sys.argv[1:])
