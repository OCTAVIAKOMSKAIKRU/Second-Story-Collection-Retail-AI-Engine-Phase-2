"""Orders, in SQLite (the standard library), with one rule above all: a one-of-a-kind item can
only be sold once.

- Prices and delivery fees come from the catalogue and store facts on the server, never from the browser.
- An order and its item reservations are written in one transaction; a UNIQUE key on the
  reserved item makes a double sale impossible even if two people check out at the same moment.
- Payment is NOT connected. Orders are stored as 'awaiting_payment', and the shop says so.
- Contact details are kept here only because they are needed to fulfil the order (POPIA purpose),
  with the consent time recorded. They never go into the event log.
"""
import os
import re
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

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
        out["lines"] = [{**dict(l), "title": self.store.items.get(l["item_id"], {}).get("title", l["item_id"])} for l in lines]
        return out
