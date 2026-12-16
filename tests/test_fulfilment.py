"""Fulfilment (dispatch, delivery, collection) and returns (receive, restock, write off). All data synthetic."""
import json
import os
import sqlite3
import stat
from datetime import datetime, timedelta, timezone

import pytest

from scripts import alerts_check, fulfil, returns as returns_cli
from store.catalog import load_store
from store.events import EventLog
from store.orders import SCHEMA, OrderBook, OrderError


def ago(**kw):
    return (datetime.now(timezone.utc) - timedelta(**kw)).isoformat(timespec="seconds").replace("+00:00", "Z")


def paid_order(orders, customer, items=("SSC-0005",), delivery="paxi", paid_at=None):
    placed = orders.place(list(items), delivery, customer["name"], customer["email"], customer["phone"], True)
    oid = placed["order_id"]
    pid = orders.add_payment(oid, "demo", f"ref-{oid}", placed["total"] * 100)
    assert orders.settle(pid, "paid") == "paid"
    if paid_at:
        with sqlite3.connect(orders.db_path) as db:
            db.execute("UPDATE payments SET updated_at = ? WHERE payment_id = ?", (paid_at, pid))
    return oid


@pytest.fixture
def orders(app):
    return app.config["ORDERS"]


# ---- schema change: additive, and only after a backup -----------------------------------------------------

def old_database(path):
    """A database as the shop left it before step 3: the original tables, no refunds/fulfilments/returns."""
    before = SCHEMA.split("-- Refunds are money out")[0]
    with sqlite3.connect(path) as db:
        db.executescript(before)
        db.execute("INSERT INTO orders VALUES ('SS-OLD001', '2026-12-01T08:00:00Z', 'paid', 'paxi', 60, 950, 1010, "
                   "'Test Shopper', 'shopper@example.com', '0821234567', '2026-12-01T08:00:00Z', NULL, 'v1')")


def tables(path):
    with sqlite3.connect(path) as db:
        return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_existing_database_is_backed_up_before_tables_are_added(tmp_path, capsys):
    db = tmp_path / "store.db"
    old_database(db)
    book = OrderBook(str(db), load_store())
    assert {"refunds", "fulfilments", "returns"} <= tables(db)
    backup = book.backup_path
    assert backup and os.path.dirname(backup) == str(tmp_path / "backups")
    assert "before-fulfilments-refunds-returns" in os.path.basename(backup)
    if os.name == "posix":                                            # Windows has no Unix modes
        assert stat.S_IMODE(os.stat(backup).st_mode) == 0o600        # it holds contact details
    assert "fulfilments" not in tables(backup)                         # the copy is the database as it was
    with sqlite3.connect(backup) as copy, sqlite3.connect(db) as live:
        q = "SELECT * FROM orders"
        assert copy.execute(q).fetchall() == live.execute(q).fetchall() and len(live.execute(q).fetchall()) == 1
    assert "backed up" in capsys.readouterr().err
    assert OrderBook(str(db), load_store()).backup_path is None       # once only
    assert len(os.listdir(tmp_path / "backups")) == 1


def test_new_database_needs_no_backup(tmp_path):
    book = OrderBook(str(tmp_path / "store.db"), load_store())
    assert book.backup_path is None and not (tmp_path / "backups").exists()


def test_no_backup_means_no_schema_change(tmp_path):
    db = tmp_path / "store.db"
    old_database(db)
    (tmp_path / "backups").write_text("a file where the backups folder should be")
    with pytest.raises(OSError):
        OrderBook(str(db), load_store())
    assert "fulfilments" not in tables(db)


# ---- fulfilment -------------------------------------------------------------------------------------------

def test_dispatch_and_deliver_a_paid_order(orders, customer):
    oid = paid_order(orders, customer)
    f = orders.dispatch(oid, "Kamo", "whatsapp", "PX12345678", note="call 082 123 4567 first")
    assert (f["status"], f["delivery_id"], f["promised_days"], f["courier_ref"]) == ("dispatched", "paxi", 9, "PX12345678")
    assert "082" not in f["note"]                                       # notes are scrubbed of phone numbers
    f = orders.close_fulfilment(oid, "delivered", "Kamo")
    assert f["status"] == "delivered" and f["delivered_at"] and f["closed_by"] == "Kamo"
    with pytest.raises(OrderError, match="not on its way"):
        orders.close_fulfilment(oid, "failed", "Kamo", "lost")
    assert orders.get_public(oid)["status"] == "paid"                  # order status is untouched


def test_promised_days_come_from_the_delivery_eta(orders):
    assert [orders.promised_days(d) for d in ("paxi", "postnet", "courier_guy", "woodstock", "nope")] == \
        [9, 3, None, None, None]


def test_dispatch_refusals(orders, customer):
    unpaid = orders.place(["SSC-0003"], "paxi", customer["name"], customer["email"], customer["phone"], True)["order_id"]
    with pytest.raises(OrderError, match="no confirmed payment"):
        orders.dispatch(unpaid, "Kamo", "whatsapp")
    oid = paid_order(orders, customer)
    with pytest.raises(OrderError, match="how the address"):
        orders.dispatch(oid, "Kamo", "carrier pigeon")
    with pytest.raises(OrderError, match="tracking reference"):
        orders.dispatch(oid, "Kamo", "phone", "12 Long Street, Cape Town")   # free text is not a reference
    with pytest.raises(OrderError, match="who"):
        orders.dispatch(oid, "  ", "phone")
    with pytest.raises(OrderError, match="use 'dispatch'"):
        orders.dispatch(oid, "Kamo", None, collected=True)
    orders.dispatch(oid, "Kamo", "phone")
    with pytest.raises(OrderError, match="already"):
        orders.dispatch(oid, "Kamo", "phone")
    assert orders.fulfilment(unpaid) is None


def test_woodstock_collection_is_recorded_as_collected(orders, customer):
    # Woodstock collection is retired (2026-12-16) but orders placed with it must still be closed properly.
    oid = paid_order(orders, customer, delivery="cpt_drop")
    with sqlite3.connect(orders.db_path) as db:
        db.execute("UPDATE orders SET delivery_id = 'woodstock' WHERE order_id = ?", (oid,))
    with pytest.raises(OrderError, match="collected"):
        orders.dispatch(oid, "Kamo", "whatsapp")
    f = orders.dispatch(oid, "Thabang", None, collected=True)
    assert (f["status"], f["address_arranged"], f["promised_days"]) == ("delivered", "collection", None)


def test_cape_town_hand_delivery_is_sent_then_delivered_within_its_promise(orders, customer):
    oid = paid_order(orders, customer, delivery="cpt_drop")
    with pytest.raises(OrderError, match="use 'dispatch'"):
        orders.dispatch(oid, "Kamo", None, collected=True)
    f = orders.dispatch(oid, "Kamo", "whatsapp")
    assert (f["status"], f["promised_days"]) == ("dispatched", 7)


def test_a_retired_option_cant_be_chosen_for_a_new_order(orders, customer):
    with pytest.raises(OrderError, match="delivery option"):
        orders.place(["SSC-0005"], "woodstock", customer["name"], customer["email"], customer["phone"], True)
    assert orders.quote(["SSC-0005"], "woodstock")["delivery_id"] is None


def test_failed_delivery_needs_a_note(orders, customer):
    oid = paid_order(orders, customer)
    orders.dispatch(oid, "Kamo", "email")
    with pytest.raises(OrderError, match="what happened"):
        orders.close_fulfilment(oid, "failed", "Kamo")
    assert orders.close_fulfilment(oid, "failed", "Kamo", "returned to sender")["status"] == "failed"


def test_orders_not_dispatched_skips_new_sent_and_refunded_ones(orders, customer):
    late = paid_order(orders, customer, ["SSC-0005"], paid_at=ago(hours=60))
    fresh = paid_order(orders, customer, ["SSC-0003"], paid_at=ago(hours=2))
    sent = paid_order(orders, customer, ["SSC-0010"], paid_at=ago(hours=60))
    refunded = paid_order(orders, customer, ["SSC-0002"], paid_at=ago(hours=60))
    orders.dispatch(sent, "Kamo", "phone")
    rid = orders.request_refund(refunded, orders.refundable_cents(refunded), "synthetic: cancelled", "staff-a")
    orders.approve_refund(rid, "staff-b")
    orders.record_refund(rid, "complete", "R-1")
    assert [o["order_id"] for o in orders.paid_orders_not_dispatched()] == [late]
    assert {o["order_id"] for o in orders.paid_orders_not_dispatched(older_than_hours=0)} == {late, fresh}


# ---- returns ----------------------------------------------------------------------------------------------

def test_restock_puts_the_piece_back_on_sale(orders, customer):
    oid = paid_order(orders, customer, ["SSC-0005", "SSC-0010"])
    assert orders.availability("SSC-0005") == "sold"                   # paid: sold, not "payment pending"
    r = orders.open_return(oid, "SSC-0005", "changed_mind", "Kamo")
    with pytest.raises(OrderError, match="only a piece we have received"):
        orders.decide_return(r["return_id"], "restocked", "Thabang")
    orders.receive_return(r["return_id"], "Kamo")
    r = orders.decide_return(r["return_id"], "restocked", "Thabang")
    assert (r["status"], r["decided_by"]) == ("restocked", "Thabang")
    assert orders.availability("SSC-0005") == "available"
    assert orders.availability("SSC-0010") == "sold"                   # the rest of the order is still sold
    assert [line["item_id"] for line in orders.get_public(oid)["lines"]] == ["SSC-0005", "SSC-0010"]  # sale kept
    again = orders.place(["SSC-0005"], "paxi", customer["name"], customer["email"], customer["phone"], True)
    assert again["order_id"] != oid
    with pytest.raises(OrderError, match="is restocked"):
        orders.decide_return(r["return_id"], "written_off", "Thabang")


def test_write_off_keeps_the_piece_off_sale(orders, customer):
    oid = paid_order(orders, customer)
    r = orders.open_return(oid, "SSC-0005", "damaged_in_transit", "Kamo", "glass plate cracked")
    orders.receive_return(r["return_id"], "Kamo")
    assert orders.decide_return(r["return_id"], "written_off", "Thabang")["status"] == "written_off"
    assert orders.availability("SSC-0005") == "sold"


def test_return_refusals(orders, customer):
    oid = paid_order(orders, customer)
    unpaid = orders.place(["SSC-0003"], "paxi", customer["name"], customer["email"], customer["phone"], True)["order_id"]
    with pytest.raises(OrderError, match="no confirmed payment"):
        orders.open_return(unpaid, "SSC-0003", "faulty", "Kamo")
    with pytest.raises(OrderError, match="isn't part of"):
        orders.open_return(oid, "SSC-0003", "faulty", "Kamo")
    with pytest.raises(OrderError, match="reason"):
        orders.open_return(oid, "SSC-0005", "didn't like it", "Kamo")
    r = orders.open_return(oid, "SSC-0005", "faulty", "Kamo")
    with pytest.raises(OrderError, match="already has a return"):
        orders.open_return(oid, "SSC-0005", "faulty", "Kamo")
    orders.reject_return(r["return_id"], "Thabang")
    assert orders.open_return(oid, "SSC-0005", "faulty", "Kamo")["status"] == "requested"  # rejected: may reopen


def test_returns_window_is_30_days_from_delivery(orders, customer, capsys):
    oid = paid_order(orders, customer, ["SSC-0005", "SSC-0010", "SSC-0003", "SSC-0001"])
    orders.open_return(oid, "SSC-0003", "damaged_in_transit", "Kamo")     # not delivered yet: window not started
    fulfil.main(["dispatch", oid, "--by", "Kamo", "--arranged", "whatsapp"], book=orders, events=None)
    fulfil.main(["delivered", oid, "--by", "Kamo"], book=orders, events=None)
    assert orders.open_return(oid, "SSC-0001", "changed_mind", "Kamo")["note"] is None   # inside the window
    with sqlite3.connect(orders.db_path) as db:
        db.execute("UPDATE fulfilments SET delivered_at = ? WHERE order_id = ?", (ago(days=31), oid))
    with pytest.raises(OrderError, match="within 30 days"):
        orders.open_return(oid, "SSC-0005", "changed_mind", "Kamo")
    assert returns_cli.main(["open", oid, "SSC-0005", "--by", "Kamo", "--reason", "changed_mind"],
                            book=orders, events=None) == 1
    assert "within 30 days" in capsys.readouterr().err
    late = orders.open_return(oid, "SSC-0005", "changed_mind", "Kamo", note="box kept", late_reason="travelling")
    assert late["note"] == "LATE (31 days): travelling | box kept"
    assert orders.open_return(oid, "SSC-0010", "faulty", "Kamo")["status"] == "requested"  # 6 months, not 30 days


def test_returns_needing_attention(orders, customer):
    oid = paid_order(orders, customer, ["SSC-0005", "SSC-0010", "SSC-0003"])
    back = orders.open_return(oid, "SSC-0005", "faulty", "Kamo")
    orders.receive_return(back["return_id"], "Kamo")
    lost = orders.open_return(oid, "SSC-0010", "faulty", "Kamo")
    orders.open_return(oid, "SSC-0003", "faulty", "Kamo")             # just opened: not chased yet
    with sqlite3.connect(orders.db_path) as db:
        db.execute("UPDATE returns SET requested_at = ? WHERE return_id = ?", (ago(days=8), lost["return_id"]))
    undecided, not_arrived = orders.returns_needing_attention()
    assert [r["return_id"] for r in undecided] == [back["return_id"]]
    assert [r["return_id"] for r in not_arrived] == [lost["return_id"]]


# ---- command line, events, alerts and the order page --------------------------------------------------------

def read_events(folder):
    return [json.loads(line) for p in sorted(folder.glob("*.jsonl")) for line in p.read_text().splitlines()]


def test_cli_round_trip_logs_events_without_personal_data(orders, customer, tmp_path, capsys):
    events = EventLog(str(tmp_path / "cli-events"))
    oid = paid_order(orders, customer)
    assert fulfil.main(["todo"], book=orders, events=events) == 0
    assert oid in capsys.readouterr().out
    assert fulfil.main(["dispatch", oid, "--by", "Kamo", "--arranged", "whatsapp", "--ref", "PX1234"],
                       book=orders, events=events) == 0
    assert fulfil.main(["delivered", oid, "--by", "Kamo"], book=orders, events=events) == 0
    assert returns_cli.main(["open", oid, "SSC-0005", "--by", "Kamo", "--reason", "not_as_described"],
                            book=orders, events=events) == 0
    rid = orders.returns(oid)[0]["return_id"]
    assert returns_cli.main(["received", str(rid), "--by", "Kamo"], book=orders, events=events) == 0
    assert returns_cli.main(["restock", str(rid), "--by", "Thabang"], book=orders, events=events) == 0
    out = capsys.readouterr().out
    assert "SSC-0005 is now available in the shop." in out and "refund.py request" in out
    assert fulfil.main(["dispatch", oid, "--by", "Kamo", "--arranged", "phone"], book=orders, events=events) == 1
    assert "already recorded" in capsys.readouterr().err
    logged = read_events(tmp_path / "cli-events")
    assert [(e["event_type"], e["outcome"]) for e in logged] == [
        ("fulfilment_updated", "dispatched"), ("fulfilment_updated", "delivered"),
        ("return_updated", "requested"), ("return_updated", "received"), ("return_updated", "restocked")]
    text = json.dumps(logged)
    assert customer["email"] not in text and customer["phone"] not in text and customer["name"] not in text


def test_alert_findings_for_late_orders_and_waiting_returns(orders, customer, tmp_path):
    late = paid_order(orders, customer, ["SSC-0005"], paid_at=ago(hours=60))
    other = paid_order(orders, customer, ["SSC-0010"])
    r = orders.open_return(other, "SSC-0010", "faulty", "Kamo")
    orders.receive_return(r["return_id"], "Kamo")
    found = {f["rule"]: f for f in alerts_check.findings(orders.db_path, str(tmp_path / "no-events"))}
    assert found["orders_not_dispatched"]["detail"]["order_ids"] == [late]
    assert found["returns_need_attention"]["detail"] == {"to_decide": [r["return_id"]], "not_back": []}


def test_order_page_shows_tracking_to_the_buyer_only(app, client, customer):
    r = client.post("/api/orders", json={"items": ["SSC-0005"], "delivery_id": "paxi", **customer})
    oid = r.get_json()["order_id"]
    orders = app.config["ORDERS"]
    pid = orders.add_payment(oid, "demo", "ref-page", r.get_json()["total"] * 100)
    orders.settle(pid, "paid")
    assert "data-fulfilment" not in client.get(f"/order/{oid}").get_data(as_text=True)   # nothing sent yet
    orders.dispatch(oid, "Kamo", "whatsapp", "PX99887766")
    page = client.get(f"/order/{oid}").get_data(as_text=True)
    assert "data-fulfilment" in page and "PX99887766" in page and "PAXI" in page
    stranger = app.test_client().get(f"/order/{oid}").get_data(as_text=True)
    assert "data-fulfilment" not in stranger and "PX99887766" not in stranger


# ---- unpaid orders: cancel releases the held pieces ----------------------------------------------------------

def test_cancel_unpaid_order_puts_pieces_back_on_sale(orders, customer, capsys):
    placed = orders.place(["SSC-0005"], "paxi", customer["name"], customer["email"], customer["phone"], True)
    oid = placed["order_id"]
    assert orders.availability("SSC-0005") == "reserved"
    assert fulfil.main(["unpaid"], book=orders, events=None) == 0 and oid in capsys.readouterr().out
    pid = orders.add_payment(oid, "demo", f"ref-{oid}", placed["total"] * 100)        # shopper may be paying now
    assert fulfil.main(["cancel", oid, "--by", "Thabang"], book=orders, events=None) == 1
    assert "may still go through" in capsys.readouterr().err and orders.availability("SSC-0005") == "reserved"
    with sqlite3.connect(orders.db_path) as db:
        db.execute("UPDATE payments SET created_at = ? WHERE payment_id = ?", (ago(hours=3), pid))
    assert fulfil.main(["cancel", oid, "--by", "Thabang"], book=orders, events=None) == 0
    assert "Back on sale: SSC-0005" in capsys.readouterr().out
    assert orders.availability("SSC-0005") == "available"
    assert orders.settle(pid, "paid") == "conflict"                  # a late payment is not applied to it
    with pytest.raises(OrderError, match="only unpaid orders"):
        orders.cancel_unpaid(oid, "Thabang")


def test_cancel_refuses_paid_and_unknown_orders(orders, customer):
    oid = paid_order(orders, customer)
    with pytest.raises(OrderError, match="refund"):
        orders.cancel_unpaid(oid, "Thabang")
    with pytest.raises(OrderError, match="No order SS-NOPE"):
        orders.cancel_unpaid("SS-NOPE", "Thabang")


def test_unknown_order_errors_say_no_order(orders, customer):
    with pytest.raises(OrderError, match="No order SS-NOPE"):
        orders.close_fulfilment("SS-NOPE", "delivered", "Kamo")
    with pytest.raises(OrderError, match="No order SS-NOPE"):
        orders.request_refund("SS-NOPE", 0, "changed mind, returned", "Kamo")
    placed = orders.place(["SSC-0005"], "paxi", customer["name"], customer["email"], customer["phone"], True)
    with pytest.raises(OrderError, match="no confirmed payment"):
        orders.request_refund(placed["order_id"], 0, "changed mind, returned", "Kamo")


def test_a_paid_piece_reads_sold_not_payment_pending(app, orders, customer):
    """A paid order's piece used to read 'reserved: payment is pending', on the page and in the assistant."""
    bot = app.config["ASSISTANT"]
    placed = orders.place(["SSC-0005"], "paxi", customer["name"], customer["email"], customer["phone"], True)
    assert orders.availability("SSC-0005") == "reserved"
    assert "payment is pending" in bot.answer("is this available", frame="03_Product", product_id="SSC-0005")["reply"]
    pid = orders.add_payment(placed["order_id"], "demo", "ref-sold", placed["total"] * 100)
    assert orders.settle(pid, "paid") == "paid"
    assert orders.availability("SSC-0005") == "sold"
    reply = bot.answer("is this available", frame="03_Product", product_id="SSC-0005")["reply"]
    assert "has been sold" in reply and "pending" not in reply
