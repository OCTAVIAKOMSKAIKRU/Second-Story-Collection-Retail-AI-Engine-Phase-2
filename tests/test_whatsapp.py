"""WhatsApp as part of the journey: click-to-chat links with the context already typed.

The number below is synthetic (an 082 000 test-style number), not the shop's.
"""
from urllib.parse import parse_qs, urlparse

import pytest

from app import create_app
from store.catalog import check_facts, load_store
from store.knowledge import Assistant
from store.whatsapp import wa_digits, wa_link

TEST_NUMBER = "082 000 0000"
TEST_DIGITS = "27820000000"


def prefilled(url):
    return parse_qs(urlparse(url).query)["text"][0]


@pytest.mark.parametrize("raw, digits", [
    ("064 839 7937", "27648397937"), ("+27 64 839 7937", "27648397937"), ("27648397937", "27648397937"),
    ("0648397937", "27648397937"), ("", None), (None, None), ("12345", None), ("+44 20 7946 0000", None),
    ("0048397937", None),  # 0 then 0: not a real SA number, refused rather than guessed
])
def test_number_is_normalised_or_refused(raw, digits):
    assert wa_digits(raw) == digits


def test_link_encodes_the_message():
    url = wa_link(TEST_DIGITS, "Order SS-1 & a question?")
    assert url.startswith("https://wa.me/27820000000?text=")
    assert prefilled(url) == "Order SS-1 & a question?"
    assert wa_link(None, "x") is None and wa_link(TEST_DIGITS) == "https://wa.me/27820000000"


def test_store_facts_gate_refuses_a_bad_number():
    facts = load_store().facts
    assert check_facts(facts) == []
    assert any("whatsapp" in p for p in check_facts({**facts, "contact": {"whatsapp": "12345"}}))


def test_handoff_carries_the_question_and_piece():
    bot = Assistant(load_store(), TEST_NUMBER)
    r = bot.answer("do you sell car tyres", "03_Product", "SSC-0005")
    assert r["handoff"] and r["whatsapp"].startswith("https://wa.me/27820000000?text=")
    text = prefilled(r["whatsapp"])
    assert "do you sell car tyres" in text and "SSC-0005" in text
    assert bot.answer("What grade is it?", "03_Product", "SSC-0005")["whatsapp"] is None  # only on handoff
    assert Assistant(load_store(), "").answer("do you sell car tyres")["whatsapp"] is None


@pytest.fixture
def wa_app(tmp_path, notifier):
    app = create_app(store_db=str(tmp_path / "store.db"), events_dir=str(tmp_path / "events"),
                     whatsapp_number=TEST_NUMBER, payment_providers={}, alert_notifier=notifier)
    app.config.update(TESTING=True, TMP=tmp_path)
    return app


def test_journey_touchpoints_link_with_context(wa_app):
    c = wa_app.test_client()
    item = c.get("/item/SSC-0005").get_data(as_text=True)
    assert 'data-wa="product"' in item and "wa.me/27820000000?text=" in item and "SSC-0005" in item
    assert 'data-wa="assistant"' in item and 'data-wa="footer"' in item
    assert 'data-wa="checkout"' in c.get("/checkout").get_data(as_text=True)
    # /chat hands the link back too
    assert c.post("/chat", json={"message": "do you sell car tyres"}).get_json()["whatsapp"].startswith("https://wa.me/")


@pytest.mark.parametrize("delivery, expect", [("paxi", "nearest PAXI point"), ("cpt_drop", "pick a delivery day"),
                                              ("courier_guy", "street address")])
def test_order_page_offers_the_next_step(wa_app, customer, delivery, expect):
    c = wa_app.test_client()
    c.get("/")
    r = c.post("/api/orders", json={"items": ["SSC-0001"], "delivery_id": delivery, **customer})
    oid = r.get_json()["order_id"]
    page = c.get(f"/order/{oid}").get_data(as_text=True)
    assert "data-next-step" in page and expect in page and oid in page
    # Someone else with the link sees the order status but no prompt to send details.
    assert "data-next-step" not in wa_app.test_client().get(f"/order/{oid}").get_data(as_text=True)


def test_whatsapp_off_means_no_links(client):
    for path in ("/", "/item/SSC-0005", "/checkout"):
        assert "wa.me" not in client.get(path).get_data(as_text=True)


def test_whatsapp_click_is_counted_by_touchpoint_only(app, client):
    from tests.test_app_and_pipeline import read_events
    ok = client.post("/api/events", json={"event_type": "whatsapp_opened", "frame": "03_Product",
                                          "item_id": "SSC-0005", "reason": "product"})
    junk = client.post("/api/events", json={"event_type": "whatsapp_opened", "frame": "01_Home",
                                            "reason": "call 082 123 4567"})
    assert ok.status_code == junk.status_code == 200
    opened = [e for e in read_events(app) if e["event_type"] == "whatsapp_opened"]
    assert [e.get("reason") for e in opened] == ["product", None]  # free text never reaches the log
