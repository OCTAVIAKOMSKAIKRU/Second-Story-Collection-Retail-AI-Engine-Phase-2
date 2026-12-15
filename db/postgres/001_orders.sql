-- Second Story Collective: the shop's operational tables on PostgreSQL (16+).
-- A translation of store/orders.py SCHEMA (SQLite). Every rule that protects money or the
-- one-of-a-kind promise is kept as a database constraint, so no code path can skip it.
--
-- Differences from SQLite, on purpose:
--   * timestamps are timestamptz (SQLite keeps ISO text); the app reads them back as ISO-8601 UTC text
--   * ids are GENERATED ALWAYS AS IDENTITY (SQLite: INTEGER PRIMARY KEY AUTOINCREMENT)
--   * everything lives in schema "shop", so analytics or other apps never share its namespace
--
-- Safe to run twice (IF NOT EXISTS). Creates; never drops or alters existing data.

CREATE SCHEMA IF NOT EXISTS shop;
SET search_path = shop;

CREATE TABLE IF NOT EXISTS orders (
    order_id        text PRIMARY KEY,
    created_at      timestamptz NOT NULL,
    status          text NOT NULL CHECK (status IN ('awaiting_payment','paid','cancelled','fulfilled')),
    delivery_id     text NOT NULL,
    delivery_fee    integer NOT NULL CHECK (delivery_fee >= 0),
    subtotal        integer NOT NULL CHECK (subtotal > 0),
    total           integer NOT NULL,
    customer_name   text NOT NULL,
    customer_email  text NOT NULL,
    customer_phone  text NOT NULL,
    consent_at      timestamptz NOT NULL,
    session_id      text,
    catalog_version text NOT NULL,
    CHECK (total = subtotal + delivery_fee)
);

CREATE TABLE IF NOT EXISTS order_items (
    order_id  text NOT NULL REFERENCES orders(order_id),
    item_id   text NOT NULL,
    price_zar integer NOT NULL CHECK (price_zar > 0),
    PRIMARY KEY (order_id, item_id)
);

-- One live reservation per item: the double-sale guard. Two checkouts racing for the same piece:
-- the second INSERT waits for the first transaction, then fails with a unique violation.
CREATE TABLE IF NOT EXISTS reservations (
    item_id     text PRIMARY KEY,
    order_id    text NOT NULL REFERENCES orders(order_id),
    reserved_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    payment_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id       text NOT NULL REFERENCES orders(order_id),
    provider       text NOT NULL,
    provider_ref   text NOT NULL,
    amount_cents   integer NOT NULL CHECK (amount_cents > 0),
    status         text NOT NULL CHECK (status IN ('pending','paid','failed')),
    detail         text,
    transaction_id text,
    created_at     timestamptz NOT NULL,
    updated_at     timestamptz NOT NULL,
    UNIQUE (provider, provider_ref)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_paid_payment_per_order ON payments(order_id) WHERE status = 'paid';

CREATE TABLE IF NOT EXISTS refunds (
    refund_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id        text NOT NULL REFERENCES orders(order_id),
    payment_id      bigint NOT NULL REFERENCES payments(payment_id),
    amount_cents    integer NOT NULL CHECK (amount_cents > 0),
    reason          text NOT NULL,
    status          text NOT NULL CHECK (status IN ('requested','approved','pending','complete','failed','rejected')),
    requested_by    text NOT NULL,
    requested_at    timestamptz NOT NULL,
    approved_by     text,
    approved_at     timestamptz,
    single_approver smallint NOT NULL DEFAULT 0 CHECK (single_approver IN (0, 1)),
    provider_ref    text,
    detail          text,
    updated_at      timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS fulfilments (
    order_id         text PRIMARY KEY REFERENCES orders(order_id),
    delivery_id      text NOT NULL,
    status           text NOT NULL CHECK (status IN ('dispatched','delivered','failed')),
    address_arranged text NOT NULL CHECK (address_arranged IN ('whatsapp','phone','email','in_person','collection')),
    courier_ref      text,
    promised_days    integer,
    dispatched_at    timestamptz NOT NULL,
    dispatched_by    text NOT NULL,
    delivered_at     timestamptz,
    closed_by        text,
    note             text,
    updated_at       timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS returns (
    return_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id     text NOT NULL,
    item_id      text NOT NULL,
    reason       text NOT NULL CHECK (reason IN ('damaged_in_transit','not_as_described','faulty','changed_mind','other')),
    note         text,
    status       text NOT NULL CHECK (status IN ('requested','received','restocked','written_off','rejected')),
    requested_by text NOT NULL,
    requested_at timestamptz NOT NULL,
    received_by  text,
    received_at  timestamptz,
    decided_by   text,
    decided_at   timestamptz,
    updated_at   timestamptz NOT NULL,
    FOREIGN KEY (order_id, item_id) REFERENCES order_items(order_id, item_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_return_per_sold_item ON returns(order_id, item_id) WHERE status <> 'rejected';
