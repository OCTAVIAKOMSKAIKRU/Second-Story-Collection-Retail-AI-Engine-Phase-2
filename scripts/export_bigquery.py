"""Prepare the shop's data for BigQuery: validated, free of personal data, ready to load.

    python scripts/export_bigquery.py                       # all event days + an orders snapshot
    python scripts/export_bigquery.py --project P --dataset ssc_shop   # also print the bq load commands

Writes data/exports/bigquery/<run_id>/ (ignored by git):
  events/<YYYYMMDD>.ndjson   one file per UTC day; loaded by REPLACING that day's partition, so a re-run
                             never double-counts (S8)
  <table>.ndjson             a full snapshot of each shop table, columns from an allow-list only
  manifest.json              the run record: rows in, rows out, quarantined, money totals (S3, S7)

It loads nothing. Loading is a separate, deliberate step (the printed `bq load` commands), because it
sends data to Google Cloud.

Personal data (POPIA, S6): customer name, email, phone and free-text notes never leave the shop.
The browser session id is replaced by a one-way hash, so sessions can be counted, not traced (a plain
hash is enough there: session ids are 128 random bits, so they can't be guessed and hashed back).
Orders carry `customer_key`, an HMAC-SHA-256 of the normalised email (store/privacy.py), so repeat
buyers can be counted without the email. It needs PII_HASH_KEY; without it the column is left empty.
The orders database is opened read-only.
"""
import argparse
import glob
import hashlib
import json
import os
import sqlite3
import sys
import uuid
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from store.catalog import ROOT  # noqa: E402
from scripts.events_report import check_line  # noqa: E402  (the same gates as the events report)
from store.privacy import pii_key, pii_secret  # noqa: E402

PIPELINE_VERSION = "bq-export-v2"  # v2: orders.customer_key (keyed hash)
SCHEMAS = os.path.join(ROOT, "db", "bigquery")

# Columns that may leave the shop, per table. Anything not listed stays in the operational database.
ALLOW = {
    "orders": ["order_id", "created_at", "status", "delivery_id", "delivery_fee", "subtotal", "total", "catalog_version"],
    "order_items": ["order_id", "item_id", "price_zar"],
    "payments": ["payment_id", "order_id", "provider", "amount_cents", "status", "created_at", "updated_at"],
    "refunds": ["refund_id", "order_id", "payment_id", "amount_cents", "status", "requested_at", "approved_at",
                "single_approver", "updated_at"],
    "fulfilments": ["order_id", "delivery_id", "status", "address_arranged", "promised_days", "dispatched_at",
                    "delivered_at", "updated_at"],
    "returns": ["return_id", "order_id", "item_id", "reason", "status", "requested_at", "received_at", "decided_at",
                "updated_at"],
}
EVENT_FIELDS = ["event_id", "ts", "event_type", "frame", "item_id", "order_id", "confidence", "handoff", "sources",
                "kb_version", "reason", "value_zar", "provider", "outcome", "lang"]  # + session_key; never `query`


def session_key(session_id):
    return hashlib.sha256(f"ssc-session:{session_id}".encode()).hexdigest()[:20] if session_id else None


def schema_fields(name):
    with open(os.path.join(SCHEMAS, f"{name}.json"), encoding="utf-8") as f:
        return [c["name"] for c in json.load(f)]


def export_events(paths, out_dir):
    seen, quarantine, by_day = set(), Counter(), defaultdict(list)
    lines = duplicates = 0
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                if not raw.strip():
                    continue
                lines += 1
                e, reason = check_line(raw)
                if reason:
                    quarantine[reason] += 1
                elif e["event_id"] in seen:
                    duplicates += 1
                else:
                    seen.add(e["event_id"])
                    row = {k: e[k] for k in EVENT_FIELDS if e.get(k) is not None}
                    row["session_key"] = session_key(e.get("session_id"))
                    row["pipeline_version"] = PIPELINE_VERSION
                    by_day[e["ts"][:10].replace("-", "")].append(row)
    os.makedirs(os.path.join(out_dir, "events"), exist_ok=True)
    for day, rows in by_day.items():
        rows.sort(key=lambda r: (r["ts"], r["event_id"]))  # same input, same file (S8)
        with open(os.path.join(out_dir, "events", f"{day}.ndjson"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)
    exported = sum(len(r) for r in by_day.values())
    if lines != exported + sum(quarantine.values()) + duplicates:  # S3: the ledger must balance
        raise SystemExit(f"events ledger does not balance: {lines} read")
    return {"lines_read": lines, "exported": exported, "quarantined": dict(quarantine), "duplicates": duplicates,
            "days": sorted(by_day)}


def export_tables(db_path, out_dir, secret=None):
    if not os.path.exists(db_path):
        return {"skipped": f"no orders database at {db_path}"}
    summary = {}
    with closing(sqlite3.connect(f"file:{os.path.abspath(db_path)}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        have = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table, cols in ALLOW.items():
            if table not in have:
                continue
            rows = [dict(r) for r in db.execute(f"SELECT {', '.join(cols)} FROM {table}")]  # names from ALLOW only
            if table == "orders":
                # The email is read here only to derive the keyed hash; it is never written out.
                emails = dict(db.execute("SELECT order_id, customer_email FROM orders").fetchall())
                for r in rows:
                    r["customer_key"] = pii_key("email", emails.get(r["order_id"]), secret)
            with open(os.path.join(out_dir, f"{table}.ndjson"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps({k: v for k, v in r.items() if v is not None}, separators=(",", ":")) + "\n"
                             for r in rows)
            summary[table] = {"rows": len(rows)}
            if table == "orders":
                summary[table]["customer_key"] = "on" if secret else "off: PII_HASH_KEY not set (32+ characters)"
        if "orders" in have:  # S7: totals to reconcile against BigQuery after loading
            summary["orders"]["sum_total_zar"] = db.execute("SELECT COALESCE(SUM(total), 0) FROM orders").fetchone()[0]
        if "payments" in have:
            summary["payments"]["sum_paid_cents"] = db.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) FROM payments WHERE status = 'paid'").fetchone()[0]
    return summary


def load_commands(project, dataset, out_dir, manifest):
    """The bq commands that would load this run. Printed, never run here."""
    ds = f"{project}:{dataset}"
    cmds = []
    for day in manifest["events"]["days"]:
        cmds.append(f"bq load --source_format=NEWLINE_DELIMITED_JSON --replace --time_partitioning_field=ts "
                    f"--time_partitioning_type=DAY --require_partition_filter '{ds}.events${day}' "
                    f"{os.path.join(out_dir, 'events', day + '.ndjson')} {os.path.join(SCHEMAS, 'events.json')}")
    for table, info in manifest["tables"].items():
        if isinstance(info, dict) and "rows" in info:
            cmds.append(f"bq load --source_format=NEWLINE_DELIMITED_JSON --replace '{ds}.{table}' "
                        f"{os.path.join(out_dir, table + '.ndjson')} {os.path.join(SCHEMAS, table + '.json')}")
    return cmds


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--events-dir", default=os.getenv("EVENTS_DIR") or os.path.join(ROOT, "data", "events"))
    ap.add_argument("--db", default=os.getenv("STORE_DB") or os.path.join(ROOT, "data", "store.db"))
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "exports", "bigquery"))
    ap.add_argument("--project", help="GCP project id, to print the load commands")
    ap.add_argument("--dataset", default="ssc_shop")
    args = ap.parse_args(argv)

    run_id = f"bq-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"
    out_dir = os.path.join(args.out, run_id)
    os.makedirs(out_dir, exist_ok=True)
    manifest = {"run_id": run_id, "pipeline_version": PIPELINE_VERSION,
                "events": export_events(sorted(glob.glob(os.path.join(args.events_dir, "*.jsonl"))), out_dir),
                "tables": export_tables(args.db, out_dir, pii_secret())}
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    ev = manifest["events"]
    print(f"{run_id}: {ev['exported']} events over {len(ev['days'])} day(s) "
          f"({sum(ev['quarantined'].values())} quarantined, {ev['duplicates']} duplicates); "
          + ", ".join(f"{t} {i['rows']}" for t, i in manifest["tables"].items() if isinstance(i, dict) and "rows" in i))
    print(f"files: {out_dir}")
    if args.project:
        print("\nTo load (sends data to Google Cloud; run only when approved):")
        for c in load_commands(args.project, args.dataset, out_dir, manifest):
            print("  " + c)
    return 0


if __name__ == "__main__":
    sys.exit(main())
