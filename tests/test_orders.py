"""A one-of-a-kind item can be sold once; prices come from the server; contact details are validated."""
import threading

import pytest

from store.catalog import load_store
from store.orders import OrderBook, OrderError


@pytest.fixture
def book(tmp_path):
    return OrderBook(str(tmp_path / "store.db"), load_store())


def place(book, items, customer, delivery="paxi"):
    return book.place(items, delivery, customer["name"], customer["email"], customer["phone"], customer["consent"], "s1")


def test_order_totals_come_from_catalogue_and_facts(book, customer):
    o = place(book, ["SSC-0001", "SSC-0002"], customer, "courier_guy")
    assert o["subtotal"] == 650 + 280 and o["delivery_fee"] == 120 and o["total"] == 1050
    saved = book.get_public(o["order_id"])
    assert saved["status"] == "awaiting_payment" and saved["total"] == 1050
    assert "customer_email" not in saved, "the public view must not expose contact details"


def test_item_cannot_be_sold_twice(book, customer):
    place(book, ["SSC-0003"], customer)
    with pytest.raises(OrderError) as e:
        place(book, ["SSC-0003", "SSC-0009"], customer)
    assert e.value.unavailable == ["SSC-0003"]
    assert book.availability("SSC-0009") == "available", "a failed order must not hold the other items"
    assert book.availability("SSC-0003") == "reserved"


def test_concurrent_checkouts_sell_once(book, customer):
    results = []

    def go():
        try:
            results.append(place(book, ["SSC-0011"], customer)["order_id"])
        except OrderError:
            results.append(None)

    threads = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(1 for r in results if r) == 1


@pytest.mark.parametrize("field, value", [("name", ""), ("email", "not-an-email"), ("phone", "12345"), ("consent", False)])
def test_customer_validation(book, customer, field, value):
    with pytest.raises(OrderError) as e:
        place(book, ["SSC-0002"], {**customer, field: value})
    assert e.value.field == field


def test_unknown_items_and_delivery_are_refused(book, customer):
    with pytest.raises(OrderError):
        place(book, ["NOT-REAL"], customer)
    with pytest.raises(OrderError):
        place(book, ["SSC-0002"], customer, delivery="drone")
    with pytest.raises(OrderError):
        place(book, [], customer)


def test_quote_ignores_unknown_ids_and_flags_reserved(book, customer):
    place(book, ["SSC-0006"], customer)
    q = book.quote(["SSC-0006", "SSC-0010", "bogus"], "woodstock")
    assert [l["item_id"] for l in q["lines"]] == ["SSC-0010"]
    assert q["unavailable"] == ["SSC-0006"] and q["delivery_fee"] == 0 and q["total"] == 260
