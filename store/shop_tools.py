"""Shop tools: questions the assistant answers from live shop data, before it falls back to retrieval.

Retrieval (store/knowledge.py) finds the best matching store fact or listing. That suits "how do you
grade?", but some questions can't be answered from a document at all:

- "is this in stock?": the answer is whether the piece has a live reservation right now, which is in
  the order book, not in the catalogue file;
- "anything under R300?", "what clothes do you have?": a filter over the catalogue, not a best match;
- "how much is it?", "how big is it?" on a product page: a field of THIS item, not the closest listing;
- "where is my order?": the shopper's own order, found by their session, as the order page does.

The routing is plain patterns, and each tool reads one source and names it in `sources`, so every
answer stays traceable (standard S11) and repeatable (S8). This is the same shape as tool-calling
agents (a router picks a tool, the tool reads a system of record), without a language model choosing
what to call. A tool that can't answer returns None, and retrieval takes over as before.
"""
import re

ORDER_STATUS_TEXT = {
    "awaiting_payment": "is waiting for payment; our team will contact you to arrange it",
    "paid": "is paid, and we're getting it ready",
    "cancelled": "was cancelled",
    "fulfilled": "is complete",
}
FULFILMENT_TEXT = {"dispatched": "it has been dispatched", "delivered": "it has been delivered",
                   "failed": "the delivery didn't succeed, and our team will be in touch"}

# Words shoppers use for each catalogue category. Only these map: anything else goes to retrieval.
CATEGORY_WORDS = {
    "Clothing": {"clothes", "clothing", "fashion", "wear", "garment", "garments", "outfit", "outfits"},
    "Appliances": {"appliance", "appliances", "electrical", "electronics"},
    "Home": {"home", "homeware", "homewares", "decor", "furniture", "household", "interior"},
}

STOCK = re.compile(r"\b(in stock|out of stock|available|availability|still (there|here|for sale|on sale|got|have)|"
                   r"sold( out)?|been (bought|ordered|taken)|reserved|on hold|can i (still )?(buy|get|order) (it|this|that|one)|"
                   r"(do|does) (you|it) (still )?(have|stock) (it|this|that))\b", re.I)
PRICE = re.compile(r"\b(how much|price|cost|costs|pric(e|ed)|rand|r\s?\d)\b", re.I)
SIZE = re.compile(r"\b(size|sizes|dimension|dimensions|how (big|large|tall|wide|long|heavy)|measure|measurements|"
                  r"litre|liter|capacity|fit)\b", re.I)
DEICTIC = re.compile(r"\b(it|this|that|this one|that one|the item|this item|this piece)\b", re.I)
CEILING = re.compile(r"\b(under|below|less than|cheaper than|max(imum)?|up to|within|not more than|budget( of| is)?)"
                     r"\s*r?\s*(\d[\d ,]*)", re.I)
CHEAPEST = re.compile(r"\b(cheapest|least expensive|lowest price|most affordable|cheap)\b", re.I)
PRICIEST = re.compile(r"\b(most expensive|priciest|highest price|dearest)\b", re.I)
COUNT = re.compile(r"\bhow many (items|pieces|things|products)\b", re.I)
CATEGORIES = re.compile(r"\bwhat (do you sell|do you have|kind of (things|items|stuff)|categories|types of)\b", re.I)
BROWSE = re.compile(r"\b(what|which|show|list|any|got|have|browse|see)\b", re.I)
ORDER = re.compile(r"\b(my order|order status|track(ing)? (my )?(order|parcel|package)|where is my|"
                   r"has my (order|parcel|package)|when will (my|it) (order |parcel )?(arrive|come|be delivered))\b", re.I)
PLACES = re.compile(r"\b(joburg|johannesburg|jozi|gauteng|pretoria|tshwane|durban|ethekwini|kwazulu|kzn|"
                    r"port elizabeth|gqeberha|east london|bloemfontein|free state|polokwane|limpopo|mpumalanga|"
                    r"nelspruit|mbombela|kimberley|northern cape|north west|rustenburg|eastern cape|western cape|"
                    r"stellenbosch|paarl|george|knysna|soweto|khayelitsha|mitchells plain|cape town)\b", re.I)
# Policy words: "is collection available?" is about collection, not about a piece being in stock.
POLICY = re.compile(r"\b(deliver\w*|ship\w*|courier|paxi|postnet|collect\w*|pick ?up|pay\w*|eft|card|cash|"
                    r"warrant\w*|guarantee|return\w*|refund\w*|exchange|grad(e|ing)|option|options|method|methods)\b", re.I)
DELIVER = re.compile(r"\b(deliver|delivery|ship|shipping|send|courier|post)\b", re.I)


class ShopTools:
    """`availability(item_id)` gives the live status ('available' | 'reserved' | 'sold'); without it the
    catalogue status is used. `orders_for_session(session)` lists the shopper's own orders."""

    def __init__(self, store, availability=None, orders_for_session=None):
        self.store = store
        self.availability = availability or (lambda item_id: store.items[item_id]["status"])
        self.orders_for_session = orders_for_session

    # ---- helpers -------------------------------------------------------------------------

    def _available_items(self, category=None):
        return [i for i in self.store.items.values()
                if (category is None or i["category"] == category) and self.availability(i["id"]) == "available"]

    @staticmethod
    def _listed(items):
        return "; ".join(f"{i['title']} (Grade {i['grade']}, R{i['price_zar']:,})" for i in items)

    def _category_in(self, message):
        words = set(re.findall(r"[a-z]+", message.lower()))
        for category, names in CATEGORY_WORDS.items():
            if words & names:
                return category
        return None

    # ---- tools -----------------------------------------------------------------------------
    # Each returns (reply, sources, items) or None. `target` is the item the question is about, if any.

    def stock(self, message, target):
        if not STOCK.search(message):
            return None
        if target is None:
            n = len(self._available_items())
            return (f"Every piece is one of a kind, so I check each one live. Tell me which piece you mean "
                    f"(or open its page), and I'll check it. Right now {n} pieces are available.",
                    ["live:availability"], [])
        status = self.availability(target["id"])
        title = target["title"]
        if status == "available":
            reply = (f"Yes, the {title} is available right now. It's the only one, so it goes to whoever "
                     f"checks out first.")
        elif status == "reserved":
            reply = (f"The {title} is reserved: someone has ordered it and payment is pending. If that order "
                     f"is cancelled, it comes back on sale.")
        else:
            reply = f"Sorry, the {title} has been sold. Every piece is one of a kind, so there isn't another."
        return reply, [f"live:availability:{target['id']}", f"item:{target['id']}"], []

    def item_field(self, message, product):
        """Price or size of the item on the page. Only for the page's own item."""
        if product is None:
            return None
        if SIZE.search(message):
            dims = product.get("dimensions")
            if dims:
                return (f"The {product['title']} is listed as {dims}.", [f"item:{product['id']}"], [])
            return (f"The listing for the {product['title']} doesn't give a size, so I won't guess. Our team "
                    f"can measure it for you.", [f"item:{product['id']}"], [])
        if PRICE.search(message):
            return (f"The {product['title']} is R{product['price_zar']:,}. Delivery is added at checkout, "
                    f"and delivery in the Cape Town metro is free.",
                    [f"item:{product['id']}", "fact:delivery"], [])
        return None

    def browse(self, message, strong_item_match):
        """Filters over the live catalogue. Skipped when the question names a specific piece."""
        category = self._category_in(message)
        m = CEILING.search(message)
        if m:
            limit = int(re.sub(r"[ ,]", "", m.group(m.lastindex)) or 0)
            if limit <= 0:
                return None
            pool = sorted((i for i in self._available_items(category) if i["price_zar"] <= limit),
                          key=lambda i: (i["price_zar"], i["id"]))
            where = f" {category.lower()}" if category else ""
            if not pool:
                cheapest = min(self._available_items(category), key=lambda i: i["price_zar"], default=None)
                tail = f" The lowest-priced{where} piece is {self._listed([cheapest])}." if cheapest else ""
                return (f"Nothing{where} available at R{limit:,} or less right now.{tail}",
                        ["live:availability", "catalog"], [cheapest] if cheapest else [])
            shown = pool[:3]
            more = f" and {len(pool) - 3} more" if len(pool) > 3 else ""
            return (f"Available{where} at R{limit:,} or less: {self._listed(shown)}{more}.",
                    ["live:availability", "catalog"], shown)
        if strong_item_match:
            return None
        if CHEAPEST.search(message) or PRICIEST.search(message):
            pool = sorted(self._available_items(category), key=lambda i: (i["price_zar"], i["id"]))
            if not pool:
                return None
            pick = pool[-1] if PRICIEST.search(message) else pool[0]
            word = "highest-priced" if PRICIEST.search(message) else "lowest-priced"
            where = f" {category.lower()}" if category else ""
            return (f"The {word}{where} piece available is {self._listed([pick])}.",
                    ["live:availability", "catalog"], [pick])
        if COUNT.search(message):
            n = len(self._available_items(category))
            where = f" {category.lower()}" if category else ""
            return (f"{n}{where} pieces are available right now. Each is a single item.",
                    ["live:availability", "catalog"], [])
        if category and BROWSE.search(message):
            pool = sorted(self._available_items(category), key=lambda i: (i["price_zar"], i["id"]))
            if not pool:
                return (f"No {category.lower()} is available right now. New pieces come in regularly.",
                        ["live:availability", "catalog"], [])
            shown = pool[:3]
            more = f", and {len(pool) - 3} more in the shop" if len(pool) > 3 else ""
            return (f"{category} available now: {self._listed(shown)}{more}.",
                    ["live:availability", "catalog"], shown)
        if CATEGORIES.search(message):
            counts = {c: len(self._available_items(c)) for c in self.store.categories()}
            listed = ", ".join(f"{c.lower()} ({n})" for c, n in counts.items())
            return (f"We sell pre-loved, graded pieces: {listed}. Ask me about any of them.",
                    ["live:availability", "catalog"], [])
        return None

    def delivery_place(self, message, facts):
        if PLACES.search(message) and DELIVER.search(message) and "delivery" in facts:
            return facts["delivery"]["answer"], ["fact:delivery"], []
        return None

    def order_status(self, message, session):
        if not ORDER.search(message):
            return None
        orders = self.orders_for_session(session) if (self.orders_for_session and session) else []
        if not orders:
            return ("I can't find an order from this browser. If you ordered on another device, the link on "
                    "your confirmation page shows its status, or our team can look it up for you.",
                    ["live:orders"], [])
        lines = []
        for o in orders[:3]:
            text = ORDER_STATUS_TEXT.get(o["status"], o["status"])
            if o.get("fulfilment") in FULFILMENT_TEXT:
                text += f", and {FULFILMENT_TEXT[o['fulfilment']]}"
            lines.append(f"Order {o['order_id']} {text}.")
        # Order ids stay out of `sources`: they are logged, and the shopper already sees them here.
        return " ".join(lines), ["live:orders"], []
