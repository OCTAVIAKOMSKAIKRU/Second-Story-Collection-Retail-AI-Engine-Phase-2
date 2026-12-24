"""Prove that a check catches what it should: run its real SQL against made-up good and bad rows.

A check that returns 0 rows may be right, or may be blind. Here each case says whether its rows must be caught.
The SQL reads no table, writes nothing, and is plain enough to run in two places:

- tests/test_dataform_faults.py runs it in SQLite on every push (no Google access);
- BigQuery, on the compiled project. Every row must say PASS:

    dataform compile dataform --json > graph.json
    python scripts/dataform_fault_test.py graph.json > fault_test.sql

To cover another check: add its rows to FIXTURES and its cases to CASES.
"""
import json
import re
import sys
from pathlib import Path

# Each order is used by one case only, so one case can't hide or trigger another.
FIXTURES = {
    "order_items": (("order_id", "item_id"), [
        ("A", "I1"), ("B", "I2"), ("C", "I3"), ("G", "I7"), ("H", "I8")]),
    "payments": (("payment_id", "order_id", "amount_cents", "status"), [
        (1, "A", 10000, "paid"), (2, "B", 20000, "paid"), (3, "C", 5000, "failed"), (4, "D", 7000, "paid"),
        (5, "E", 7000, "paid"), (6, "F", 7000, "paid"), (7, "G", 7000, "paid"), (8, "H", 7000, "paid")]),
    "refunds": (("refund_id", "order_id", "payment_id", "amount_cents", "status"), [
        (1, "A", 1, 4000, "complete"), (2, "A", 1, 6000, "requested"), (3, "A", 1, 9999, "rejected"),
        (4, "A", 1, 9999, "failed"),
        (5, "B", 2, 15000, "complete"), (6, "B", 2, 5001, "pending"),
        (7, "C", 3, 1000, "complete"), (8, "A", 99, 1000, "complete"), (9, "A", 4, 1000, "complete"),
        (10, "E", 5, None, "complete"), (11, "F", 6, -500, "complete"), (12, "F", 6, 0, "approved")]),
    "returns": (("return_id", "order_id", "item_id", "status"), [
        (1, "A", "I1", "restocked"), (2, "A", "I2", "received"), (3, "A", "I9", "requested"),
        (4, "C", "I3", "received"), (5, "G", "I7", "restocked"), (6, "G", "I7", "received"),
        (7, "H", "I8", "rejected"), (8, "H", "I8", "requested")]),
}

# check -> (its key column, [(case, keys, must the check return them?)])
CASES = {
    "retail_ledger_refunds_within_paid": ("refund_id", [
        ("part refund plus the rest, exactly what was paid", (1, 2), False),
        ("rejected and failed refunds don't count", (3, 4), False),
        ("two parts together exceed the payment", (5, 6), True),
        ("refund on a failed payment", (7,), True),
        ("refund on a payment that doesn't exist", (8,), True),
        ("refund recorded against another order", (9,), True),
        ("amount missing", (10,), True),
        ("amount negative or zero", (11, 12), True)]),
    "retail_ledger_returns_were_sold": ("return_id", [
        ("a sold piece, returned once", (1,), False),
        ("piece from another order", (2,), True),
        ("piece never sold", (3,), True),
        ("order never paid", (4,), True),
        ("same piece returned twice", (5, 6), True),
        ("asked again after a rejection", (7, 8), False)]),
}


def lit(value):
    if value is None:
        return "NULL"
    return str(value) if isinstance(value, int) else "'" + value.replace("'", "''") + "'"


def fixture_cte(name):
    columns, rows = FIXTURES[name]
    selects = ["SELECT " + ", ".join(f"{lit(v)} AS {c}" if i == 0 else lit(v) for v, c in zip(row, columns))
               for i, row in enumerate(rows)]
    return f"fx_{name} AS (\n  " + "\n  UNION ALL ".join(selects) + "\n)"


def build(queries):
    """One read-only query from {check name: its compiled SQL}: a row per case, PASS or FAIL."""
    ctes, results = [fixture_cte(t) for t in FIXTURES], []
    for check, (key, cases) in CASES.items():
        sql = re.sub(r"`[^`]*\.([a-z_]+)`", r"fx_\1", queries[check].strip())
        unknown = set(re.findall(r"\bfx_([a-z_]+)", sql)) - set(FIXTURES)
        if unknown or "`" in sql:
            raise SystemExit(f"{check} reads {sorted(unknown)}: add made-up rows for it to FIXTURES")
        ctes.append(f"{check} AS (\n{sql}\n)")   # the newline matters: a check may end in a comment
        for case, keys, caught in cases:
            want = len(keys) if caught else 0
            got = f"(SELECT COUNT(DISTINCT {key}) FROM {check} WHERE {key} IN ({', '.join(map(str, keys))}))"
            text = case.replace("'", "")
            results.append(f"SELECT '{check}' AS chk, '{text}' AS test_case, {want} AS want, {got} AS got")
    return ("WITH " + ",\n".join(ctes) + ",\nresults AS (\n  " + "\n  UNION ALL ".join(results) + "\n)\n"
            "SELECT chk, test_case, want, got, CASE WHEN want = got THEN 'PASS' ELSE 'FAIL' END AS result\n"
            "FROM results ORDER BY chk, test_case\n")


def main(graph_path):
    graph = json.loads(Path(graph_path).read_text())
    print(build({a["target"]["name"]: a["query"] for a in graph["assertions"]}), end="")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
