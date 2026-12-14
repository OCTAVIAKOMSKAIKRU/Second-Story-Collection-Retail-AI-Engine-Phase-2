"""Refund a paid order: request, approve (a second person), send, check. Run on the server.

    python scripts/refund.py list [--order SS-...]
    python scripts/refund.py request SS-ABC123 --by Thabang --reason "Piece arrived damaged" [--amount 480]
    python scripts/refund.py approve 3 --by Kamo            # sends it to the provider
    python scripts/refund.py reject 3 --by Kamo
    python scripts/refund.py send 3                         # an approved refund that wasn't sent (e.g. provider was off)
    python scripts/refund.py check                          # ask providers about pending refunds
    python scripts/refund.py resolve 3 --by Thabang --status complete --note "seen on Ozow dashboard"

The amount is in rand and defaults to everything still refundable. Approving needs a different name
from the requester; --single-approver allows one person to do both and records that it happened.
Uses the same STORE_DB and provider settings (OZOW_*, PEACH_*, PAYMENTS_DEMO) as the shop.
Refunding does not put the pieces back on sale: that is decided separately.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from store import refunds as flow  # noqa: E402
from store.catalog import ROOT, load_store  # noqa: E402
from store.events import EventLog  # noqa: E402
from store.orders import OrderBook, OrderError  # noqa: E402
from store.payments import providers_from_env  # noqa: E402


def rand(cents):
    return f"R{cents / 100:,.2f}"


def show(r):
    verb = "rejected" if r["status"] == "rejected" else "approved"
    who = f"requested by {r['requested_by']}" + (f", {verb} by {r['approved_by']}" if r["approved_by"] else "")
    flag = " [single approver]" if r["single_approver"] else ""
    print(f"#{r['refund_id']:<4} {r['order_id']}  {rand(r['amount_cents']):>12}  {r['status']:<9} {who}{flag}")
    print(f"      reason: {r['reason']}" + (f" | {r['detail']}" if r["detail"] else ""))


def main(argv=None, book=None, providers=None, events=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("list"); s.add_argument("--order")
    s = sub.add_parser("request"); s.add_argument("order"); s.add_argument("--by", required=True)
    s.add_argument("--reason", required=True); s.add_argument("--amount", type=float, help="rand; default: all")
    s = sub.add_parser("approve"); s.add_argument("refund_id", type=int); s.add_argument("--by", required=True)
    s.add_argument("--single-approver", action="store_true")
    s = sub.add_parser("reject"); s.add_argument("refund_id", type=int); s.add_argument("--by", required=True)
    s = sub.add_parser("send"); s.add_argument("refund_id", type=int)
    sub.add_parser("check")
    s = sub.add_parser("resolve"); s.add_argument("refund_id", type=int); s.add_argument("--by", required=True)
    s.add_argument("--status", choices=("complete", "failed"), required=True); s.add_argument("--note", required=True)
    args = ap.parse_args(argv)

    book = book or OrderBook(os.getenv("STORE_DB") or os.path.join(ROOT, "data", "store.db"), load_store())
    providers = providers if providers is not None else providers_from_env()
    events = events or EventLog(os.getenv("EVENTS_DIR") or os.path.join(ROOT, "data", "events"))
    try:
        if args.cmd == "list":
            rows = book.refunds(order_id=args.order)
            for r in rows:
                show(r)
            print(f"{len(rows)} refund(s)")
        elif args.cmd == "request":
            cents = book.refundable_cents(args.order) if args.amount is None else int(round(args.amount * 100))
            rid = book.request_refund(args.order, cents, args.reason, args.by)
            show(book.get_refund(rid))
            print("Waiting for approval by a second person: python scripts/refund.py approve", rid, "--by <name>")
        elif args.cmd == "approve":
            r = book.get_refund(args.refund_id)
            if r:
                print(f"Approving {rand(r['amount_cents'])} back to the customer of {r['order_id']}.")
            book.approve_refund(args.refund_id, args.by, args.single_approver)
            show(flow.submit(book, providers, args.refund_id, events))
        elif args.cmd == "reject":
            book.reject_refund(args.refund_id, args.by)
            show(book.get_refund(args.refund_id))
        elif args.cmd == "send":
            show(flow.submit(book, providers, args.refund_id, events))
        elif args.cmd == "check":
            changed = flow.check(book, providers, events)
            print(f"{len(changed)} refund(s) changed: {changed}" if changed else "No pending refund changed.")
        elif args.cmd == "resolve":
            r = book.get_refund(args.refund_id)
            if not r or r["status"] != "pending":
                raise OrderError("Only a pending refund can be resolved by hand.", "refund")
            book.record_refund(args.refund_id, args.status, None, f"resolved by {args.by[:60]}: {args.note[:150]}")
            show(book.get_refund(args.refund_id))
    except OrderError as e:
        print(f"Not done: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
