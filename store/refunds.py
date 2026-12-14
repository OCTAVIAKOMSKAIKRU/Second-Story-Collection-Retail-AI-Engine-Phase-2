"""Sending approved refunds to the payment provider, and checking on them.

Refunds are started by a person on the server (scripts/refund.py), never from the web shop: the shop
has no staff login, and money going out needs a deliberate, recorded approval (Ozow's secure
integration checklist asks for exactly that).

If a call to the provider fails part-way (a timeout, say), the refund is NOT sent again automatically:
Peach's refund call has no idempotency key, so a blind retry could pay the customer twice. It is
parked as 'pending' with no provider reference, and a person confirms it on the provider's dashboard
and records the outcome with `scripts/refund.py resolve`.
"""
from store.orders import OrderError
from store.payments import PaymentError

UNSENT = "send failed: confirm on the provider dashboard before doing anything else"


def _log(events, refund, status):
    if events is None:
        return
    try:
        events.record("refund_updated", None, "06_Order", order_id=refund["order_id"], outcome=status,
                      value_zar=refund["amount_cents"] // 100)
    except OSError:
        pass


def submit(book, providers, refund_id, events=None):
    """Send one approved refund. Returns the refund as stored afterwards."""
    refund = book.get_refund(refund_id)
    if not refund or refund["status"] != "approved":
        raise OrderError("Only an approved refund can be sent.", "refund")
    payment = book.paid_payment(refund["order_id"])
    if not payment or payment["payment_id"] != refund["payment_id"]:
        raise OrderError("The refund's payment is no longer the order's confirmed payment.", "refund")
    provider = providers.get(payment["provider"])
    if provider is None:
        raise OrderError(f"The {payment['provider']} provider isn't configured here; nothing was sent.", "provider")
    try:
        result = provider.refund(payment, refund)
    except PaymentError as e:
        book.record_refund(refund_id, "pending", None, f"{UNSENT} ({e})")
        _log(events, refund, "unknown")
        return book.get_refund(refund_id)
    book.record_refund(refund_id, result["status"], result["provider_ref"], result["detail"])
    _log(events, refund, result["status"])
    return book.get_refund(refund_id)


def check(book, providers, events=None):
    """Ask the provider about every pending refund that was actually sent. Returns what changed."""
    changed = []
    for refund in book.refunds(statuses=("pending",)):
        provider = providers.get(book.paid_payment(refund["order_id"])["provider"]) if refund["provider_ref"] else None
        if provider is None:
            continue  # unsent or provider not configured: for a person, not for a retry
        try:
            result = provider.refund_status(refund)
        except PaymentError:
            continue
        if result["status"] != "pending":
            book.record_refund(refund["refund_id"], result["status"], None, result["detail"])
            _log(events, refund, result["status"])
            changed.append((refund["refund_id"], result["status"]))
    return changed
