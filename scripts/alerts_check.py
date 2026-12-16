"""Check the shop's data for security, payment and data problems, and email the team.

    python scripts/alerts_check.py              # urgent checks; email only what's urgent (run hourly)
    python scripts/alerts_check.py --digest     # everything, as one daily email, even when all is clear
    python scripts/alerts_check.py --test       # send a test email to ALERT_TO
    python scripts/alerts_check.py --dry-run    # print what would be sent; send and record nothing
    python scripts/alerts_check.py --ci-failed URL [--what "Shop tests"]   # used by GitHub Actions

It reads the orders database and the last two UTC days of the event log where the shop runs (your
laptop for now), so schedule it there. GitHub Actions can't see that data: it uses --test and
--ci-failed only. Settings are the ALERT_* environment variables described in store/alerts.py.
Exit code 1 if --test can't send, so a misconfiguration shows as a failed step.
"""
import argparse
import glob
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.events_report import MONITORS, run as events_run  # noqa: E402
from store.alerts import RULES, URGENT, notifier_from_env  # noqa: E402
from store.catalog import ROOT, load_store  # noqa: E402
from store.orders import OrderBook  # noqa: E402

MIN_QUESTIONS = 20  # share-based assistant monitors need this many questions before they can alert


def recent_event_files(events_dir, days=2):
    today = datetime.now(timezone.utc).date()
    wanted = {f"events-{today - timedelta(days=d)}.jsonl" for d in range(days)}
    return sorted(p for p in glob.glob(os.path.join(events_dir, "events-*.jsonl")) if os.path.basename(p) in wanted)


def findings(db_path, events_dir):
    """Every rule that fires now, as {rule, summary, detail}. Read-only."""
    out = []
    record = events_run(recent_event_files(events_dir), db_path)
    if record["quarantine_reasons"].get("personal_data_in_log"):
        out.append({"rule": "personal_data_in_log", "summary": "Personal data found in the last two days of events",
                    "detail": {"lines": record["quarantine_reasons"]["personal_data_in_log"],
                               "files": record["files"]}})
    if not record["balanced"]:
        out.append({"rule": "ledger_unbalanced", "summary": "The last two days of events don't balance",
                    "detail": {"lines_read": record["lines_read"], "valid": record["valid"],
                               "quarantined": record["quarantined"], "duplicates": record["duplicates"]}})
    rec = record["reconciliation"]
    if rec and rec["in_log_not_db"]:
        out.append({"rule": "orders_missing_from_db",
                    "summary": f"{len(rec['in_log_not_db'])} logged orders are not in the orders database",
                    "detail": {"order_ids": rec["in_log_not_db"]}})
    questions = record["events_by_type"].get("chat_question", 0)
    monitors = record["monitors"]
    for name, rule in (("handoff_share", "assistant_handoff_high"),
                       ("low_confidence_share", "assistant_low_confidence_high")):
        value, limit = monitors.get(name), MONITORS[name][0]
        if questions >= MIN_QUESTIONS and value is not None and value > limit:
            out.append({"rule": rule, "summary": f"{value:.0%} of {questions} questions (limit {limit:.0%})",
                        "detail": {"questions": questions, name: value}})
    if monitors.get("unknown_frame_share"):
        out.append({"rule": "unknown_frames", "summary": f"{monitors['unknown_frame_share']:.1%} of events",
                    "detail": {"share": monitors["unknown_frame_share"]}})
    if record["quarantined"]:
        out.append({"rule": "events_quarantined", "summary": f"{record['quarantined']} lines quarantined",
                    "detail": {k: v for k, v in record["quarantine_reasons"].items()}})

    if os.path.exists(db_path):
        orders = OrderBook(db_path, load_store())
        held = orders.unpaid_orders_holding_items()
        if held:
            out.append({"rule": "unpaid_orders_holding_items",
                        "summary": f"{len(held)} unpaid orders hold {sum(o['items'] for o in held)} items",
                        "detail": {"order_ids": [o["order_id"] for o in held]}})
        stale = orders.stale_pending_payments()
        if stale:
            out.append({"rule": "stale_pending_payments", "summary": f"{len(stale)} payments pending over 48 hours",
                        "detail": {"order_ids": sorted({p["order_id"] for p in stale}),
                                   "providers": sorted({p["provider"] for p in stale})}})
        late = orders.paid_orders_not_dispatched()
        if late:
            out.append({"rule": "orders_not_dispatched", "summary": f"{len(late)} paid orders not sent after 2 days",
                        "detail": {"order_ids": [o["order_id"] for o in late]}})
        undecided, not_arrived = orders.returns_needing_attention()
        if undecided or not_arrived:
            out.append({"rule": "returns_need_attention",
                        "summary": f"{len(undecided)} returned pieces to decide on, {len(not_arrived)} not back after 7 days",
                        "detail": {"to_decide": [r["return_id"] for r in undecided],
                                   "not_back": [r["return_id"] for r in not_arrived]}})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--digest", action="store_true")
    mode.add_argument("--test", action="store_true")
    mode.add_argument("--ci-failed", metavar="RUN_URL")
    ap.add_argument("--what", default="Shop checks", help="with --ci-failed: which workflow failed")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--db", default=os.getenv("STORE_DB") or os.path.join(ROOT, "data", "store.db"))
    ap.add_argument("--events-dir", default=os.getenv("EVENTS_DIR") or os.path.join(ROOT, "data", "events"))
    args = ap.parse_args(argv)

    notifier = notifier_from_env(ROOT)
    notifier.synchronous = True
    status = notifier.config.status()
    print(f"alerts: {'ready' if status['ready'] else 'NOT configured'}; recipients {len(status['recipients'])}; "
          f"sender {status['sender'] or 'unset'}; password {'set' if status['password_set'] else 'unset'}")

    if args.test:
        if args.dry_run:
            print("dry run: would send a test email")
            return 0
        r = notifier.send_test(who=os.getenv("GITHUB_WORKFLOW") and "GitHub Actions" or "alerts_check.py")
        print(f"test email: {r['outcome']}")
        return 0 if r["outcome"] == "sent" else 1

    if args.ci_failed:
        url = args.ci_failed if args.ci_failed.startswith("https://github.com/") else "(link not shown)"
        if args.dry_run:
            print(f"dry run: would alert ci_failed for {args.what}: {url}")
            return 0
        r = notifier.raise_alert("ci_failed", f"{args.what} failed on main", {"run": url}, source="github")
        print(f"ci_failed: {r['outcome']}")
        if r["outcome"] == "not_configured":
            print("::warning::Shop alerts are not configured: add ALERT_TO, ALERT_SMTP_USER and ALERT_SMTP_PASSWORD "
                  "as repository secrets.")
        return 0

    found = findings(args.db, args.events_dir)
    for f in found:
        print(f"{RULES[f['rule']].severity:7} {f['rule']}: {f['summary']}")
    if not found:
        print("all clear")
    if args.dry_run:
        return 0
    for f in found:
        if RULES[f["rule"]].severity == URGENT:
            r = notifier.raise_alert(f["rule"], f["summary"], f["detail"], source="check")
            print(f"  {f['rule']}: email {r['outcome']}")
    if args.digest:
        r = notifier.send_digest([f for f in found if RULES[f["rule"]].severity != URGENT])
        print(f"digest: {r['outcome']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
