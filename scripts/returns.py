"""Record pieces coming back, and decide whether each goes back on sale. Run on the server.

    python scripts/returns.py open SS-ABC123 SSC-0005 --by Kamo --reason damaged_in_transit [--note "..."]
        [--late "why"]   # needed more than 30 days after delivery (not for faulty / not_as_described: 6 months)
    python scripts/returns.py received 4 --by Kamo          # the piece is back with us
    python scripts/returns.py restock 4 --by Thabang        # back on sale at its listed price
    python scripts/returns.py write-off 4 --by Thabang      # stays off sale for good
    python scripts/returns.py reject 4 --by Thabang         # return not accepted (before it arrives)
    python scripts/returns.py list [--order SS-ABC123] [--open]

Reasons: damaged_in_transit, not_as_described, faulty, changed_mind, other. Restocking needs the piece
received first, and releases its hold so anyone can buy it again; the decision is recorded with the name
given. A return never moves money: request a refund separately with scripts/refund.py (two people).
Uses the same STORE_DB and EVENTS_DIR as the shop.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from store.catalog import ROOT, load_store  # noqa: E402
from store.events import EventLog  # noqa: E402
from store.orders import RETURN_REASONS, OrderBook, OrderError  # noqa: E402

OPEN = ("requested", "received")


def show(r, store):
    title = store.items.get(r["item_id"], {}).get("title", r["item_id"])
    who = [f"opened by {r['requested_by']}"]
    if r["received_by"]:
        who.append(f"received by {r['received_by']}")
    if r["decided_by"]:
        who.append(f"{r['status'].replace('_', ' ')} by {r['decided_by']}")
    print(f"#{r['return_id']:<4} {r['order_id']}  {r['item_id']} {title[:28]:<28} {r['status']:<11} "
          f"{r['reason']:<19} {', '.join(who)}")
    if r["note"]:
        print(f"      note: {r['note']}")


def log(events, r):
    if events is None:
        return
    try:
        events.record("return_updated", None, "06_Order", order_id=r["order_id"], item_id=r["item_id"],
                      outcome=r["status"], reason=r["reason"])
    except OSError:
        pass


def main(argv=None, book=None, events=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("list"); s.add_argument("--order"); s.add_argument("--open", action="store_true")
    s = sub.add_parser("open"); s.add_argument("order"); s.add_argument("item"); s.add_argument("--by", required=True)
    s.add_argument("--reason", required=True, choices=RETURN_REASONS); s.add_argument("--note")
    s.add_argument("--late", help="why a return more than 30 days after delivery is accepted")
    for name in ("received", "restock", "write-off", "reject"):
        s = sub.add_parser(name); s.add_argument("return_id", type=int); s.add_argument("--by", required=True)
    args = ap.parse_args(argv)

    book = book or OrderBook(os.getenv("STORE_DB") or os.path.join(ROOT, "data", "store.db"), load_store())
    events = events if events is not None else EventLog(os.getenv("EVENTS_DIR") or os.path.join(ROOT, "data", "events"))
    try:
        if args.cmd == "list":
            rows = book.returns(order_id=args.order, statuses=OPEN if args.open else None)
            for r in rows:
                show(r, book.store)
            print(f"{len(rows)} return(s)")
            return 0
        if args.cmd == "open":
            r = book.open_return(args.order, args.item, args.reason, args.by, args.note, late_reason=args.late)
            print("Next, when the piece is back: python scripts/returns.py received", r["return_id"], "--by <name>")
        elif args.cmd == "received":
            r = book.receive_return(args.return_id, args.by)
            print("Next: python scripts/returns.py restock", r["return_id"], "--by <name>   (or write-off)")
        elif args.cmd == "reject":
            r = book.reject_return(args.return_id, args.by)
        else:
            before = book.get_return(args.return_id)
            r = book.decide_return(args.return_id, "restocked" if args.cmd == "restock" else "written_off", args.by)
            if r["status"] == "restocked":
                state = book.availability(r["item_id"])
                print(f"{r['item_id']} is now {state} in the shop." if state else
                      f"{r['item_id']} is no longer in the catalogue, so it can't be shown for sale.")
            if before and not book.refunds(order_id=r["order_id"]):
                print("No refund is recorded for this order. If one is owed: python scripts/refund.py request",
                      r["order_id"], "--by <name> --reason \"...\"")
        show(r, book.store)
        log(events, r)
    except OrderError as e:
        print(f"Not done: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
