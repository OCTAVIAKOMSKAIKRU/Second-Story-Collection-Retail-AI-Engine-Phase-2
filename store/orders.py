"""Orders, in SQLite (the standard library), with one rule above all: a one-of-a-kind item can
only be sold once.

- Prices and delivery fees come from the catalogue and store facts on the server, never from the browser.
- An order and its item reservations are written in one transaction; a UNIQUE key on the
  reserved item makes a double sale impossible even if two people check out at the same moment.
- An order starts 'awaiting_payment'. It becomes 'paid' only through settle(), which is called with
  the provider API's own answer (see store/payments.py), never with what a browser or webhook said.
  settle() is idempotent: the same success twice changes nothing the second time.
- Contact details are kept here only because they are needed to fulfil the order (POPIA purpose),
  with the consent time recorded. They never go into the event log.
"""
import os
import re
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    order_id        TEXT PRIMARY KEY,
    created_at      TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('awaiting_payment','paid','cancelled','fulfilled')),
    delivery_id     TEXT NOT NULL,
    delivery_fee    INTEGER NOT NULL CHECK (delivery_fee >= 0),
    subtotal        INTEGER NOT NULL CHECK (subtotal > 0),
    total           INTEGER NOT NULL,
    customer_name   TEXT NOT NULL,
    customer_email  TEXT NOT NULL,
    customer_phone  TEXT NOT NULL,
    consent_at      TEXT NOT NULL,
    session_id      TEXT,
    catalog_version TEXT NOT NULL,
    CHECK (total = subtotal + delivery_fee)
);
CREATE TABLE IF NOT EXISTS order_items (
    order_id  TEXT NOT NULL REFERENCES orders(order_id),
    item_id   TEXT NOT NULL,
    price_zar INTEGER NOT NULL CHECK (price_zar > 0),
    PRIMARY KEY (order_id, item_id)
);
-- One live reservation per item: the double-sale guard.
CREATE TABLE IF NOT EXISTS reservations (
    item_id  TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    reserved_at TEXT NOT NULL
);
-- One row per attempt to pay (a shopper may try Ozow, cancel, then pay by card).
CREATE TABLE IF NOT EXISTS payments (
    payment_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id       TEXT NOT NULL REFERENCES orders(order_id),
    provider       TEXT NOT NULL,
    provider_ref   TEXT NOT NULL,
    amount_cents   INTEGER NOT NULL CHECK (amount_cents > 0),
    status         TEXT NOT NULL CHECK (status IN ('pending','paid','failed')),
    detail         TEXT,
    transaction_id TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE (provider, provider_ref)
);
-- At most one successful payment per order: a second success is a problem to look at, not revenue.
CREATE UNIQUE INDEX IF NOT EXISTS one_paid_payment_per_order ON payments(order_id) WHERE status = 'paid';
-- Refunds are money out: requested by one person, approved by another, then sent to the provider.
CREATE TABLE IF NOT EXISTS refunds (
    refund_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id        TEXT NOT NULL REFERENCES orders(order_id),
    payment_id      INTEGER NOT NULL REFERENCES payments(payment_id),
    amount_cents    INTEGER NOT NULL CHECK (amount_cents > 0),
    reason          TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('requested','approved','pending','complete','failed','rejected')),
    requested_by    TEXT NOT NULL,
    requested_at    TEXT NOT NULL,
    approved_by     TEXT,
    approved_at     TEXT,
    single_approver INTEGER NOT NULL DEFAULT 0,
    provider_ref    TEXT,
    detail          TEXT,
    updated_at      TEXT NOT NULL
);
"""

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE = re.compile(r"^(?:\+27|0)\d{9}$")
MAX_ITEMS_PER_ORDER = 10


class OrderError(ValueError):
    def __init__(self, message, field=None, unavailable=None):
        super().__init__(message)
        self.field = field
        self.unavailable = unavailable or []


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class OrderBook:
    def __init__(self, db_path, store):
        self.db_path = db_path
        self.store = store
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        with closing(self._connect()) as db:
            db.executescript(SCHEMA)

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def reserved_ids(self):
        with closing(self._connect()) as db:
            return {r["item_id"] for r in db.execute("SELECT item_id FROM reservations")}

    def availability(self, item_id):
        """'available', 'reserved' or 'sold': the catalogue status, overridden by live reservations."""
        item = self.store.items.get(item_id)
        if item is None:
            return None
        if item["status"] != "available":
            return item["status"]
        return "reserved" if item_id in self.reserved_ids() else "available"

    def quote(self, item_ids, delivery_id=None):
        """Server-side prices for a cart. Unknown ids are dropped; unavailable ones are listed."""
        ids = list(dict.fromkeys(i for i in item_ids if i in self.store.items))[:MAX_ITEMS_PER_ORDER]
        reserved = self.reserved_ids()
        lines, unavailable = [], []
        for i in ids:
            item = self.store.items[i]
            if item["status"] != "available" or i in reserved:
                unavailable.append(i)
            else:
                lines.append({"item_id": i, "title": item["title"], "grade": item["grade"], "price_zar": item["price_zar"]})
        subtotal = sum(l["price_zar"] for l in lines)
        delivery = self.store.delivery.get(delivery_id) if delivery_id else None
        fee = delivery["fee_zar"] if delivery else 0
        return {"lines": lines, "unavailable": unavailable, "subtotal": subtotal,
                "delivery_id": delivery["id"] if delivery else None, "delivery_fee": fee,
                "total": subtotal + fee if lines else 0}

    @staticmethod
    def validate_customer(name, email, phone, consent):
        name = " ".join(str(name or "").split())[:100]
        email = str(email or "").strip().lower()[:200]
        phone = re.sub(r"[\s-]", "", str(phone or ""))
        if len(name) < 2:
            raise OrderError("Please enter your name.", "name")
        if not EMAIL.match(email):
            raise OrderError("Please enter a valid email address.", "email")
        if not PHONE.match(phone):
            raise OrderError("Please enter a South African phone number, e.g. 082 123 4567.", "phone")
        if consent is not True:
            raise OrderError("Please agree to how we use your details so we can fulfil the order.", "consent")
        return name, email, phone

    def place(self, item_ids, delivery_id, name, email, phone, consent, session_id=None):
        if delivery_id not in self.store.delivery:
            raise OrderError("Please choose a delivery option.", "delivery")
        name, email, phone = self.validate_customer(name, email, phone, consent)
        requested = list(dict.fromkeys(i for i in item_ids if isinstance(i, str)))
        unknown = [i for i in requested if i not in self.store.items]
        if not requested or unknown:
            raise OrderError("Your cart has items we don't recognise. Please refresh your cart.", "cart")
        if len(requested) > MAX_ITEMS_PER_ORDER:
            raise OrderError(f"An order can hold at most {MAX_ITEMS_PER_ORDER} items.", "cart")

        order_id = "SS-" + secrets.token_hex(6).upper()
        now = _now()
        with closing(self._connect()) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                q = self.quote(requested, delivery_id)
                if q["unavailable"]:
                    raise OrderError("Some items were just ordered by someone else.", "cart", q["unavailable"])
                db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (order_id, now, "awaiting_payment", delivery_id, q["delivery_fee"], q["subtotal"],
                            q["total"], name, email, phone, now, session_id, self.store.catalog_version))
                for line in q["lines"]:
                    db.execute("INSERT INTO order_items VALUES (?,?,?)", (order_id, line["item_id"], line["price_zar"]))
                    db.execute("INSERT INTO reservations VALUES (?,?,?)", (line["item_id"], order_id, now))
                db.execute("COMMIT")
            except sqlite3.IntegrityError:
                db.execute("ROLLBACK")
                raise OrderError("Some items were just ordered by someone else.", "cart",
                                 [i for i in requested if self.availability(i) != "available"])
            except Exception:
                db.execute("ROLLBACK")
                raise
        return {"order_id": order_id, **q}

    # ---- payment ------------------------------------------------------------------------------

    def payable(self, order_id, session_id):
        """The order if this session placed it and it still awaits payment; else an OrderError."""
        with closing(self._connect()) as db:
            o = db.execute("SELECT order_id, status, total, session_id FROM orders WHERE order_id = ?",
                           (order_id,)).fetchone()
            attempts = db.execute("SELECT COUNT(*) FROM payments WHERE order_id = ?", (order_id,)).fetchone()[0]
        if not o or not session_id or o["session_id"] != session_id:
            raise OrderError("We couldn't find that order in this browser.", "order")
        if o["status"] != "awaiting_payment":
            raise OrderError("This order doesn't need payment.", "status")
        return {"order_id": o["order_id"], "total": o["total"], "attempt": attempts + 1}

    def is_owner(self, order_id, session_id):
        with closing(self._connect()) as db:
            o = db.execute("SELECT session_id FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        return bool(o and session_id and o["session_id"] == session_id)

    def add_payment(self, order_id, provider, provider_ref, amount_cents):
        now = _now()
        with closing(self._connect()) as db:
            cur = db.execute("INSERT INTO payments (order_id, provider, provider_ref, amount_cents, status, "
                             "created_at, updated_at) VALUES (?,?,?,?, 'pending', ?, ?)",
                             (order_id, provider, provider_ref, amount_cents, now, now))
            return cur.lastrowid

    def open_payments(self, provider=None, order_id=None, limit=50, max_age_hours=48):
        """Pending payments to check with their provider, newest first.

        Older ones are left alone (a provider link expires long before then) and belong in the
        team's manual reconciliation, so a stale row can't cost an API call on every webhook forever."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat(timespec="seconds")
        sql = "SELECT * FROM payments WHERE status = 'pending' AND created_at >= ?"
        args = [cutoff.replace("+00:00", "Z")]
        if provider:
            sql += " AND provider = ?"; args.append(provider)
        if order_id:
            sql += " AND order_id = ?"; args.append(order_id)
        sql += " ORDER BY payment_id DESC LIMIT ?"; args.append(limit)
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(sql, args)]

    def stale_pending_payments(self, older_than_hours=48):
        """Read-only, for alerts: pending payments the shop no longer checks automatically."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=older_than_hours)).isoformat(timespec="seconds")
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(
                "SELECT payment_id, order_id, provider, created_at FROM payments WHERE status = 'pending' "
                "AND created_at < ? ORDER BY created_at", (cutoff.replace("+00:00", "Z"),))]

    def unpaid_orders_holding_items(self, older_than_hours=24):
        """Read-only, for alerts: orders still awaiting payment that keep items reserved."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=older_than_hours)).isoformat(timespec="seconds")
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(
                "SELECT o.order_id, o.created_at, COUNT(r.item_id) AS items FROM orders o "
                "JOIN reservations r ON r.order_id = o.order_id WHERE o.status = 'awaiting_payment' "
                "AND o.created_at < ? GROUP BY o.order_id ORDER BY o.created_at", (cutoff.replace("+00:00", "Z"),))]

    def settle(self, payment_id, outcome, detail=None, transaction_id=None):
        """Apply a provider-confirmed outcome. Returns 'paid', 'already_paid', 'pending', 'failed' or 'conflict'.

        'paid' needs the payment amount to equal the order total, and the order to still await payment.
        """
        now = _now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                p = db.execute("SELECT * FROM payments WHERE payment_id = ?", (payment_id,)).fetchone()
                if p is None:
                    raise OrderError("unknown payment", "payment")
                if p["status"] == "paid":
                    db.execute("COMMIT")
                    return "already_paid"
                o = db.execute("SELECT status, total FROM orders WHERE order_id = ?", (p["order_id"],)).fetchone()
                if outcome == "paid":
                    if o["status"] != "awaiting_payment" or p["amount_cents"] != o["total"] * 100:
                        db.execute("UPDATE payments SET detail = ?, updated_at = ? WHERE payment_id = ?",
                                   (f"conflict: order is {o['status']}", now, payment_id))
                        db.execute("COMMIT")
                        return "conflict"
                    db.execute("UPDATE payments SET status = 'paid', detail = ?, transaction_id = ?, updated_at = ? "
                               "WHERE payment_id = ?", (detail, transaction_id, now, payment_id))
                    db.execute("UPDATE orders SET status = 'paid' WHERE order_id = ? AND status = 'awaiting_payment'",
                               (p["order_id"],))
                elif outcome == "failed":
                    db.execute("UPDATE payments SET status = 'failed', detail = ?, updated_at = ? WHERE payment_id = ?",
                               (detail, now, payment_id))
                else:
                    db.execute("UPDATE payments SET detail = ?, updated_at = ? WHERE payment_id = ?",
                               (detail, now, payment_id))
                db.execute("COMMIT")
                return outcome
            except Exception:
                db.execute("ROLLBACK")
                raise

    # ---- refunds ------------------------------------------------------------------------------
    # Statuses: requested -> approved -> pending -> complete | failed;  requested -> rejected.
    # Counted against the payment: everything except failed and rejected (money that is out, or may go out).

    REFUND_LIVE = ("requested", "approved", "pending", "complete")

    def paid_payment(self, order_id):
        with closing(self._connect()) as db:
            p = db.execute("SELECT * FROM payments WHERE order_id = ? AND status = 'paid'", (order_id,)).fetchone()
        return dict(p) if p else None

    def refundable_cents(self, order_id):
        p = self.paid_payment(order_id)
        if not p:
            return 0
        with closing(self._connect()) as db:
            used = db.execute(f"SELECT COALESCE(SUM(amount_cents), 0) FROM refunds WHERE payment_id = ? AND status IN "
                              f"({','.join('?' * len(self.REFUND_LIVE))})", (p["payment_id"], *self.REFUND_LIVE)).fetchone()[0]
        return p["amount_cents"] - used

    def request_refund(self, order_id, amount_cents, reason, requested_by):
        reason, requested_by = " ".join(str(reason or "").split())[:200], " ".join(str(requested_by or "").split())[:60]
        if len(reason) < 5:
            raise OrderError("Give a reason for the refund (at least a few words).", "reason")
        if not requested_by:
            raise OrderError("Say who is requesting the refund.", "requested_by")
        if not isinstance(amount_cents, int) or amount_cents <= 0:
            raise OrderError("The refund amount must be more than R0.", "amount")
        now = _now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")  # the limit check and the insert happen together
            try:
                p = db.execute("SELECT * FROM payments WHERE order_id = ? AND status = 'paid'", (order_id,)).fetchone()
                if not p:
                    raise OrderError("This order has no confirmed payment to refund.", "order")
                used = db.execute(f"SELECT COALESCE(SUM(amount_cents), 0) FROM refunds WHERE payment_id = ? AND status "
                                  f"IN ({','.join('?' * len(self.REFUND_LIVE))})",
                                  (p["payment_id"], *self.REFUND_LIVE)).fetchone()[0]
                if amount_cents > p["amount_cents"] - used:
                    raise OrderError(f"At most R{(p['amount_cents'] - used) / 100:,.2f} can still be refunded on this order.",
                                     "amount")
                cur = db.execute("INSERT INTO refunds (order_id, payment_id, amount_cents, reason, status, requested_by, "
                                 "requested_at, updated_at) VALUES (?,?,?,?, 'requested', ?, ?, ?)",
                                 (order_id, p["payment_id"], amount_cents, reason, requested_by, now, now))
                db.execute("COMMIT")
                return cur.lastrowid
            except Exception:
                db.execute("ROLLBACK")
                raise

    def get_refund(self, refund_id):
        with closing(self._connect()) as db:
            r = db.execute("SELECT * FROM refunds WHERE refund_id = ?", (refund_id,)).fetchone()
        return dict(r) if r else None

    def approve_refund(self, refund_id, approved_by, single_approver=False):
        """Move 'requested' to 'approved'. Only one caller can win, so a refund is never sent twice."""
        approved_by = " ".join(str(approved_by or "").split())[:60]
        r = self.get_refund(refund_id)
        if not r:
            raise OrderError("No such refund.", "refund")
        if not approved_by:
            raise OrderError("Say who is approving the refund.", "approved_by")
        if approved_by.casefold() == r["requested_by"].casefold() and not single_approver:
            raise OrderError("The person approving a refund must be different from the person who requested it.",
                             "approved_by")
        with closing(self._connect()) as db:
            cur = db.execute("UPDATE refunds SET status = 'approved', approved_by = ?, approved_at = ?, "
                             "single_approver = ?, updated_at = ? WHERE refund_id = ? AND status = 'requested'",
                             (approved_by, _now(), int(bool(single_approver)), _now(), refund_id))
        if cur.rowcount != 1:
            raise OrderError(f"Refund {refund_id} is {r['status']}, not waiting for approval.", "refund")
        return self.get_refund(refund_id)

    def reject_refund(self, refund_id, rejected_by):
        with closing(self._connect()) as db:
            cur = db.execute("UPDATE refunds SET status = 'rejected', approved_by = ?, detail = 'rejected', updated_at = ? "
                             "WHERE refund_id = ? AND status = 'requested'", (str(rejected_by)[:60], _now(), refund_id))
        if cur.rowcount != 1:
            raise OrderError("Only a refund waiting for approval can be rejected.", "refund")

    def record_refund(self, refund_id, status, provider_ref=None, detail=None):
        if status not in ("pending", "complete", "failed"):
            raise ValueError(status)
        with closing(self._connect()) as db:
            db.execute("UPDATE refunds SET status = ?, provider_ref = COALESCE(?, provider_ref), detail = ?, updated_at = ? "
                       "WHERE refund_id = ? AND status IN ('approved', 'pending')",
                       (status, provider_ref or None, detail, _now(), refund_id))

    def refunds(self, order_id=None, statuses=None):
        sql, args = "SELECT * FROM refunds WHERE 1 = 1", []
        if order_id:
            sql += " AND order_id = ?"; args.append(order_id)
        if statuses:
            sql += f" AND status IN ({','.join('?' * len(statuses))})"; args.extend(statuses)
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(sql + " ORDER BY refund_id", args)]

    def get_public(self, order_id):
        """Order summary without contact details, for the confirmation page."""
        with closing(self._connect()) as db:
            o = db.execute("SELECT order_id, created_at, status, delivery_id, delivery_fee, subtotal, total "
                           "FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            if not o:
                return None
            lines = db.execute("SELECT item_id, price_zar FROM order_items WHERE order_id = ? ORDER BY item_id",
                               (order_id,)).fetchall()
        out = dict(o)
        out["refunded"] = sum(r["amount_cents"] for r in self.refunds(order_id, ("complete",))) / 100
        out["refund_in_progress"] = bool(self.refunds(order_id, ("requested", "approved", "pending")))
        out["lines"] = [{**dict(l), "title": self.store.items.get(l["item_id"], {}).get("title", l["item_id"])} for l in lines]
        return out
