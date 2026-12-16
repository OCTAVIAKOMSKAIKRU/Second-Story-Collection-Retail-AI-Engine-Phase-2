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
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone

from store.privacy import scrub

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
-- Getting a paid order to the shopper. One row per order. Checkout collects no delivery address: it is
-- arranged with the shopper directly (address_arranged says how) and never stored here.
CREATE TABLE IF NOT EXISTS fulfilments (
    order_id         TEXT PRIMARY KEY REFERENCES orders(order_id),
    delivery_id      TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('dispatched','delivered','failed')),
    address_arranged TEXT NOT NULL CHECK (address_arranged IN ('whatsapp','phone','email','in_person','collection')),
    courier_ref      TEXT,
    promised_days    INTEGER,
    dispatched_at    TEXT NOT NULL,
    dispatched_by    TEXT NOT NULL,
    delivered_at     TEXT,
    closed_by        TEXT,
    note             TEXT,
    updated_at       TEXT NOT NULL
);
-- A piece coming back. Statuses: requested -> received -> restocked | written_off;  requested -> rejected.
-- Restocking (one named person) puts the piece back on sale by releasing its reservation.
CREATE TABLE IF NOT EXISTS returns (
    return_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     TEXT NOT NULL,
    item_id      TEXT NOT NULL,
    reason       TEXT NOT NULL CHECK (reason IN ('damaged_in_transit','not_as_described','faulty','changed_mind','other')),
    note         TEXT,
    status       TEXT NOT NULL CHECK (status IN ('requested','received','restocked','written_off','rejected')),
    requested_by TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    received_by  TEXT,
    received_at  TEXT,
    decided_by   TEXT,
    decided_at   TEXT,
    updated_at   TEXT NOT NULL,
    FOREIGN KEY (order_id, item_id) REFERENCES order_items(order_id, item_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_return_per_sold_item ON returns(order_id, item_id) WHERE status <> 'rejected';
"""
# Tables added after the first release. Opening an existing database that lacks any of them makes a backup
# copy first (see OrderBook.__init__), so adding them can always be undone by restoring that file.
ADDED_TABLES = ("refunds", "fulfilments", "returns")
ARRANGED = ("whatsapp", "phone", "email", "in_person")
RETURN_REASONS = ("damaged_in_transit", "not_as_described", "faulty", "changed_mind", "other")
RETURN_WINDOW_DAYS = 30  # the published returns policy (data/store_facts.json "returns"), counted from delivery
# Faulty or not as described is covered for 6 months (the warranty fact), not by the 30-day returns window.
WINDOW_EXEMPT = ("faulty", "not_as_described")
# A payment started this recently may still go through, so its order can't be cancelled yet.
PAYMENT_GRACE_HOURS = 2
COURIER_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{3,39}$")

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
        self.backup_path = None
        with closing(self._connect()) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "orders" in tables and not set(ADDED_TABLES) <= tables:
                # An existing shop database is about to gain tables: copy it first. If the copy fails, stop
                # here rather than change a database that has no backup.
                self.backup_path = self._backup(db, sorted(set(ADDED_TABLES) - tables))
            db.executescript(SCHEMA)

    def _backup(self, db, adding):
        folder = os.path.join(os.path.dirname(os.path.abspath(self.db_path)), "backups")
        os.makedirs(folder, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        stem = os.path.splitext(os.path.basename(self.db_path))[0]
        path = os.path.join(folder, f"{stem}-{stamp}-before-{'-'.join(adding)}.db")
        with closing(sqlite3.connect(path)) as copy:
            db.backup(copy)  # SQLite's online backup: a consistent copy even while the shop is running
        # It holds customer contact details. On Linux and macOS this makes it owner-only; Windows ignores the
        # mode, and the file is protected by the folder's permissions (a user profile is private by default).
        os.chmod(path, 0o600)
        print(f"orders: backed up {self.db_path} to {path} before adding table(s) {', '.join(adding)}", file=sys.stderr)
        return path

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def reserved_ids(self):
        with closing(self._connect()) as db:
            return {r["item_id"] for r in db.execute("SELECT item_id FROM reservations")}

    def availability(self, item_id):
        """'available', 'reserved' or 'sold': the catalogue status, overridden by live reservations. A piece held
        by an order still awaiting payment is 'reserved' (it comes back if that order is cancelled); one held by a
        paid order is 'sold' (it comes back only through a return that is restocked)."""
        item = self.store.items.get(item_id)
        if item is None:
            return None
        if item["status"] != "available":
            return item["status"]
        with closing(self._connect()) as db:
            held = db.execute("SELECT o.status FROM reservations r JOIN orders o ON o.order_id = r.order_id "
                              "WHERE r.item_id = ?", (item_id,)).fetchone()
        if held is None:
            return "available"
        return "reserved" if held["status"] == "awaiting_payment" else "sold"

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
        delivery = self.store.delivery_offered.get(delivery_id) if delivery_id else None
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
        if delivery_id not in self.store.delivery_offered:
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

    def orders_for_session(self, session_id, limit=3):
        """Read-only, for the assistant: this browser's own orders, newest first, with no contact details.
        Same ownership rule as the order page (is_owner): the session that placed the order."""
        if not session_id:
            return []
        with closing(self._connect()) as db:
            rows = db.execute("SELECT o.order_id, o.status, f.status AS fulfilment FROM orders o "
                              "LEFT JOIN fulfilments f ON f.order_id = o.order_id WHERE o.session_id = ? "
                              "ORDER BY o.created_at DESC, o.order_id LIMIT ?", (session_id, int(limit))).fetchall()
        return [dict(r) for r in rows]

    def _order_exists(self, order_id):
        with closing(self._connect()) as db:
            return db.execute("SELECT 1 FROM orders WHERE order_id = ?", (order_id,)).fetchone() is not None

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

    def last_payment_status(self, order_id):
        """'pending', 'paid' or 'failed' for the most recent payment attempt on an order, or None."""
        with closing(self._connect()) as db:
            r = db.execute("SELECT status FROM payments WHERE order_id = ? ORDER BY payment_id DESC LIMIT 1",
                           (order_id,)).fetchone()
        return r["status"] if r else None

    def cancel_unpaid(self, order_id, by):
        """Cancel an order still awaiting payment and put its pieces back on sale. Refused while a payment was
        started in the last PAYMENT_GRACE_HOURS (the shopper may be paying now). A payment that lands after the
        cancel is not applied: settle() reports it as a conflict and the shop raises a payment_conflict alert."""
        by = self._who(by, "by")
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=PAYMENT_GRACE_HOURS)).isoformat(timespec="seconds")
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                o = db.execute("SELECT status FROM orders WHERE order_id = ?", (order_id,)).fetchone()
                if not o:
                    raise OrderError(f"No order {order_id}.", "order")
                if o["status"] != "awaiting_payment":
                    raise OrderError(f"Order {order_id} is {o['status']}; only unpaid orders can be cancelled "
                                     "(a paid one is refunded: scripts/refund.py).", "order")
                if db.execute("SELECT 1 FROM payments WHERE order_id = ? AND status = 'pending' AND created_at >= ?",
                              (order_id, cutoff.replace("+00:00", "Z"))).fetchone():
                    raise OrderError(f"A payment on {order_id} started less than {PAYMENT_GRACE_HOURS} hours ago and "
                                     "may still go through. Try again later.", "order")
                released = [r["item_id"] for r in db.execute("SELECT item_id FROM reservations WHERE order_id = ?",
                                                             (order_id,))]
                db.execute("DELETE FROM reservations WHERE order_id = ?", (order_id,))
                db.execute("UPDATE orders SET status = 'cancelled' WHERE order_id = ?", (order_id,))
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
        return released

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
        if not self._order_exists(order_id):
            raise OrderError(f"No order {order_id}.", "order")
        if not self.paid_payment(order_id):
            raise OrderError("This order has no confirmed payment to refund.", "order")
        if not isinstance(amount_cents, int) or amount_cents <= 0:
            raise OrderError("Nothing is left to refund on this order." if self.refundable_cents(order_id) <= 0
                             else "The refund amount must be more than R0.", "amount")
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

    # ---- fulfilment -----------------------------------------------------------------------------
    # dispatched -> delivered | failed. A Woodstock collection (retired 2026-12-16; older orders only) is recorded
    # straight as delivered. Cape Town hand delivery goes dispatched -> delivered like the couriers.
    # Names are who did it (like refunds); notes are short and must not hold an address.

    @staticmethod
    def _who(name, field):
        name = " ".join(str(name or "").split())[:60]
        if not name:
            raise OrderError("Say who is doing this (--by).", field)
        return name

    @staticmethod
    def _note(note):
        note = scrub(" ".join(str(note or "").split()))[:200]
        return note or None

    def promised_days(self, delivery_id):
        """The upper end of a delivery option's ETA in days ('7-9 days' -> 9), or None if it promises none."""
        eta = str(self.store.delivery.get(delivery_id, {}).get("eta", ""))
        m = re.search(r"(\d+)\s*(?:-|–|to)\s*(\d+)\s*days?", eta) or re.search(r"(\d+)\s*days?", eta)
        return int(m.groups()[-1]) if m else None

    def _paid_order(self, db, order_id):
        o = db.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if not o:
            raise OrderError(f"No order {order_id}.", "order")
        if not db.execute("SELECT 1 FROM payments WHERE order_id = ? AND status = 'paid'", (order_id,)).fetchone():
            raise OrderError(f"Order {order_id} has no confirmed payment; don't send it yet.", "order")
        return o

    def dispatch(self, order_id, by, address_arranged, courier_ref=None, note=None, collected=False):
        """Record that a paid order left (or, with collected=True, was collected in Woodstock)."""
        by = self._who(by, "by")
        courier_ref = (courier_ref or "").strip() or None
        if courier_ref and not COURIER_REF.match(courier_ref):
            raise OrderError("A tracking reference is 4-40 letters, digits or dashes.", "courier_ref")
        now = _now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                o = self._paid_order(db, order_id)
                is_collection = o["delivery_id"] == "woodstock"
                if collected != is_collection:
                    raise OrderError("This order is a Woodstock collection: record it with 'collected'." if is_collection
                                     else f"This order goes by {o['delivery_id']}, not collection: use 'dispatch'.",
                                     "delivery")
                arranged = "collection" if collected else address_arranged
                if not collected and arranged not in ARRANGED:
                    raise OrderError(f"Say how the address was arranged: one of {', '.join(ARRANGED)}.", "address")
                if db.execute("SELECT 1 FROM fulfilments WHERE order_id = ?", (order_id,)).fetchone():
                    raise OrderError(f"Order {order_id} is already recorded as sent.", "order")
                db.execute("INSERT INTO fulfilments (order_id, delivery_id, status, address_arranged, courier_ref, "
                           "promised_days, dispatched_at, dispatched_by, delivered_at, closed_by, note, updated_at) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                           (order_id, o["delivery_id"], "delivered" if collected else "dispatched", arranged,
                            courier_ref, None if collected else self.promised_days(o["delivery_id"]), now, by,
                            now if collected else None, by if collected else None, self._note(note), now))
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
        return self.fulfilment(order_id)

    def close_fulfilment(self, order_id, status, by, note=None):
        """dispatched -> delivered, or -> failed (lost, or sent back to us; a note is required)."""
        if status not in ("delivered", "failed"):
            raise ValueError(status)
        by, note = self._who(by, "by"), self._note(note)
        if status == "failed" and not note:
            raise OrderError("Say what happened (--note), e.g. 'returned to sender, not collected'.", "note")
        now = _now()
        with closing(self._connect()) as db:
            cur = db.execute("UPDATE fulfilments SET status = ?, delivered_at = ?, closed_by = ?, "
                             "note = COALESCE(?, note), updated_at = ? WHERE order_id = ? AND status = 'dispatched'",
                             (status, now if status == "delivered" else None, by, note, now, order_id))
        if cur.rowcount != 1:
            if not self._order_exists(order_id):
                raise OrderError(f"No order {order_id}.", "order")
            f = self.fulfilment(order_id)
            raise OrderError(f"Order {order_id} is {f['status'] if f else 'not sent yet'}, not on its way.", "order")
        return self.fulfilment(order_id)

    def fulfilment(self, order_id):
        with closing(self._connect()) as db:
            f = db.execute("SELECT * FROM fulfilments WHERE order_id = ?", (order_id,)).fetchone()
        return dict(f) if f else None

    def fulfilments(self, statuses=None):
        sql, args = "SELECT * FROM fulfilments", []
        if statuses:
            sql += f" WHERE status IN ({','.join('?' * len(statuses))})"; args.extend(statuses)
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(sql + " ORDER BY dispatched_at", args)]

    def paid_orders_not_dispatched(self, older_than_hours=48):
        """Read-only, for alerts: orders paid that long ago with nothing sent, leaving out fully refunded ones."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=older_than_hours)).isoformat(timespec="seconds")
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(
                "SELECT p.order_id, p.updated_at AS paid_at, o.delivery_id FROM payments p "
                "JOIN orders o ON o.order_id = p.order_id "
                "LEFT JOIN fulfilments f ON f.order_id = p.order_id "
                "WHERE p.status = 'paid' AND f.order_id IS NULL AND p.updated_at <= ? "
                "AND p.amount_cents > (SELECT COALESCE(SUM(r.amount_cents), 0) FROM refunds r "
                "                      WHERE r.payment_id = p.payment_id AND r.status = 'complete') "
                "ORDER BY p.updated_at", (cutoff.replace("+00:00", "Z"),))]

    # ---- returns ---------------------------------------------------------------------------------
    # A return is about the piece; any money back is a separate refund (scripts/refund.py, two people).

    def open_return(self, order_id, item_id, reason, by, note=None, late_reason=None):
        """More than RETURN_WINDOW_DAYS after delivery, a return needs late_reason, kept in the note: the shop
        can make a goodwill exception, but it is a recorded decision. Before delivery the window hasn't started."""
        by, note = self._who(by, "by"), self._note(note)
        if reason not in RETURN_REASONS:
            raise OrderError(f"The reason is one of {', '.join(RETURN_REASONS)}.", "reason")
        f = self.fulfilment(order_id)
        if f and f["delivered_at"] and reason not in WINDOW_EXEMPT:
            days = (datetime.now(timezone.utc) - datetime.fromisoformat(f["delivered_at"].replace("Z", "+00:00"))).days
            if days > RETURN_WINDOW_DAYS:
                late = self._note(late_reason)
                if not late:
                    raise OrderError(f"{order_id} was delivered {days} days ago; returns are accepted within "
                                     f"{RETURN_WINDOW_DAYS} days. Give a reason to accept it late.", "late_reason")
                note = self._note(f"LATE ({days} days): {late}" + (f" | {note}" if note else ""))
        now = _now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                self._paid_order(db, order_id)
                if not db.execute("SELECT 1 FROM order_items WHERE order_id = ? AND item_id = ?",
                                  (order_id, item_id)).fetchone():
                    raise OrderError(f"{item_id} isn't part of order {order_id}.", "item")
                if db.execute("SELECT 1 FROM returns WHERE order_id = ? AND item_id = ? AND status <> 'rejected'",
                              (order_id, item_id)).fetchone():
                    raise OrderError(f"{item_id} on {order_id} already has a return.", "item")
                cur = db.execute("INSERT INTO returns (order_id, item_id, reason, note, status, requested_by, "
                                 "requested_at, updated_at) VALUES (?,?,?,?, 'requested', ?,?,?)",
                                 (order_id, item_id, reason, note, by, now, now))
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
        return self.get_return(cur.lastrowid)

    def _move_return(self, return_id, from_status, to_status, who_column, at_column, by):
        r = self.get_return(return_id)
        if not r:
            raise OrderError("No such return.", "return")
        now = _now()
        with closing(self._connect()) as db:
            cur = db.execute(f"UPDATE returns SET status = ?, {who_column} = ?, {at_column} = ?, updated_at = ? "
                             "WHERE return_id = ? AND status = ?", (to_status, by, now, now, return_id, from_status))
        if cur.rowcount != 1:
            raise OrderError(f"Return {return_id} is {r['status']}, not {from_status}.", "return")
        return self.get_return(return_id)

    def receive_return(self, return_id, by):
        return self._move_return(return_id, "requested", "received", "received_by", "received_at",
                                 self._who(by, "by"))

    def reject_return(self, return_id, by):
        return self._move_return(return_id, "requested", "rejected", "decided_by", "decided_at",
                                 self._who(by, "by"))

    def decide_return(self, return_id, decision, by):
        """For a received piece: 'restocked' puts it back on sale (its reservation is released in the same
        transaction), 'written_off' keeps it off sale for good. One named person decides; it is recorded."""
        if decision not in ("restocked", "written_off"):
            raise ValueError(decision)
        by = self._who(by, "by")
        now = _now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                r = db.execute("SELECT * FROM returns WHERE return_id = ?", (return_id,)).fetchone()
                if not r:
                    raise OrderError("No such return.", "return")
                if r["status"] != "received":
                    raise OrderError(f"Return {return_id} is {r['status']}: only a piece we have received can be "
                                     "restocked or written off.", "return")
                db.execute("UPDATE returns SET status = ?, decided_by = ?, decided_at = ?, updated_at = ? "
                           "WHERE return_id = ?", (decision, by, now, now, return_id))
                if decision == "restocked":
                    # The order keeps its line (the sale happened); only the live hold on the piece goes.
                    db.execute("DELETE FROM reservations WHERE item_id = ? AND order_id = ?",
                               (r["item_id"], r["order_id"]))
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
        return self.get_return(return_id)

    def get_return(self, return_id):
        with closing(self._connect()) as db:
            r = db.execute("SELECT * FROM returns WHERE return_id = ?", (return_id,)).fetchone()
        return dict(r) if r else None

    def returns(self, order_id=None, statuses=None):
        sql, args = "SELECT * FROM returns WHERE 1 = 1", []
        if order_id:
            sql += " AND order_id = ?"; args.append(order_id)
        if statuses:
            sql += f" AND status IN ({','.join('?' * len(statuses))})"; args.extend(statuses)
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(sql + " ORDER BY return_id", args)]

    def returns_needing_attention(self, not_arrived_days=7):
        """Read-only, for alerts: pieces received but not decided, and pieces expected back that haven't come."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=not_arrived_days)).isoformat(timespec="seconds")
        with closing(self._connect()) as db:
            undecided = [dict(r) for r in db.execute(
                "SELECT return_id, order_id, item_id, received_at FROM returns WHERE status = 'received' "
                "ORDER BY received_at")]
            not_arrived = [dict(r) for r in db.execute(
                "SELECT return_id, order_id, item_id, requested_at FROM returns WHERE status = 'requested' "
                "AND requested_at < ? ORDER BY requested_at", (cutoff.replace("+00:00", "Z"),))]
        return undecided, not_arrived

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
