"""The assistant's answers must come from a retrieved record, and it must hand off rather than guess."""
import pytest

from store.catalog import load_store
from store.knowledge import Assistant, tokens


@pytest.fixture(scope="module")
def bot():
    return Assistant(load_store(), whatsapp_number="")


@pytest.mark.parametrize("question, source", [
    # The Phase 2 training patterns still land on the right answer.
    ("How long is shipping?", "fact:delivery"), ("Do you ship?", "fact:delivery"), ("PAXI", "fact:delivery"),
    ("Is there a warranty?", "fact:warranty"), ("What if it breaks?", "fact:warranty"),
    ("How do I pay?", "fact:payment"), ("Do you take EFT?", "fact:payment"),
    ("Where are you?", "fact:collection"), ("Can I collect?", "fact:collection"),
    ("Is it refurbished?", "fact:grading"), ("Can I return it?", "fact:returns"),
])
def test_policy_questions_are_grounded(bot, question, source):
    r = bot.answer(question)
    assert r["handoff"] is False
    assert r["sources"] == [source]
    assert r["reply"] == bot.facts[source.split(":")[1]]["answer"]


@pytest.mark.parametrize("question, item", [
    ("do you have a lamp", "SSC-0007"), ("do you have kettles", "SSC-0010"), ("looking for a coat", "SSC-0004"),
    ("microwave", "SSC-0005"), ("chair", "SSC-0001"),
])
def test_product_search_finds_the_item(bot, question, item):
    r = bot.answer(question)
    assert f"item:{item}" in r["sources"]
    assert any(i["id"] == item for i in r["items"])


@pytest.mark.parametrize("question", ["Do you sell car tires?", "laptop", "what is the weather", "school uniform"])
def test_off_catalogue_questions_hand_off(bot, question):
    r = bot.answer(question)
    assert r["handoff"] is True and r["sources"] == []
    assert "wa.me/YOURNUMBER" not in r["reply"]


def test_handoff_links_whatsapp_only_when_configured():
    store = load_store()
    assert "https://wa.me/27820000000" in Assistant(store, "+27 82 000 0000").answer("laptop")["reply"]
    assert "wa.me" not in Assistant(store, None).answer("laptop")["reply"]


def test_condition_question_on_product_page_uses_that_item(bot):
    r = bot.answer("Is it scratched?", frame="03_Product", product_id="SSC-0005")
    assert "Samsung Microwave" in r["reply"] and "Grade B" in r["reply"]
    assert r["sources"] == ["item:SSC-0005", "fact:grading"]


@pytest.mark.parametrize("question", [
    "does the microwave have any marks?",  # the item's own listing outranks the grading fact
    "is it damaged",                       # "damaged" must match the grading keyword "damage"
    "does it have any marks?",
])
def test_condition_words_on_product_page_answer_with_that_items_notes(bot, question):
    r = bot.answer(question, frame="03_Product", product_id="SSC-0005")
    assert r["handoff"] is False
    assert r["sources"] == ["item:SSC-0005", "fact:grading"]
    assert bot.store.items["SSC-0005"]["condition_notes"] in r["reply"]
    assert r["confidence"] > 0


def test_condition_question_about_another_item_is_not_answered_as_this_one(bot):
    r = bot.answer("does the chair have any marks?", frame="03_Product", product_id="SSC-0005")
    assert "item:SSC-0005" not in r["sources"]
    assert "item:SSC-0001" in r["sources"]


@pytest.mark.parametrize("question", ["Do you sell car tires?", "laptop", "what is the weather"])
def test_off_catalogue_questions_hand_off_on_product_page_too(bot, question):
    r = bot.answer(question, frame="03_Product", product_id="SSC-0005")
    assert r["handoff"] is True and r["sources"] == []


def test_phase2_product_meta_contract_still_works(bot):
    r = bot.answer("Is it scratched?", frame="03_Product", product_meta={"name": "Samsung Microwave", "grade": "B"})
    assert "Grade B (Good)" in r["reply"]


def test_greeting_and_empty(bot):
    assert bot.answer("Hello!")["handoff"] is False
    assert bot.answer("   ")["confidence"] == 0.0


def test_answers_are_deterministic(bot):
    runs = {bot.answer("something warm for winter")["reply"] for _ in range(5)}
    assert len(runs) == 1


def test_every_answer_carries_the_knowledge_version(bot):
    assert bot.answer("PAXI")["kb_version"].startswith("retr-v3|facts-v2|catalog-v1")


def test_stemming_is_predictable():
    assert tokens("kettles") == tokens("kettle")
    assert tokens("scratched") == ["scratch"]
    assert tokens("damaged") == tokens("damage") == tokens("damages")
    assert tokens("care") == ["care"]  # short words keep their "e", so "care" never matches "car"


@pytest.mark.parametrize("question", ["any flaws?", "is it clean?", "any stains or holes?", "condition?",
                                      "what condition is this in?", "how worn is it"])
def test_every_condition_wording_answers_with_this_pieces_own_notes(bot, question):
    for item_id in ("SSC-0001", "SSC-0004", "SSC-0005"):
        r = bot.answer(question, frame="03_Product", product_id=item_id)
        assert r["handoff"] is False, (question, item_id)
        assert bot.store.items[item_id]["condition_notes"] in r["reply"]
        assert r["sources"] == [f"item:{item_id}", "fact:grading"]


def test_is_it_new_gets_a_straight_answer(bot):
    r = bot.answer("is it new?", frame="03_Product", product_id="SSC-0006")  # a Grade A toaster
    assert r["reply"].startswith("No, it's pre-loved.") and "Grade A (Pristine)" in r["reply"]


def test_appliance_condition_answers_mention_testing_and_warranty_only_for_appliances(bot):
    assert "6-month technical warranty" in bot.answer("does it work?", frame="03_Product", product_id="SSC-0005")["reply"]
    assert "warranty" not in bot.answer("does it work?", frame="03_Product", product_id="SSC-0004")["reply"]


def test_wear_as_a_noun_is_condition_and_age_is_not(bot):
    r = bot.answer("has it got any wear", frame="03_Product", product_id="SSC-0005")
    assert r["sources"] == ["item:SSC-0005", "fact:grading"]              # was: a clothing browse
    assert bot.answer("how old is it", frame="03_Product", product_id="SSC-0005")["handoff"] is True  # age isn't listed
    styling = bot.answer("what can I wear with this", frame="03_Product", product_id="SSC-0004")
    assert "item:SSC-0004" not in styling["sources"]                     # "wear" as a verb is not condition


def test_page_condition_answers_are_not_logged_as_low_confidence(bot):
    """The events report counts answers under 0.25 as unsure; a page condition answer reads the piece's own record."""
    for q in ("any marks?", "does the microwave have any marks?", "is it damaged?"):
        r = bot.answer(q, frame="03_Product", product_id="SSC-0005")
        assert r["sources"] == ["item:SSC-0005", "fact:grading"] and r["confidence"] == 1.0, q
    assert bot.answer("how old is it", frame="03_Product", product_id="SSC-0005")["confidence"] < 0.25  # handoff stays low


def test_condition_question_naming_another_piece_answers_about_that_piece(bot):
    r = bot.answer("tell me about the condition of the bentwood chair", frame="03_Product", product_id="SSC-0004")
    assert r["sources"] == ["item:SSC-0001", "fact:grading"]
    assert bot.store.items["SSC-0001"]["condition_notes"] in r["reply"] and "Overcoat" not in r["reply"]


@pytest.mark.parametrize("question", ["can u hold it for me till month end", "keep it aside for me until friday",
                                      "do you do lay-by"])
def test_asking_us_to_hold_a_piece_goes_to_a_person(bot, question):
    """No holds policy exists yet; "month" once matched the 6-month warranty answer."""
    r = bot.answer(question, product_id="SSC-0011")
    assert r["handoff"] is True and r["sources"] == []


def test_is_it_on_hold_still_reads_live_stock(bot):
    r = bot.answer("is it on hold?", product_id="SSC-0011")
    assert r["handoff"] is False and r["sources"][0].startswith("live:availability")


@pytest.mark.parametrize("question, wrong", [("is it 2nd hand", "item:SSC-0002"),
                                             ("wat if it stops working", "item:SSC-0005"),
                                             ("sales last qtr by region pls", "item:SSC-0011")])
def test_a_listing_is_not_suggested_for_words_only_in_its_story(bot, question, wrong):
    assert wrong not in bot.answer(question)["sources"]
