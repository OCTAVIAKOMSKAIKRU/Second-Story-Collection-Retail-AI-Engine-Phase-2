"""PostgreSQL + BigQuery groundwork: parity, privacy and repeatability.

All data here is synthetic (example.com addresses, 082 000 numbers).
"""
import glob
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys

import pytest

from scripts import export_bigquery as bq
from store.catalog import ROOT, load_store
from store.events import EventLog
from store.privacy import pii_key
from store.orders import SCHEMA, OrderBook

PG_DDL = os.path.join(ROOT, "db", "postgres", "001_orders.sql")


def sqlite_columns():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return {t: [r[1] for r in db.execute(f"PRAGMA table_info({t})")] for t in tables}


def pg_columns():
    out, table = {}, None
    for line in open(PG_DDL, encoding="utf-8"):
        m = re.match(r"CREATE TABLE IF NOT EXISTS (\w+) \(", line)
        if m:
            table = m.group(1)
            out[table] = []
        elif table and re.match(r"\s+\w+\s+(text|integer|bigint|smallint|timestamptz)\b", line):
            out[table].append(line.split()[0])
        elif line.startswith(");"):
            table = None
    return out


def test_postgres_schema_has_exactly_the_sqlite_columns():
    assert pg_columns() == sqlite_columns()  # a column added to one must be added to the other


def test_postgres_schema_keeps_every_guard():
    ddl = open(PG_DDL, encoding="utf-8").read()
    for guard in ("item_id     text PRIMARY KEY", "one_paid_payment_per_order", "one_return_per_sold_item",
                  "CHECK (total = subtotal + delivery_fee)", "UNIQUE (provider, provider_ref)"):
        assert guard in ddl
    assert "DROP" not in ddl.upper().replace("DROPS", "")  # creates only


def test_bigquery_schemas_match_the_allow_lists():
    for table, cols in bq.ALLOW.items():
        assert bq.schema_fields(table) == cols + (["customer_key"] if table == "orders" else [])
    assert set(bq.schema_fields("events")) == set(bq.EVENT_FIELDS) | {"session_key", "pipeline_version"}
    for table, cols in bq.ALLOW.items():  # nothing personal is even allowed
        assert not {"customer_name", "customer_email", "customer_phone", "session_id", "note", "detail"} & set(cols)


@pytest.fixture
def shop(tmp_path):
    book = OrderBook(str(tmp_path / "store.db"), load_store())
    o = book.place(["SSC-0001"], "paxi", "Synthetic Shopper", "shopper@example.com", "0820000000", True, "sess-123")
    book.settle(book.add_payment(o["order_id"], "demo", "R1", o["total"] * 100), "paid")
    book.dispatch(o["order_id"], "Kamo", "whatsapp", "PX12345678", note="call 082 000 0000 first")
    log = EventLog(str(tmp_path / "events"))
    log.record("chat_question", "sess-123", "03_Product", query="email me at shopper@example.com", confidence=0.5,
               handoff=False, sources=["fact:delivery"], kb_version="v1", item_id="SSC-0001")
    log.record("order_placed", "sess-123", "05_Checkout", order_id=o["order_id"], value_zar=o["total"])
    path = glob.glob(str(tmp_path / "events" / "*.jsonl"))[0]
    with open(path, "a", encoding="utf-8") as f:
        f.write(open(path, encoding="utf-8").readline())  # a duplicate line
        f.write("{not json\n")                             # a broken line
    return tmp_path, o


def run_export(tmp_path, out):
    assert bq.main(["--events-dir", str(tmp_path / "events"), "--db", str(tmp_path / "store.db"), "--out", str(out)]) == 0
    return glob.glob(str(out / "*"))[0]


def test_export_holds_no_personal_data_and_balances(shop):
    tmp_path, order = shop
    run = run_export(tmp_path, tmp_path / "out")
    everything = "".join(open(p, encoding="utf-8").read() for p in glob.glob(run + "/**/*.*", recursive=True))
    for secret in ("shopper@example.com", "Synthetic Shopper", "0820000000", "082 000 0000", "sess-123", "PX12345678"):
        assert secret not in everything
    manifest = json.load(open(os.path.join(run, "manifest.json")))
    ev = manifest["events"]
    assert (ev["lines_read"], ev["exported"], ev["duplicates"], ev["quarantined"]) == (4, 2, 1, {"not_json": 1})
    assert manifest["tables"]["orders"] == {"rows": 1, "sum_total_zar": order["total"],
                                            "customer_key": "off: PII_HASH_KEY not set (32+ characters)"}
    assert all("customer_key" not in json.loads(l) for l in open(os.path.join(run, "orders.ndjson")))


SYNTHETIC_KEY = "synthetic-test-key-not-a-real-secret-0123456789"


def test_customer_key_is_keyed_and_never_a_plain_hash(shop, monkeypatch):
    tmp_path, order = shop
    monkeypatch.setenv("PII_HASH_KEY", SYNTHETIC_KEY)
    run = run_export(tmp_path, tmp_path / "keyed")
    row = json.loads(open(os.path.join(run, "orders.ndjson")).readline())
    assert row["customer_key"] == pii_key("email", "shopper@example.com", SYNTHETIC_KEY.encode())
    everything = "".join(open(p, encoding="utf-8").read() for p in glob.glob(run + "/**/*.*", recursive=True))
    for plain in ("shopper@example.com", "email:shopper@example.com"):  # an unkeyed hash could be reversed
        assert hashlib.sha256(plain.encode()).hexdigest()[:32] not in everything
    assert json.load(open(os.path.join(run, "manifest.json")))["tables"]["orders"]["customer_key"] == "on"
    rows = [json.loads(l) for l in open(glob.glob(run + "/events/*.ndjson")[0], encoding="utf-8")]
    assert all("query" not in r and "session_id" not in r for r in rows)
    assert rows[0]["session_key"] == bq.session_key("sess-123") and len(rows[0]["session_key"]) == 20


def test_every_exported_row_fits_its_bigquery_schema(shop):
    tmp_path, _ = shop
    run = run_export(tmp_path, tmp_path / "out")
    for path in glob.glob(run + "/*.ndjson") + glob.glob(run + "/events/*.ndjson"):
        table = "events" if "/events/" in path.replace(os.sep, "/") else os.path.basename(path)[:-7]
        with open(os.path.join(bq.SCHEMAS, f"{table}.json"), encoding="utf-8") as f:
            schema = json.load(f)
        names = {c["name"] for c in schema}
        required = {c["name"] for c in schema if c["mode"] == "REQUIRED"}
        for line in open(path, encoding="utf-8"):
            row = json.loads(line)
            assert set(row) <= names and required <= set(row), (table, row)


def test_same_input_gives_the_same_files(shop):
    tmp_path, _ = shop
    a, b = run_export(tmp_path, tmp_path / "a"), run_export(tmp_path, tmp_path / "b")
    for rel in ("orders.ndjson", "order_items.ndjson"):
        assert open(os.path.join(a, rel)).read() == open(os.path.join(b, rel)).read()
    ea, eb = glob.glob(a + "/events/*.ndjson")[0], glob.glob(b + "/events/*.ndjson")[0]
    assert open(ea).read() == open(eb).read()


@pytest.mark.skipif(not (shutil.which("psql") and os.getenv("SSC_TEST_PG")),
                    reason="set SSC_TEST_PG to an EMPTY scratch PostgreSQL database to run the rehearsal")
def test_postgres_rehearsal(shop):
    tmp_path, _ = shop
    p = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "pg_rehearsal.py"), "--sqlite", str(tmp_path / "store.db"),
                        "--pg", os.environ["SSC_TEST_PG"]], capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
