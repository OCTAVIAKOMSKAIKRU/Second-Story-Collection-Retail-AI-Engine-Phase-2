"""Rehearse the SQLite -> PostgreSQL move, and prove it, without touching the live shop.

    python scripts/pg_rehearsal.py --sqlite data/store.db --pg "host=localhost port=5432 dbname=ssc_rehearsal user=..."

What it does (stops at the first failure, exit code 1):
  1. schema    applies db/postgres/001_orders.sql (creates only; never drops or alters)
  2. empty     refuses to continue if shop.orders already holds rows: it never overwrites data
  3. copy      copies every table in ONE transaction: all rows arrive or none do
  4. reconcile row counts per table and money totals must match the SQLite file exactly
  5. guards    each safety rule is tried and must be refused, inside a transaction that is rolled back:
               a second reservation of a sold piece, a second paid payment, a total that doesn't add up
  6. race      two sessions reserve the same piece at the same moment; exactly one must win

Needs the `psql` client on PATH (no Python database driver). The SQLite file is opened read-only.
The copy carries customer contact details: rehearse on your own machine or a database you control,
never a shared or cloud database without the owner's approval (POPIA).
Passwords: use PGPASSWORD or a .pgpass file, never the command line.
"""
import argparse
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DDL = os.path.join(ROOT, "db", "postgres", "001_orders.sql")
TABLES = ["orders", "order_items", "reservations", "payments", "refunds", "fulfilments", "returns"]  # FK order
IDENTITY = {"payments": "payment_id", "refunds": "refund_id", "returns": "return_id"}
MONEY = [  # (label, SQL that works on both databases, unqualified table names)
    ("orders total", "SELECT COALESCE(SUM(total), 0) FROM orders"),
    ("order lines", "SELECT COALESCE(SUM(price_zar), 0) FROM order_items"),
    ("paid payments (cents)", "SELECT COALESCE(SUM(amount_cents), 0) FROM payments WHERE status = 'paid'"),
    ("refunds (cents)", "SELECT COALESCE(SUM(amount_cents), 0) FROM refunds WHERE status <> 'rejected'"),
]


class Failed(Exception):
    pass


def psql(conn, sql=None, file=None, single=False, expect_error=False):
    cmd = ["psql", conn, "-X", "-q", "-t", "-A", "-v", "ON_ERROR_STOP=1"]
    if single:
        cmd.append("-1")
    cmd += ["-f", file] if file else ["-c", sql]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if expect_error:
        return p.returncode != 0, p.stderr.strip()
    if p.returncode != 0:
        raise Failed(p.stderr.strip().splitlines()[-1] if p.stderr.strip() else f"psql exit {p.returncode}")
    return p.stdout.strip()


def sqlite_ro(path):
    if not os.path.exists(path):
        raise Failed(f"no SQLite file at {path}")
    return closing(sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True))


def export_csv(db, table, folder):
    cur = db.execute(f"SELECT * FROM {table}")  # table names come from TABLES, never from input
    cols = [d[0] for d in cur.description]
    path = os.path.join(folder, f"{table}.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        rows = 0
        for row in cur:
            f.write(",".join(_csv_value(v) for v in row) + "\n")
            rows += 1
    return path, cols, rows


def _csv_value(v):
    """PostgreSQL CSV: an unquoted empty field is NULL, a quoted "" is empty text. Python's csv module
    can't write that distinction (it quotes None), so values are written here."""
    if v is None:
        return ""
    if isinstance(v, (int, float)):
        return repr(v)
    return '"' + str(v).replace('"', '""') + '"'


def step(name, fn):
    started = time.time()
    detail = fn()
    print(f"[PASS] {name:10} {detail}  ({time.time() - started:.1f}s)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sqlite", default=os.path.join(ROOT, "data", "store.db"))
    ap.add_argument("--pg", required=True, help='libpq connection string, e.g. "host=localhost dbname=ssc_rehearsal"')
    args = ap.parse_args(argv)
    conn = args.pg + " options=--search_path=shop"
    counts = {}

    try:
        step("schema", lambda: (psql(args.pg, file=DDL), "db/postgres/001_orders.sql applied")[1])

        def empty():
            n = int(psql(conn, "SELECT COUNT(*) FROM orders"))
            if n:
                raise Failed(f"shop.orders already holds {n} row(s); rehearse into an empty database")
            return "target holds no orders"
        step("empty", empty)

        def copy():
            with sqlite_ro(args.sqlite) as db, tempfile.TemporaryDirectory() as tmp:
                lines = ["SET search_path = shop;"]
                for t in TABLES:
                    path, cols, rows = export_csv(db, t, tmp)
                    counts[t] = rows
                    collist = ", ".join(cols)
                    lines += [f"CREATE TEMP TABLE stage_{t} (LIKE shop.{t});",
                              f"\\copy stage_{t} ({collist}) FROM '{path}' WITH (FORMAT csv)",
                              f"INSERT INTO shop.{t} ({collist}) OVERRIDING SYSTEM VALUE SELECT {collist} FROM stage_{t};"]
                for t, col in IDENTITY.items():  # new rows continue after the copied ids
                    lines.append(f"SELECT setval(pg_get_serial_sequence('shop.{t}', '{col}'), "
                                 f"COALESCE((SELECT MAX({col}) FROM shop.{t}), 0) + 1, false);")
                script = os.path.join(tmp, "copy.sql")
                with open(script, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
                psql(conn, file=script, single=True)  # -1: one transaction, all or nothing
            return f"{sum(counts.values())} rows in {len(TABLES)} tables, one transaction"
        step("copy", copy)

        def reconcile():
            with sqlite_ro(args.sqlite) as db:
                for t in TABLES:
                    pg_n = int(psql(conn, f"SELECT COUNT(*) FROM {t}"))
                    if pg_n != counts[t]:
                        raise Failed(f"{t}: SQLite {counts[t]} rows, PostgreSQL {pg_n}")
                    for col in [r[1] for r in db.execute(f"PRAGMA table_info({t})")]:
                        # NULL and empty text must survive the copy as themselves.
                        sql = f"SELECT COUNT(*) FROM {t} WHERE {col} IS NULL"
                        a, b = db.execute(sql).fetchone()[0], int(psql(conn, sql))
                        if a != b:
                            raise Failed(f"{t}.{col}: {a} NULLs in SQLite, {b} in PostgreSQL")
                for label, sql in MONEY:
                    a, b = db.execute(sql).fetchone()[0], int(psql(conn, sql))
                    if a != b:
                        raise Failed(f"{label}: SQLite {a}, PostgreSQL {b}")
            return "row counts, NULLs per column, and " + ", ".join(m[0] for m in MONEY) + " match"
        step("reconcile", reconcile)

        def guards():
            setup = ("BEGIN; INSERT INTO orders VALUES ('SS-REHEARSAL1', now(), 'paid', 'paxi', 60, 100, 160, "
                     "'Synthetic', 's@example.com', '0820000000', now(), NULL, 'x'); "
                     "INSERT INTO order_items VALUES ('SS-REHEARSAL1', 'SSC-REHEARSAL', 100); "
                     "INSERT INTO reservations VALUES ('SSC-REHEARSAL', 'SS-REHEARSAL1', now()); "
                     "INSERT INTO payments (order_id, provider, provider_ref, amount_cents, status, created_at, updated_at) "
                     "VALUES ('SS-REHEARSAL1', 'rehearsal', 'REHEARSAL-PROBE-1', 16000, 'paid', now(), now()); ")
            psql(conn, setup + "ROLLBACK;")  # the setup alone must be valid, or every probe "fails" for the wrong reason
            probes = {  # name: (statement, the constraint that must be the one refusing it)
                "double sale": ("INSERT INTO reservations VALUES ('SSC-REHEARSAL', 'SS-REHEARSAL1', now());", "reservations_pkey"),
                "second paid payment": ("INSERT INTO payments (order_id, provider, provider_ref, amount_cents, status, "
                                       "created_at, updated_at) VALUES ('SS-REHEARSAL1', 'rehearsal', 'REHEARSAL-PROBE-2', 16000, 'paid', now(), now());",
                                        "one_paid_payment_per_order"),
                "total mismatch": ("UPDATE orders SET total = 1 WHERE order_id = 'SS-REHEARSAL1';", "orders_check"),
            }
            for name, (sql, constraint) in probes.items():
                refused, err = psql(conn, setup + sql + " ROLLBACK;", expect_error=True)
                if not refused:
                    raise Failed(f"{name} was NOT refused")
                if constraint not in err:
                    raise Failed(f"{name} failed, but not because of {constraint}: {err.splitlines()[0]}")
            if int(psql(conn, "SELECT COUNT(*) FROM orders WHERE order_id = 'SS-REHEARSAL1'")):
                raise Failed("a probe left a row behind")
            return ", ".join(f"{n} ({c})" for n, (_, c) in probes.items()) + " refused; nothing left behind"
        step("guards", guards)

        def race():
            # Two checkouts, two database sessions, the same piece, overlapping in time.
            item, a, b = "SSC-RACE", "SS-RACE-A", "SS-RACE-B"
            order = ("INSERT INTO orders VALUES ('{o}', now(), 'awaiting_payment', 'paxi', 60, 100, 160, 'Synthetic', "
                     "'s@example.com', '0820000000', now(), NULL, 'x'); ")
            reserve = "INSERT INTO reservations VALUES ('" + item + "', '{o}', now()); "
            first = subprocess.Popen(["psql", conn, "-X", "-q", "-v", "ON_ERROR_STOP=1", "-c",
                                      "BEGIN; " + order.format(o=a) + reserve.format(o=a) + "SELECT pg_sleep(2); COMMIT;"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            time.sleep(0.7)  # the first checkout now holds the piece, not yet committed
            started = time.time()
            refused, err = psql(conn, "BEGIN; " + order.format(o=b) + reserve.format(o=b) + "COMMIT;", expect_error=True)
            waited = time.time() - started
            first.wait()
            winner = psql(conn, f"SELECT order_id FROM reservations WHERE item_id = '{item}'")
            left_b = int(psql(conn, f"SELECT COUNT(*) FROM orders WHERE order_id = '{b}'"))
            psql(conn, f"DELETE FROM reservations WHERE item_id = '{item}'; DELETE FROM orders WHERE order_id IN ('{a}', '{b}');",
                 single=True)  # remove the synthetic race rows
            if first.returncode != 0:
                raise Failed("the first checkout failed: " + first.stderr.read().strip())
            if not refused or "duplicate key" not in err or winner != a or left_b:
                raise Failed(f"second checkout was not cleanly refused (winner {winner!r}, its order kept: {bool(left_b)})")
            if waited < 0.8:
                raise Failed(f"second checkout didn't wait for the first ({waited:.2f}s): no real overlap")
            return (f"second checkout waited {waited:.1f}s for the first, then was refused and its whole order "
                    f"rolled back; {a} kept the piece")
        step("race", race)
    except Failed as e:
        print(f"[FAIL] {e}")
        return 1
    print("\nRehearsal passed. Nothing in the SQLite file was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
