"""Hires core (SPEC-02). Client-neutral: no tenant names here; ports arrive as arguments.
C-02-003 adds only the constant below; C-02-006 and C-02-007 add the rest."""

# A candidate may have at most one hire in these states (the partial unique index `hires_one_open_per_candidate` in
# db/migrations/006_payroll_handoff.sql repeats this list; tests/test_handoff_core.py compares the two).
# `sent` and `cancelled` are not here: a candidate can be placed again after either.
HIRE_IN_PROGRESS = ("accepted", "rejected", "queued", "held", "failed")
