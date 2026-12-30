"""The shop assistant: retrieval over store facts and the catalogue, answers grounded in what it retrieved.

Phase 2's engine was a bag-of-words intent classifier (TFLearn) that picked a canned response
at random, so business facts lived inside training responses and could contradict each other.
This version keeps the same idea and the same training patterns, but:

- every answer is built from a retrieved record (a store fact or a catalogue item), and returns
  the ids it used as `sources` (standard S11: no ungrounded claims);
- a low score hands off to a person instead of guessing;
- it needs no ML runtime: TF-IDF and cosine similarity in plain Python, deterministic (S8).

Questions that need live data (stock, price filters, the shopper's own order) go first to the shop
tools in store/shop_tools.py, which read the order book and catalogue directly.

It retrieves; it does not generate free text. A language model could later phrase answers from
the same retrieved records, but that is a separate decision (cost, keys, data sent off-site).
"""
import json
import math
import os
import re
from collections import Counter

from store.catalog import ROOT
from store.shop_tools import DEICTIC, POLICY, ShopTools
from store.whatsapp import wa_digits, wa_link

RETRIEVER_VERSION = "retr-v3"  # v2: live-data tools ahead of retrieval. v3: listings need a name or tag word; "2nd hand" = used; holds go to a person
INTENTS_PATH = os.path.join(ROOT, "data", "basic_ecom.json")
MIN_SCORE = 0.18        # below this the assistant hands off (tuned in tests/test_assistant.py)
ITEM_MIN_SCORE = 0.13   # an item match must be at least this strong to be suggested
MAX_ITEMS = 3
ITEM_STRONG = 0.25      # an item match this strong means the question is about that piece, not a browse
# A condition answer on a product page reads the piece's own record, like the live-data tools (1.0); the
# retrieval score that picked the route (often ~0.14 for "any marks?") would wrongly count it as low confidence.
PAGE_ITEM_CONFIDENCE = 1.0
# Condition words shoppers use that the grading fact's keywords don't cover ("does it work?", "is it new?").
CONDITION_EXTRA = ("work working works tested test new old function functional condition wear worn stain flaw "
                   "defect fault chip crack tear hole clean smell fade scuff mark pilling broken")
# How shoppers say "used" (the grading fact's own word). Applied to the question only, never to listings, so
# "Hand-thrown Stoneware Jug" doesn't answer "is it 2nd hand?".
USED = re.compile(r"\b(2nd|second)[\s-]?hand\b|\bpre[\s-]?(owned|loved)\b", re.I)
# Asking us to keep a piece aside ("hold it till month end", lay-by). The shop has no holds policy yet
# (docs/assistant/AGENTIC_READINESS.md, section 5), so a person answers; retrieval matched "month" to the warranty.
HOLD = re.compile(r"\b(hold|keep|put|set|save) (it|this|that|one)( one)?( aside| away| back)? (for me|till|until|untill)\b|"
                  r"\blay[- ]?(by|away)\b", re.I)
NEW_QUESTION = re.compile(r"\b(brand[- ]new|new|unused|never used)\b", re.I)
# "How old is it?" is about age, which listings don't record: "old" alone doesn't make a condition question.
AGE_WORDS = {"old"}
# "wear" is condition only as a noun ("any wear", "wear and tear"); "what can I wear with this" is styling.
WEAR_NOUN = re.compile(r"\b(any|some|much|little|no|got|signs? of)\s+wear\b|\bwear and tear\b", re.I)

# Phase 2 intent tags mapped to the fact that now answers them. Their training patterns are
# reused as extra retrieval text, so the work that went into them is kept.
INTENT_TO_FACT = {"grading_system": "grading", "shipping": "delivery", "warranty_trust": "warranty",
                  "payment_methods": "payment", "location": "collection"}

STOPWORDS = set("""a an the is are am be been do does did i you we our your my me it its this that
to of in on for with and or but if at by from as can could would will should what which who how
there here any some have has had not no yes so just about please hi hello hey""".split())
_WORD = re.compile(r"[a-z0-9]+")


def _stem(w):
    """Light, predictable stemming: plurals and -ing/-ed, then a trailing "e" on longer stems,
    so "damage", "damaged" and "damages" all become "damag"."""
    if len(w) <= 3:
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("sses", "xes", "ches", "shes", "zes")):
        w = w[:-2]
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    else:
        for suffix in ("ing", "ed"):
            if len(w) > len(suffix) + 3 and w.endswith(suffix):
                w = w[: -len(suffix)]
                break
    # Only stems of 5+ letters lose the "e", so short words such as "care" never become "car".
    if len(w) > 4 and w.endswith("e") and not w.endswith("ee"):
        w = w[:-1]
    return w


def tokens(text):
    return [_stem(w) for w in _WORD.findall(str(text).lower()) if w not in STOPWORDS]


GREETING = re.compile(r"^\s*(hi|hello|hey|good (day|morning|afternoon|evening)|howzit|sawubona|molo)\b[\s!.?]*$", re.I)


class Assistant:
    def __init__(self, store, whatsapp_number=None, availability=None, orders_for_session=None):
        self.store = store
        self.tools = ShopTools(store, availability, orders_for_session)
        self.whatsapp = wa_digits(whatsapp_number)
        self.version = f"{RETRIEVER_VERSION}|{store.facts_version}|{store.catalog_version}"
        patterns = self._load_patterns()
        self.docs = []  # (kind, id, token Counter)
        for f in store.facts["facts"]:
            text = " ".join([f["title"], f["keywords"], f["answer"], " ".join(patterns.get(f["id"], []))])
            self.docs.append(("fact", f["id"], Counter(tokens(text))))
        for item in store.items.values():
            g = store.grades[item["grade"]]
            text = " ".join([item["title"], item["title"], item.get("tags", ""), item["category"], g["label"], item["condition_notes"],
                             item.get("dimensions", ""), item["story"]])
            self.docs.append(("item", item["id"], Counter(tokens(text))))
        df = Counter()
        for _, _, tf in self.docs:
            df.update(tf.keys())
        n = len(self.docs)
        self.idf = {t: math.log((1 + n) / (1 + c)) + 1 for t, c in df.items()}
        self.vectors = [self._vec(tf) for _, _, tf in self.docs]
        self.facts = {f["id"]: f for f in store.facts["facts"]}
        grading = self.facts.get("grading")
        self.condition_terms = set(tokens(grading["keywords"] + " " + CONDITION_EXTRA)) if grading else set()

    @staticmethod
    def _load_patterns():
        try:
            with open(INTENTS_PATH, encoding="utf-8") as f:
                data = json.load(f)
            intents = data["users"]
        except (OSError, ValueError, KeyError):
            return {}
        # Phrases added to retrain the Phase 2 model are not retrieval text: they would shift scores this
        # assistant was tuned on (basic_ecom.json _meta.phase2_only_patterns).
        skip = set((data.get("_meta") or {}).get("phase2_only_patterns") or [])
        out = {}
        for intent in intents:
            fact_id = INTENT_TO_FACT.get(intent.get("tag"))
            if fact_id:
                out.setdefault(fact_id, []).extend(p for p in intent.get("patterns", []) if p not in skip)
        return out

    def _vec(self, tf):
        v = {t: c * self.idf.get(t, 0.0) for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    def search(self, query):
        """Scored documents, best first. Ties break on document order, so results are stable."""
        q = self._vec(Counter(tokens(query)))
        scored = []
        for n, ((kind, doc_id, _), v) in enumerate(zip(self.docs, self.vectors)):
            s = sum(w * v.get(t, 0.0) for t, w in q.items())
            if s > 0:
                scored.append((round(s, 6), -n, kind, doc_id))
        scored.sort(reverse=True)
        return [(kind, doc_id, s) for s, _, kind, doc_id in scored]

    # ---- answers ---------------------------------------------------------------------------

    def _result(self, reply, sources, confidence, handoff=False, items=None, whatsapp=None):
        return {"reply": reply, "sources": sources, "confidence": round(float(confidence), 3),
                "handoff": handoff, "items": items or [], "whatsapp": whatsapp, "kb_version": self.version}

    def _handoff(self, confidence, message="", product=None):
        if self.whatsapp:
            reply = (f"I'm not sure, and I'd rather not guess. Our team can help on WhatsApp: "
                     f"https://wa.me/{self.whatsapp}")
        else:
            reply = "I'm not sure, and I'd rather not guess. Please ask our team directly; they'll help."
        # The WhatsApp message arrives already typed, so the shopper doesn't have to ask twice.
        about = f" (about {product['title']}, {product['id']})" if product else ""
        text = f"Hi Second Story! I asked your shop assistant{about}: \"{message[:300]}\""
        return self._result(reply, [], confidence, handoff=True,
                            whatsapp=wa_link(self.whatsapp, text) if message else wa_link(self.whatsapp))

    def _item_summary(self, item):
        g = self.store.grades[item["grade"]]
        return {"id": item["id"], "title": item["title"], "price_zar": item["price_zar"],
                "grade": item["grade"], "grade_label": g["label"], "status": self.tools.availability(item["id"])}

    def _tool(self, found, confidence=1.0):
        reply, sources, items = found
        return self._result(reply, sources, confidence, items=[self._item_summary(i) for i in items])

    def _condition_reply(self, item, message, lead):
        """The piece's own condition notes first, then its grade. Answers "is it new?" directly."""
        g = self.store.grades[item["grade"]]
        opening = "No, it's pre-loved. " if NEW_QUESTION.search(message) else ""
        meaning = g["meaning"][:1].lower() + g["meaning"][1:]
        reply = (f"{opening}{lead} {item['title']} is Grade {item['grade']} ({g['label']}). "
                 f"What we noted on this piece: {item['condition_notes']} Grade {item['grade']} means {meaning}")
        if item["category"] == "Appliances":
            reply += " It's tested before listing and carries our 6-month technical warranty."
        return reply

    def _named_item(self, message, top_item):
        """The catalogue piece the question names, if any: a good match that shares a word with its title."""
        item_id, score = top_item
        if item_id and score >= ITEM_MIN_SCORE:
            item = self.store.items[item_id]
            if set(tokens(item["title"] + " " + item.get("tags", ""))) & set(tokens(message)):
                return item, score
        return None, 0.0

    def answer(self, message, frame="01_Home", product_id=None, product_meta=None, shown_question=None, session=None):
        """shown_question: the shopper's own words when `message` is a translation of them; a
        WhatsApp handoff then carries what they actually typed. session: lets the order tool find
        the shopper's own orders, exactly as the order page does."""
        message = str(message or "").strip()
        if not message:
            return self._result("Ask me about an item, delivery, grading or collection.", [], 0.0)
        if GREETING.match(message):
            return self._result("Hello! Welcome to Second Story Collective. Ask me about any piece, "
                                "how we grade, or delivery.", [], 1.0)

        product = self.store.items.get(product_id) if product_id else None
        if HOLD.search(message):
            return self._handoff(0.0, shown_question or message, product)
        hits = self.search(USED.sub("used", message))
        top_fact = next(((d, s) for k, d, s in hits if k == "fact"), (None, 0.0))
        top_item = next(((d, s) for k, d, s in hits if k == "item"), (None, 0.0))
        item_hits = [(d, s) for k, d, s in hits if k == "item" and s >= ITEM_MIN_SCORE]

        # Live-data tools first: each answers only the kind of question it owns, else returns None.
        named, named_score = self._named_item(message, top_item)
        other_named = named if (named and (product is None or named["id"] != product["id"])) else None
        target = other_named or product  # what "is it in stock?" is about
        policy = bool(POLICY.search(message)) and other_named is None  # "is collection available?"
        found = (self.tools.order_status(message, session)
                 or (None if policy else self.tools.stock(message, target))
                 or (None if (other_named or policy) else self.tools.item_field(message, product))
                 or self.tools.delivery_place(message, self.facts)
                 # "has it got any wear" on a product page is about this piece, not a clothing browse.
                 or (None if (product is not None and other_named is None and WEAR_NOUN.search(message))
                     else self.tools.browse(message, strong_item_match=named_score >= ITEM_STRONG)))
        if found:
            return self._tool(found)

        # On a product page, a question made mostly of condition words ("any flaws?", "is it clean?") is about
        # this piece even when no listing shares its words. "Do you sell new phones?" is not: most of it isn't
        # about condition.
        words = tokens(message)
        condition_terms = self.condition_terms - AGE_WORDS
        mostly_condition = bool(words) and 2 * len(condition_terms & set(words)) > len(set(words))
        if product is not None and other_named is None and mostly_condition:
            return self._result(self._condition_reply(product, message, "This"),
                                [f"item:{product['id']}", "fact:grading"], PAGE_ITEM_CONFIDENCE)

        if not hits:
            return self._handoff(0.0, shown_question or message, product)
        best_kind, best_id, best_score = hits[0]
        # On a product page, "it"/"this" means the page's item unless another piece is named.
        about_page_item = product is not None and other_named is None and bool(DEICTIC.search(message))

        # On a product page, condition questions are answered about THIS item. Either the grading
        # fact is a strong top fact, or the question uses a condition word and nothing points at
        # another item: this product is the best item hit (its own listing can outrank the grading
        # fact, "does the microwave have any marks?") or grading is the best hit overall ("is it
        # damaged?", which scores low against the long grading text but has no other reading here).
        grading_hit = top_fact[0] == "grading" and top_fact[1] >= MIN_SCORE
        about_this_item = (product is not None and bool(condition_terms & set(tokens(message)))
                           and (top_item[0] == product["id"] or (best_kind, best_id) == ("fact", "grading")
                                or about_page_item))
        if (grading_hit and (product or product_meta)) or about_this_item:
            if product:
                return self._result(self._condition_reply(product, message, "This"),
                                    [f"item:{product['id']}", "fact:grading"], PAGE_ITEM_CONFIDENCE)
            name, grade = product_meta.get("name"), product_meta.get("grade")
            g = self.store.grades.get(grade)
            if name and g:
                reply = f"This {name} is Grade {grade} ({g['label']}). {g['meaning']}"
                return self._result(reply, ["fact:grading"], top_fact[1])

        # A condition question that names another piece ("is the chair scratched?" on the coat page) is
        # answered about that piece, from its own listing.
        if other_named and self.condition_terms & set(tokens(message)):
            return self._result(self._condition_reply(other_named, message, "The"),
                                [f"item:{other_named['id']}", "fact:grading"], max(named_score, top_fact[1]))

        if best_kind == "item" and item_hits and about_page_item and best_id != product["id"]:
            # A vague question on a product page matched some other listing: don't answer about the wrong piece.
            return self._handoff(best_score, shown_question or message, product)
        # A listing is suggested only when the question shares a word with its name or tags: words that match
        # only its story ("work", "region", "last") are no reason to show it ("what if it stops working").
        asked = set(tokens(message))
        item_hits = [(d, s) for d, s in item_hits
                     if asked & set(tokens(self.store.items[d]["title"] + " " + self.store.items[d].get("tags", "")))]
        if best_kind == "item" and item_hits:
            items = [self.store.items[d] for d, _ in item_hits]
            available = [i for i in items if self.tools.availability(i["id"]) == "available"][:MAX_ITEMS]
            if available:
                listed = "; ".join(f"{i['title']} (Grade {i['grade']}, R{i['price_zar']:,})" for i in available)
                return self._result(f"Here's what I found: {listed}.",
                                    [f"item:{i['id']}" for i in available], best_score,
                                    items=[self._item_summary(i) for i in available])
            return self._result("The closest pieces I found have already been ordered. New items come in "
                                "regularly, so please check back.", [f"item:{items[0]['id']}"], best_score)

        # A short policy question ("is collection available?") scores low against a long fact; if it uses
        # one of that fact's own keywords, half the usual bar is enough.
        keyword_hit = policy and top_fact[0] is not None and any(
            w.startswith(k) or k.startswith(w) for k in tokens(self.facts[top_fact[0]]["keywords"]) if len(k) >= 4
            for w in tokens(message) if len(w) >= 4)
        if top_fact[0] and top_fact[1] >= (MIN_SCORE / 2 if keyword_hit else MIN_SCORE):
            fact = self.facts[top_fact[0]]
            return self._result(fact["answer"], [f"fact:{fact['id']}"], top_fact[1])
        return self._handoff(best_score, shown_question or message, product)
