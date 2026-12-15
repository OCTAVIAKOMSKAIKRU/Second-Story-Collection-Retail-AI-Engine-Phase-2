"""The assistant answers live-data questions (stock, price filters, the shopper's own order) from the shop's
own records, and never answers about the wrong piece. All data here is the synthetic demo catalogue."""
from dataclasses import replace

import pytest

from store.catalog import load_store
from store.knowledge import Assistant


@pytest.fixture(scope="module")
def store():
    return load_store()


@pytest.fixture(scope="module")
def bot(store):
    return Assistant(store, whatsapp_number="")


def with_status(store, **statuses):
    """An assistant whose live availability says what the test needs, e.g. SSC_0005="reserved"."""
    live = {k.replace("_", "-"): v for k, v in statuses.items()}
    return Assistant(store, "", availability=lambda i: live.get(i, "available"))


# ---- stock ----------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["is this in stock?", "is it still available?", "do you still have it",
                                      "has it been sold?", "can I still buy it"])
def test_stock_question_on_product_page_checks_that_item(bot, question):
    r = bot.answer(question, frame="03_Product", product_id="SSC-0005")
    assert r["handoff"] is False
    assert r["sources"] == ["live:availability:SSC-0005", "item:SSC-0005"]
    assert "Samsung Microwave" in r["reply"] and "available" in r["reply"]


@pytest.mark.parametrize("status, words", [("reserved", "reserved"), ("sold", "has been sold")])
def test_stock_answer_follows_live_status_not_the_catalogue_file(store, status, words):
    r = with_status(store, SSC_0005=status).answer("is this in stock?", product_id="SSC-0005")
    assert words in r["reply"] and "available right now" not in r["reply"]


def test_stock_question_naming_another_piece_answers_about_that_piece(bot):
    r = bot.answer("is the chair available?", frame="03_Product", product_id="SSC-0005")
    assert r["sources"][0] == "live:availability:SSC-0001"


def test_stock_question_without_a_piece_asks_which_one(bot):
    r = bot.answer("do you have this in stock")
    assert r["handoff"] is False and r["sources"] == ["live:availability"] and "which piece" in r["reply"]


@pytest.mark.parametrize("question, source", [
    ("what payment methods are available", "fact:payment"),
    ("which delivery options are available", "fact:delivery"),
    ("is collection available", "fact:collection"),
    ("is the warranty available on this", "fact:warranty"),
])
def test_available_in_a_policy_question_is_not_a_stock_question(bot, question, source):
    r = bot.answer(question, frame="03_Product", product_id="SSC-0005")
    assert r["sources"] == [source]


# ---- the page's own item ----------------------------------------------------------------------

def test_size_and_price_come_from_the_page_item(bot):
    size = bot.answer("what size is it?", product_id="SSC-0004")
    assert size["reply"] == "The Wool Overcoat, Charcoal is listed as Size L." and size["sources"] == ["item:SSC-0004"]
    price = bot.answer("how much is it?", product_id="SSC-0004")
    assert "R540" in price["reply"]


def test_missing_size_is_not_guessed(store):
    items = dict(store.items)
    items["SSC-0011"] = {k: v for k, v in items["SSC-0011"].items() if k != "dimensions"}  # a listing with no size
    r = Assistant(replace(store, items=items), "").answer("how big is it?", product_id="SSC-0011")
    assert "doesn't give a size" in r["reply"] and "cm" not in r["reply"]


@pytest.mark.parametrize("question, product", [("does it work?", "SSC-0010"), ("is it new?", "SSC-0002")])
def test_vague_question_on_product_page_is_about_that_item(bot, question, product):
    r = bot.answer(question, frame="03_Product", product_id=product)
    assert r["sources"] == [f"item:{product}", "fact:grading"]
    assert bot.store.items[product]["condition_notes"] in r["reply"]


def test_vague_question_never_lists_a_different_piece(bot):
    r = bot.answer("is it any good for a small flat?", frame="03_Product", product_id="SSC-0006")
    assert all(s in ("item:SSC-0006", "fact:grading") for s in r["sources"])


# ---- browsing the catalogue -------------------------------------------------------------------

def test_price_ceiling_lists_only_available_pieces_at_or_below_it(store):
    bot = with_status(store, SSC_0009="reserved")  # the R180 basket is reserved
    r = bot.answer("anything under R300?")
    assert r["items"] and all(i["price_zar"] <= 300 and i["status"] == "available" for i in r["items"])
    assert "SSC-0009" not in {i["id"] for i in r["items"]}
    assert r["items"] == sorted(r["items"], key=lambda i: i["price_zar"])


def test_price_ceiling_with_nothing_below_it_says_so_and_offers_the_lowest(bot):
    r = bot.answer("anything cheaper than R50")
    assert r["reply"].startswith("Nothing available at R50 or less") and len(r["items"]) == 1


def test_category_browse_and_counts(bot, store):
    clothes = bot.answer("what clothes do you have")
    assert clothes["items"] and {i["id"] for i in clothes["items"]} <= {
        i["id"] for i in store.items.values() if i["category"] == "Clothing"}
    assert "12 pieces" in bot.answer("how many items do you have")["reply"]
    assert "clothing (4)" in bot.answer("what categories do you sell")["reply"]
    assert "R180" in bot.answer("what's the cheapest item")["reply"]


def test_a_named_piece_still_uses_retrieval(bot):
    r = bot.answer("do you have any jackets")
    assert "item:SSC-0008" in r["sources"]


def test_delivery_to_a_south_african_place_is_the_delivery_fact(bot):
    assert bot.answer("do you deliver to Joburg?")["sources"] == ["fact:delivery"]


@pytest.mark.parametrize("question", ["what are your opening hours", "can I sell my clothes to you"])
def test_questions_with_no_fact_behind_them_still_hand_off(bot, question):
    assert bot.answer(question)["handoff"] is True


def test_tool_answers_are_deterministic(bot):
    assert len({bot.answer("anything under R500")["reply"] for _ in range(5)}) == 1


# ---- end to end through /chat, with a real order ----------------------------------------------

def chat(client, message, product_id=None):
    return client.post("/chat", json={"message": message, "frame": "03_Product", "product_id": product_id}).get_json()


def test_chat_sees_a_live_reservation_and_the_shoppers_own_order(app, client, customer):
    assert "available right now" in chat(client, "is this in stock?", "SSC-0005")["reply"]
    order = client.post("/api/orders", json={"items": ["SSC-0005"], "delivery_id": "paxi", **customer}).get_json()

    r = chat(client, "is this in stock?", "SSC-0005")
    assert "reserved" in r["reply"]
    mine = chat(client, "where is my order?")
    assert order["order_id"] in mine["reply"] and "waiting for payment" in mine["reply"]
    assert mine["sources"] == ["live:orders"]  # the order id is shown to its owner, not logged as a source
    assert customer["email"] not in mine["reply"] and customer["phone"] not in mine["reply"]

    stranger = app.test_client()  # another browser: a different session
    other = chat(stranger, "where is my order?")
    assert order["order_id"] not in other["reply"] and "can't find an order" in other["reply"]
