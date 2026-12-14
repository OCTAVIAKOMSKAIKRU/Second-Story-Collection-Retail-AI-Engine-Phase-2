"""Validate the shop's event log, balance it, watch for anomalies, and link questions to orders.

The Phase 3 standards applied to the shop's own data:
  S2  each line passes schema gates or goes to quarantine with a reason (never silently dropped)
  S3  one run record per run, and it must balance:
        lines_read = valid + quarantined + duplicates
  S4  named monitors with thresholds (handoff share, low-confidence share, unknown frames)
  S6  checks that no email or phone number reached the log
  S7  reconciles orders in the event log against the orders database
  S8  idempotent: duplicates are counted by event_id, the same input gives the same report

Usage:
  python scripts/events_report.py                    # all files in data/events
  python scripts/events_report.py --day 2026-12-14   # one UTC day
  python scripts/events_report.py --json             # machine-readable run record only
Exit code 1 if the ledger doesn't balance or a gate fails (S3: a failed run is reported as failed).
"""
import argparse
import glob
import json
import os
import re
import sqlite3
import sys
import uuid
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from store.catalog import ROOT  # noqa: E402
from store.events import EVENT_TYPES, FRAMES, SCHEMA_VERSION  # noqa: E402

PIPELINE_VERSION = "events-report-v1"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?:\+27|\b0)\d{9}\b")
MONITORS = {  # name: (threshold, direction). Fixed thresholds until there are 8+ weeks of history (S4).
    "handoff_share": (0.30, "max"),
    "low_confidence_share": (0.40, "max"),
    "unknown_frame_share": (0.0, "max"),
}
LOW_CONFIDENCE = 0.25


def check_line(raw):
    """Return (event, None) or (None, reason)."""
    try:
        e = json.loads(raw)
    except ValueError:
        return None, "not_json"
    if not isinstance(e, dict):
        return None, "not_object"
    if e.get("schema") != SCHEMA_VERSION:
        return None, "schema_version"
    for key in ("event_id", "ts", "event_type", "frame"):
        if not e.get(key):
            return None, f"missing_{key}"
    if e["event_type"] not in EVENT_TYPES:
        return None, "unknown_event_type"
    try:
        datetime.fromisoformat(e["ts"].replace("Z", "+00:00"))
    except ValueError:
        return None, "bad_timestamp"
    if e["event_type"] == "chat_question" and not isinstance(e.get("confidence"), (int, float)):
        return None, "chat_without_confidence"
    if e["event_type"] == "order_placed" and not e.get("order_id"):
        return None, "order_without_id"
    text = json.dumps(e)
    if EMAIL.search(text) or PHONE.search(text):
        return None, "personal_data_in_log"
    return e, None


def orders_in_db(db_path):
    if not os.path.exists(db_path):
        return None
    with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as db:
        try:
            return {r[0] for r in db.execute("SELECT order_id FROM orders")}
        except sqlite3.OperationalError:
            return None


def run(paths, db_path):
    started = datetime.now(timezone.utc)
    seen, events, quarantine = set(), [], Counter()
    lines_read = duplicates = 0
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                if not raw.strip():
                    continue
                lines_read += 1
                e, reason = check_line(raw)
                if reason:
                    quarantine[reason] += 1
                elif e["event_id"] in seen:
                    duplicates += 1
                else:
                    seen.add(e["event_id"])
                    events.append(e)
    events.sort(key=lambda e: (e["ts"], e["event_id"]))  # deterministic order (S8)

    by_type = Counter(e["event_type"] for e in events)
    questions = [e for e in events if e["event_type"] == "chat_question"]
    n_q = len(questions)
    measures = {
        "handoff_share": round(sum(1 for q in questions if q.get("handoff")) / n_q, 4) if n_q else None,
        "low_confidence_share": round(sum(1 for q in questions if q["confidence"] < LOW_CONFIDENCE) / n_q, 4) if n_q else None,
        "unknown_frame_share": round(sum(1 for e in events if e["frame"] not in FRAMES) / len(events), 4) if events else None,
    }
    alerts = [f"{name}={measures[name]} above {limit}" for name, (limit, _) in MONITORS.items()
              if measures[name] is not None and measures[name] > limit]

    # Funnel by session, and the question → order link the Phase 2 log could not make.
    sessions = defaultdict(set)
    for e in events:
        if e.get("session_id"):
            sessions[e["session_id"]].add(e["event_type"])
    asked = {s for s, t in sessions.items() if "chat_question" in t}
    ordered = {s for s, t in sessions.items() if "order_placed" in t}
    funnel = {
        "sessions": len(sessions),
        "viewed_product": sum(1 for t in sessions.values() if "product_view" in t),
        "added_to_cart": sum(1 for t in sessions.values() if "add_to_cart" in t),
        "started_checkout": sum(1 for t in sessions.values() if "checkout_started" in t),
        "ordered": len(ordered),
        "order_rate_if_asked": round(len(asked & ordered) / len(asked), 4) if asked else None,
        "order_rate_if_not_asked": round(len(ordered - asked) / (len(sessions) - len(asked)), 4)
        if len(sessions) > len(asked) else None,
    }
    unanswered = Counter(q.get("query", "") for q in questions if q.get("handoff")).most_common(10)

    # S7: every order the log saw should exist in the orders database, and vice versa.
    logged_orders = {e["order_id"] for e in events if e["event_type"] == "order_placed"}
    db_orders = orders_in_db(db_path)
    reconciliation = None
    if db_orders is not None:
        reconciliation = {"orders_in_log": len(logged_orders), "orders_in_db": len(db_orders),
                          "in_log_not_db": sorted(logged_orders - db_orders),
                          "in_db_not_log": sorted(db_orders - logged_orders)}
        if reconciliation["in_log_not_db"]:
            alerts.append(f"{len(reconciliation['in_log_not_db'])} logged orders missing from the orders database")

    valid = len(events)
    balanced = lines_read == valid + sum(quarantine.values()) + duplicates
    gate_failures = []
    if quarantine.get("personal_data_in_log"):
        gate_failures.append("personal data found in the event log")
    if not balanced:
        gate_failures.append("ledger does not balance")
    outcome = "failed" if gate_failures else ("warning" if alerts else "success")
    return {
        "run_id": f"events-{started.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}",
        "pipeline": PIPELINE_VERSION, "started_at": started.isoformat(timespec="seconds"),
        "files": [os.path.basename(p) for p in paths], "outcome": outcome,
        "lines_read": lines_read, "valid": valid, "quarantined": sum(quarantine.values()),
        "duplicates": duplicates, "balanced": balanced, "quarantine_reasons": dict(quarantine),
        "events_by_type": dict(sorted(by_type.items())), "monitors": measures, "alerts": alerts,
        "gate_failures": gate_failures, "funnel": funnel,
        "top_unanswered": [{"query": q, "count": c} for q, c in unanswered],
        "reconciliation": reconciliation,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--events-dir", default=os.getenv("EVENTS_DIR") or os.path.join(ROOT, "data", "events"))
    ap.add_argument("--db", default=os.getenv("STORE_DB") or os.path.join(ROOT, "data", "store.db"))
    ap.add_argument("--day", help="UTC day YYYY-MM-DD")
    ap.add_argument("--runs-file", default=os.path.join(ROOT, "data", "runs", "events_runs.jsonl"))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    pattern = f"events-{args.day}.jsonl" if args.day else "events-*.jsonl"
    paths = sorted(glob.glob(os.path.join(args.events_dir, pattern)))
    record = run(paths, args.db)
    os.makedirs(os.path.dirname(args.runs_file), exist_ok=True)
    with open(args.runs_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, separators=(",", ":")) + "\n")

    if args.json:
        print(json.dumps(record, indent=2))
    else:
        print(f"run_id: {record['run_id']}\noutcome: {record['outcome']}\nbalanced: {record['balanced']}")
        print(f"lines_read: {record['lines_read']} = valid {record['valid']} + quarantined {record['quarantined']}"
              f" + duplicates {record['duplicates']}")
        for k, v in record["monitors"].items():
            print(f"{k}: {v}")
        print("funnel: " + ", ".join(f"{k}={v}" for k, v in record["funnel"].items()))
        if record["reconciliation"]:
            r = record["reconciliation"]
            print(f"orders: log={r['orders_in_log']} db={r['orders_in_db']} "
                  f"log_only={len(r['in_log_not_db'])} db_only={len(r['in_db_not_log'])}")
        for a in record["alerts"] + record["gate_failures"]:
            print(f"ALERT: {a}")
    return 1 if record["outcome"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
