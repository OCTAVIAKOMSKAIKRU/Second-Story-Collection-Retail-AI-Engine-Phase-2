"""The weekly operations report: sales, stock, delivery, payments and shoppers for one week.

    python scripts/ops_report.py                     # last complete week (Monday to Sunday, SAST), printed
    python scripts/ops_report.py --week 2026-12-09   # the week holding that date
    python scripts/ops_report.py --email             # also email it to ALERT_TO (Monday mornings)
    python scripts/ops_report.py --json              # the numbers as JSON

It reads the catalogue, the orders database (read-only) and the event log where the shop runs, so
schedule it there. Definitions are in store/reporting.py. The staff page /ops/report shows the same
report, including the assistant's top unanswered questions, which email leaves out.
"""
import argparse
import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from store import reporting  # noqa: E402
from store.alerts import notifier_from_env  # noqa: E402
from store.catalog import ROOT, load_store  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--week", type=date.fromisoformat, help="any date in the week, YYYY-MM-DD")
    ap.add_argument("--email", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--db", default=os.getenv("STORE_DB") or os.path.join(ROOT, "data", "store.db"))
    ap.add_argument("--events-dir", default=os.getenv("EVENTS_DIR") or os.path.join(ROOT, "data", "events"))
    args = ap.parse_args(argv)

    start, end = reporting.week_bounds(args.week)
    report = reporting.build(load_store(), args.db, args.events_dir, start, end)
    text = reporting.as_text(report)
    print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else text)

    if args.email:
        notifier = notifier_from_env(ROOT)
        m = report["money"]
        subject = (f"Weekly report · {report['week_start']} · net {reporting.zar(m['net_takings_zar'])}, "
                   f"{m['orders_paid']} paid order(s)")
        r = notifier.send_report(subject, text, {"week_start": report["week_start"], "orders_paid": m["orders_paid"]})
        print(f"\nemail: {r['outcome']}", file=sys.stderr)
        return 0 if r["outcome"] == "sent" else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
