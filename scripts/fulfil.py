"""Record getting paid orders to shoppers: dispatched, delivered, collected, or failed. Run on the server.

    python scripts/fulfil.py todo                       # paid orders not sent yet, oldest first
    python scripts/fulfil.py dispatch SS-ABC123 --by Kamo --arranged whatsapp --ref PX12345678
    python scripts/fulfil.py delivered SS-ABC123 --by Kamo
    python scripts/fulfil.py failed SS-ABC123 --by Kamo --note "returned to sender, not collected"
    python scripts/fulfil.py collected SS-ABC123 --by Thabang     # older Woodstock-collection orders only (retired)
    python scripts/fulfil.py list [--open]
    python scripts/fulfil.py unpaid                     # unpaid orders holding pieces off sale, oldest first
    python scripts/fulfil.py cancel SS-ABC123 --by Thabang   # cancel an unpaid order; its pieces go back on sale

--arranged says how the delivery address was agreed with the shopper (whatsapp, phone, email, in_person).
The shop never stores the address itself: don't put it in --note either. --ref is the courier's tracking
reference. Uses the same STORE_DB and EVENTS_DIR as the shop.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from store.catalog import ROOT, load_store  # noqa: E402
from store.events import EventLog  # noqa: E402
from store.orders import ARRANGED, OrderBook, OrderError  # noqa: E402


def show(f, store):
    label = store.delivery.get(f["delivery_id"], {}).get("label", f["delivery_id"])
    when = f"sent {f['dispatched_at'][:10]} by {f['dispatched_by']}" if f["address_arranged"] != "collection" \
        else f"collected {f['dispatched_at'][:10]}, handed over by {f['dispatched_by']}"
    extra = f", ref {f['courier_ref']}" if f["courier_ref"] else ""
    closed = "" if f["address_arranged"] == "collection" else \
        f", {f['status']} {f['delivered_at'][:10]}" if f["delivered_at"] else \
        (f", {f['status']}" if f["status"] != "dispatched" else "")
    promise = f" (promised within {f['promised_days']} days)" if f["promised_days"] else ""
    print(f"{f['order_id']}  {label:<22} {f['status']:<10} {when}{extra}{closed}{promise}")
    if f["note"]:
        print(f"      note: {f['note']}")


def log(events, f):
    if events is None:
        return
    try:
        events.record("fulfilment_updated", None, "06_Order", order_id=f["order_id"], outcome=f["status"],
                      provider=f["delivery_id"])
    except OSError:
        pass


def main(argv=None, book=None, events=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("todo")
    s = sub.add_parser("list"); s.add_argument("--open", action="store_true", help="only orders still on their way")
    s = sub.add_parser("dispatch"); s.add_argument("order"); s.add_argument("--by", required=True)
    s.add_argument("--arranged", required=True, choices=ARRANGED); s.add_argument("--ref"); s.add_argument("--note")
    s = sub.add_parser("collected"); s.add_argument("order"); s.add_argument("--by", required=True)
    s.add_argument("--note")
    s = sub.add_parser("delivered"); s.add_argument("order"); s.add_argument("--by", required=True)
    s = sub.add_parser("failed"); s.add_argument("order"); s.add_argument("--by", required=True)
    s.add_argument("--note", required=True)
    sub.add_parser("unpaid")
    s = sub.add_parser("cancel"); s.add_argument("order"); s.add_argument("--by", required=True)
    args = ap.parse_args(argv)

    book = book or OrderBook(os.getenv("STORE_DB") or os.path.join(ROOT, "data", "store.db"), load_store())
    events = events if events is not None else EventLog(os.getenv("EVENTS_DIR") or os.path.join(ROOT, "data", "events"))
    try:
        if args.cmd == "todo":
            rows = book.paid_orders_not_dispatched(older_than_hours=0)
            for r in rows:
                label = book.store.delivery.get(r["delivery_id"], {}).get("label", r["delivery_id"])
                print(f"{r['order_id']}  {label:<22} paid {r['paid_at'][:16].replace('T', ' ')} UTC")
            print(f"{len(rows)} paid order(s) waiting to be sent or collected")
        elif args.cmd == "unpaid":
            rows = book.unpaid_orders_holding_items(older_than_hours=-1)  # every one, even one placed this second
            for r in rows:
                print(f"{r['order_id']}  placed {r['created_at'][:16].replace('T', ' ')} UTC  holds {r['items']} piece(s)")
            print(f"{len(rows)} unpaid order(s) holding pieces. Contact the shopper, or: fulfil.py cancel <order> --by <name>")
        elif args.cmd == "cancel":
            released = book.cancel_unpaid(args.order, args.by)
            print(f"{args.order} cancelled by {' '.join(args.by.split())}. Back on sale: {', '.join(released) or 'nothing was held'}")
            if events is not None:
                try:
                    events.record("fulfilment_updated", None, "06_Order", order_id=args.order, outcome="cancelled")
                except OSError:
                    pass
        elif args.cmd == "list":
            rows = book.fulfilments(("dispatched",) if args.open else None)
            for f in rows:
                show(f, book.store)
            print(f"{len(rows)} order(s)")
        elif args.cmd in ("dispatch", "collected"):
            f = book.dispatch(args.order, args.by, getattr(args, "arranged", None), getattr(args, "ref", None),
                              args.note, collected=args.cmd == "collected")
            show(f, book.store)
            log(events, f)
        elif args.cmd in ("delivered", "failed"):
            f = book.close_fulfilment(args.order, args.cmd, args.by, getattr(args, "note", None))
            show(f, book.store)
            log(events, f)
            if args.cmd == "failed":
                print("If the shopper is owed money, request a refund: python scripts/refund.py request", args.order,
                      "--by <name> --reason \"...\"")
    except OrderError as e:
        print(f"Not done: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
