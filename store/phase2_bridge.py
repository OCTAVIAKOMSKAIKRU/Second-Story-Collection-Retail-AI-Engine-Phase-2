"""What the Phase 2 intent model (main.py) is allowed to say: the close-out guardrails.

The TFLearn classifier only decides *which topic* a question is about. Everything it says now comes
from data/store_facts.json, the one place business facts live (standard S11), so Phase 2 and the
Phase 3 shop cannot contradict each other. Before answering, three guardrails run:

1. Confidence: below CONFIDENCE the model is guessing, so a person answers instead.
2. Agreement: if the question's own words point to a different topic from the model's guess (or to
   a topic the model never learned, such as returns), the guess is not used. A topic the model never
   learned is answered from its fact; a disagreement is handed to a person.
3. Evidence: the model's topic must be backed by at least one of that fact's keywords in the question,
   because a bag-of-words model is confidently wrong on questions it has no words for. Questions about
   one specific order go to a person, since Phase 2 cannot look orders up.
4. Honesty: facts that aren't live or published (payment, returns) say so, because their answers in
   store_facts.json say so. No placeholder links: the WhatsApp link uses the shop's number (WHATSAPP_NUMBER,
   else contact.whatsapp in store_facts.json), and appears only if it is a valid SA number.

No TensorFlow here, so this is tested in the normal suite (tests/test_phase2_bridge.py).
"""
import json
import os
import re

from store.catalog import FACTS_PATH, ROOT
from store.whatsapp import wa_digits

INTENTS_PATH = os.path.join(ROOT, "data", "basic_ecom.json")
CONFIDENCE = 0.75  # Phase 2's own threshold, kept
_WORD = re.compile(r"[a-z0-9]+")
# A question about one order needs a person (Phase 2 can't look orders up): "SS-1A2B", "order number".
_ORDER = re.compile(r"\bss-[0-9a-f]+\b|\border\s+(number|no|status)\b|\bmy\s+order\b", re.I)
# Words too common to signal a topic on their own.
_WEAK = {"how", "long", "used", "store", "shop", "send", "safe", "trust", "good", "two", "same", "more",
         "another", "available", "cost", "days", "address", "visit", "walk", "change", "back",
         "in", "up", "out"}  # halves of "walk in", "pick up", "sold out": too common alone


def _words(text):
    return set(_WORD.findall(str(text).lower()))


def _match(query_words, keywords):
    """Words of the question that hit a fact's keywords; a shared stem of 4+ letters counts
    ("damaged"/"damage", "delivered"/"deliver")."""
    hits = set()
    for q in query_words:
        for k in keywords:
            if q == k or (min(len(q), len(k)) >= 4 and (q.startswith(k) or k.startswith(q))):
                hits.add(k)
    return hits


class Phase2Answers:
    def __init__(self, intents_path=INTENTS_PATH, facts_path=FACTS_PATH, whatsapp_number=None):
        with open(intents_path, encoding="utf-8") as f:
            self.intents = {i["tag"]: i for i in json.load(f)["users"]}
        with open(facts_path, encoding="utf-8") as f:
            facts = json.load(f)
        self.facts = {fact["id"]: fact for fact in facts["facts"]}
        self.grades = {g["grade"]: g for g in facts["grades"]}
        self.keywords = {fid: _words(f["keywords"]) - _WEAK for fid, f in self.facts.items()}
        self.learned = {i.get("fact_id") for i in self.intents.values()} - {None}
        if whatsapp_number is None:  # same rule as the shop (app.py): env overrides the store facts' number
            whatsapp_number = os.getenv("WHATSAPP_NUMBER") or (facts.get("contact") or {}).get("whatsapp", "")
        self.whatsapp = wa_digits(whatsapp_number)  # a number that isn't a valid SA number switches the link off

    def handoff(self, why):
        link = f" on WhatsApp: https://wa.me/{self.whatsapp}" if self.whatsapp else " directly"
        return {"reply": f"I'd rather not guess on that one. Please ask our team{link}.",
                "source": None, "handoff": True, "why": why}

    def _fact(self, fact_id, why):
        return {"reply": self.facts[fact_id]["answer"], "source": f"fact:{fact_id}", "handoff": False, "why": why}

    def answer(self, query, tag, confidence, frame_id="01_Home", product_meta=None):
        """Turn the classifier's (tag, confidence) into a reply that the store facts support."""
        if _ORDER.search(str(query)):
            return self.handoff("question about a specific order")
        words = _words(query)
        topics = {fid: hits for fid, kw in self.keywords.items() if (hits := _match(words, kw))}
        intent = self.intents.get(tag) or {}
        predicted = intent.get("fact_id")

        # A topic the model never learned (returns, stock): its fact answers, whatever the model says.
        unlearned = [fid for fid in topics if fid not in self.learned]
        if len(unlearned) == 1 and len(topics) == 1:
            return self._fact(unlearned[0], "topic the model never learned")

        if confidence < CONFIDENCE:
            return self.handoff("low confidence")

        if tag == "greeting":
            if topics:  # "hi, do you deliver?" is a question, not a greeting
                return self.handoff("greeting with a question the model didn't classify")
            return {"reply": intent["responses"][0], "source": "intent:greeting", "handoff": False, "why": "greeting"}

        if predicted is None or predicted not in self.facts:
            return self.handoff("intent has no fact")
        if not topics:  # nothing in the question supports the guess ("what is the weather tomorrow")
            return self.handoff(f"no words in the question support {predicted}")
        if topics and predicted not in topics:
            return self.handoff(f"question is about {sorted(topics)}, model said {predicted}")

        if predicted == "grading" and frame_id == "03_Product" and product_meta:
            grade = self.grades.get(str(product_meta.get("grade", "")).upper())
            name = str(product_meta.get("name") or "This piece")[:80]
            if grade:
                return {"reply": f"{name} is Grade {grade['grade']} ({grade['label']}): {grade['meaning']} "
                                 "The listing describes its own marks.",
                        "source": "fact:grading", "handoff": False, "why": "grading on a product page"}
        return self._fact(predicted, "model and question agree")
