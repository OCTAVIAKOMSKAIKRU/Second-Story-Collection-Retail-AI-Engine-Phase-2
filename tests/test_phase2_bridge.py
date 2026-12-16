"""Phase 2 close-out: what the TFLearn model may say. The (tag, confidence) pairs below are real model
predictions: the v1 model's from the 14 December run, and the v3 retrains' from 16 December
(docs/standards/PHASE2_FINALISATION_RUN.md §5-6), so these tests replay actual mistakes without TensorFlow."""
import json
import os
import pickle
import re

import pytest

from store.catalog import ROOT, load_store
from store.knowledge import INTENT_TO_FACT
from store.phase2_bridge import INTENTS_PATH, Phase2Answers


@pytest.fixture
def bridge():
    return Phase2Answers(whatsapp_number="")


def facts():
    return {f["id"]: f for f in load_store().facts["facts"]}


def test_training_data_is_frozen_to_what_the_model_learned():
    """Changing tags or patterns without retraining would make the model's inputs wrong."""
    with open(os.path.join(ROOT, "data_processed.pickle"), "rb") as f:  # the repo's own artefact
        _words, labels, trained = pickle.load(f)
    with open(INTENTS_PATH, encoding="utf-8") as f:
        now = json.load(f)
    assert sorted(i["tag"] for i in now["users"]) == labels
    assert [(i["tag"], i["patterns"]) for i in now["users"]] == [(i["tag"], i["patterns"]) for i in trained["users"]]


def test_every_intent_points_at_a_real_fact_and_matches_phase3():
    with open(INTENTS_PATH, encoding="utf-8") as f:
        intents = json.load(f)["users"]
    for i in intents:
        assert i["fact_id"] is None or i["fact_id"] in facts(), i["tag"]
        if i["tag"] in INTENT_TO_FACT:  # the six v1 topics: same mapping as the Phase 3 assistant
            assert i["fact_id"] == INTENT_TO_FACT[i["tag"]], i["tag"]
    assert {i["tag"] for i in intents} >= set(INTENT_TO_FACT)


def test_responses_make_no_unconfirmed_claims():
    with open(INTENTS_PATH, encoding="utf-8") as f:
        text = " ".join(r for i in json.load(f)["users"] for r in i["responses"])
    for claim in ("R1000", "free delivery on orders", "YOURNUMBER", "20-point", "Local Pickup", "100%", "sanitized",
                  "We accept secure payments"):
        assert claim.lower() not in text.lower(), claim
    fees = {d["fee_zar"] for d in load_store().facts["delivery_options"]}
    assert {int(x) for x in re.findall(r"R(\d+)", text)} <= fees  # every rand amount is a real fee


@pytest.mark.parametrize("query,tag,conf,expected", [
    # The models' mistakes, now caught:
    ("does the microwave have any marks?", "shipping", 0.90, "handoff"),      # v1: shipping answer
    ("what is the return policy", "grading_system", 0.90, "handoff"),         # v1: grading answer
    ("what is the weather tomorrow", "grading_system", 0.97, "handoff"),      # v1 and v3: grading answer
    ("tell me a joke", "warranty_trust", 0.83, "handoff"),                    # v3: warranty answer
    ("can I send it back if I don't like it", "payment_methods", 0.95, "handoff"),  # v3: payment answer
    ("my order number is SS-1234 where is it", "location", 0.99, "handoff"),  # v3: collection answer
    ("is the kettle still available", "grading_system", 0.85, "handoff"),     # v1 and v3: grading answer
    # What it got right stays right, but now in the store facts' words:
    ("how much is delivery", "shipping", 0.82, "fact:delivery"),
    ("can I pay with card", "payment_methods", 0.95, "fact:payment"),
    ("is there a warranty", "warranty_trust", 0.97, "fact:warranty"),
    ("can I collect in Woodstock", "location", 0.99, "fact:collection"),
    ("is it damaged", "grading_system", 0.90, "fact:grading"),              # "damaged" matches "damage"
    ("car tires", "location", 0.41, "handoff"),
    ("do you deliver to Johannesburg", "location", 0.55, "handoff"),
    ("what is the return policy", "returns", 0.91, "fact:returns"),          # v3 learned returns
    ("is the kettle still in stock", "stock", 0.90, "fact:one_of_a_kind"),   # v3 learned stock
    ("hello", "greeting", 0.98, "intent:greeting"),
    ("hi, how much is the courier", "greeting", 0.80, "handoff"),           # a question, not a greeting
])
def test_answers(bridge, query, tag, conf, expected):
    r = bridge.answer(query, tag, conf)
    assert ("handoff" if r["handoff"] else r["source"]) == expected, r["why"]


def test_answers_are_the_store_facts_word_for_word(bridge):
    f = facts()
    assert bridge.answer("how much is delivery", "shipping", 0.82)["reply"] == f["delivery"]["answer"]
    paying = bridge.answer("can I pay with card", "payment_methods", 0.95)["reply"]
    assert paying == f["payment"]["answer"] and "isn't connected yet" in paying
    refund = bridge.answer("can I get a refund", "returns", 0.9)["reply"]
    assert refund == f["returns"]["answer"] and "within 30 days" in refund   # published 2026-12-16


def test_product_page_grading_uses_the_grade_definitions(bridge):
    r = bridge.answer("what is the condition?", "grading_system", 0.93, "03_Product",
                      {"name": "Samsung Microwave", "grade": "b"})
    assert r["reply"].startswith("Samsung Microwave is Grade B (Good): Minor cosmetic wear.")
    assert "sanitized" not in r["reply"]
    unknown_grade = bridge.answer("what is the condition?", "grading_system", 0.93, "03_Product", {"grade": "Z"})
    assert unknown_grade["source"] == "fact:grading" and "Grade Z" not in unknown_grade["reply"]


def test_handoff_links_only_a_real_number():
    assert "wa.me" not in Phase2Answers(whatsapp_number="").answer("car tires", "location", 0.4)["reply"]
    r = Phase2Answers(whatsapp_number="+27 82 123 4567").answer("car tires", "location", 0.4)
    assert "https://wa.me/27821234567" in r["reply"]


def test_a_topic_the_model_never_learned_is_answered_from_its_fact(tmp_path):
    """The v1/v2 model had no returns or stock topic; the rule that covered it still holds."""
    with open(INTENTS_PATH, encoding="utf-8") as f:
        data = json.load(f)
    data["users"] = [i for i in data["users"] if i["tag"] not in ("returns", "stock")]
    path = tmp_path / "intents.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    old = Phase2Answers(intents_path=str(path), whatsapp_number="")
    assert old.answer("what is the return policy", "grading_system", 0.94)["source"] == "fact:returns"
    assert old.answer("do you give refunds", "payment_methods", 0.44)["source"] == "fact:returns"


def test_heldout_questions_never_leak_into_training():
    norm = lambda t: re.sub(r"\W", "", t.lower())
    with open(os.path.join(ROOT, "tests", "phase2_heldout.json"), encoding="utf-8") as f:
        heldout = {norm(q["q"]) for q in json.load(f)["questions"]}
    with open(INTENTS_PATH, encoding="utf-8") as f:
        trained = {norm(p) for i in json.load(f)["users"] for p in i["patterns"]}
    assert not heldout & trained


def test_phase3_retrieval_text_is_unchanged_by_the_retrain():
    """The phrases added for the Phase 2 retrain stay out of the shop assistant's retrieval text."""
    from store.knowledge import Assistant
    assert Assistant._load_patterns()["grading"] == [
        "What is the condition?", "Is it scratched?", "Grade A vs Grade B", "How is the quality?", "Is it refurbished?"]


def test_handoff_uses_the_shops_number_from_store_facts(monkeypatch):
    monkeypatch.delenv("WHATSAPP_NUMBER", raising=False)
    r = Phase2Answers().answer("car tires", "location", 0.3)
    digits = "27" + re.sub(r"\D", "", load_store().facts["contact"]["whatsapp"])[1:]
    assert f"https://wa.me/{digits}" in r["reply"] and "Woodstock" not in r["reply"]
    monkeypatch.setenv("WHATSAPP_NUMBER", "not a number")
    assert "wa.me" not in Phase2Answers().answer("car tires", "location", 0.3)["reply"]  # invalid: link off
