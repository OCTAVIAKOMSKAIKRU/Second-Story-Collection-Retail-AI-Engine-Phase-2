"""The refund and return checks catch every made-up fault, and pass the good rows (scripts/dataform_fault_test.py)."""
import re
import sqlite3
from pathlib import Path

import pytest

from scripts import dataform_fault_test as faults

CHECKS = Path(__file__).resolve().parent.parent / "dataform" / "definitions" / "assertions"


def check_sql(name):
    """The check as Dataform compiles it: without the config block, each ref() a quoted table name."""
    text = (CHECKS / f"{name}.sqlx").read_text()
    sql = re.sub(r"\A\s*config \{.*?\n\}\n", "", text, flags=re.S)
    return re.sub(r'\$\{ref\("([a-z_]+)"\)\}', r"`p.d.\1`", sql)


def run(queries):
    with sqlite3.connect(":memory:") as db:
        return db.execute(faults.build(queries)).fetchall()


def test_every_fault_is_caught_and_no_good_row_is():
    rows = run({name: check_sql(name) for name in faults.CASES})
    assert len(rows) == sum(len(cases) for _, cases in faults.CASES.values())
    assert [r for r in rows if r[4] != "PASS"] == []


@pytest.mark.parametrize("check, rule, case", [
    ("retail_ledger_refunds_within_paid", "payment_order_id IS DISTINCT FROM order_id", "refund recorded against another order"),
    ("retail_ledger_refunds_within_paid", "amount_cents <= 0", "amount negative or zero"),
    ("retail_ledger_returns_were_sold", "NOT order_paid", "order never paid"),
    ("retail_ledger_returns_were_sold", "live_returns > 1", "same piece returned twice"),
])
def test_the_fault_test_notices_when_a_rule_is_lost(check, rule, case):
    queries = {name: check_sql(name) for name in faults.CASES}
    assert queries[check].count(rule) == 1
    queries[check] = queries[check].replace(rule, "1 = 0")
    assert [r[1] for r in run(queries) if r[4] == "FAIL"] == [case]
