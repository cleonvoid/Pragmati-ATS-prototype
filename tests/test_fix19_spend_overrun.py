"""FIX-19: a billed overrun can't be refused by the ledger's absolute ceiling (review C-4).

The ceiling was a CHECK on spent + reserved <= 9.99, so settle() raised CheckViolation when a provider billed more than
the hold near the ceiling: the settle rolled back, the outbox row retried (and spent again), and the sweep later counted
only the hold. The ceiling now refuses only a new hold that would cross it; counting what was billed is never refused.

Name keyword for `pytest -k`: fix19.
"""

from decimal import Decimal as D

import psycopg
import pytest

from conftest import ledger, set_spent
from test_spend_ledger import as_worker, books, spend  # noqa: F401 (books is a fixture)


def test_fix19_an_overrun_near_the_ceiling_is_counted_in_full(books):
    s = spend()
    set_spent(books, "4.99")
    rid = as_worker(lambda c: s.reserve(c, D("0.01")))
    assert rid is not None
    assert as_worker(lambda c: s.settle(c, rid, D("6.00"))) is True
    assert ledger(books) == (D("10.99"), D("0")), "what was billed is on the books"
    assert as_worker(lambda c: s.reserve(c, D("0.000001"))) is None, "and nothing more is reserved"


def test_fix19_a_hold_that_crosses_the_ceiling_is_still_refused_by_the_database(books):
    with pytest.raises(psycopg.errors.CheckViolation):
        set_spent(books, "9.99", "0.01")
    set_spent(books, "11", "0")
    with pytest.raises(psycopg.errors.CheckViolation):
        books.execute("update scoring_ledger set reserved_usd = 0.01 where id = 1")
