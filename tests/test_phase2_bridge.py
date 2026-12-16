"""Phase 2 close-out: what the TFLearn model may say. The (tag, confidence) pairs below are what the
real model predicted in the 14 December run (docs/standards/PHASE2_FINALISATION_RUN.md), so these
tests replay its actual mistakes without needing TensorFlow."""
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
        assert i["fact_id"] == INTENT_TO_FACT.get(i["tag"]), i["tag"]


def test_responses_make_no_unconfirmed_claims():
    with open(INTENTS_PATH, encoding="utf-8") as f:
        text = " ".join(r for i in json.load(f)["users"] for r in i["responses"])
    for claim in ("R1000", "free delivery on orders", "YOURNUMBER", "20-point", "Local Pickup", "100%", "sanitized",
                  "We accept secure payments"):
        assert claim.lower() not in text.lower(), claim
    fees = {d["fee_zar"] for d in load_store().facts["delivery_options"]}
    assert {int(x) for x in re.findall(r"R(\d+)", text)} <= fees  # every rand amount is a real fee


@pytest.mark.parametrize("query,tag,conf,expected", [
    # The model's mistakes from the 14 December run, now caught:
    ("does the microwave have any marks?", "shipping", 0.90, "handoff"),      # was: shipping answer
    ("what is the return policy", "grading_system", 0.90, "fact:returns"),    # was: grading answer
    # What it got right stays right, but now in the store facts' words:
    ("how much is delivery", "shipping", 0.82, "fact:delivery"),
    ("can I pay with card", "payment_methods", 0.95, "fact:payment"),
    ("is there a warranty", "warranty_trust", 0.97, "fact:warranty"),
    ("can I collect in Woodstock", "location", 0.99, "fact:collection"),
    ("is it damaged", "grading_system", 0.90, "fact:grading"),              # "damaged" matches "damage"
    ("car tires", "location", 0.41, "handoff"),
    ("do you deliver to Johannesburg", "location", 0.55, "handoff"),
    ("is the kettle still in stock", "grading_system", 0.88, "fact:one_of_a_kind"),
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
    assert "won't guess" in bridge.answer("can I get a refund", "warranty_trust", 0.9)["reply"]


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
