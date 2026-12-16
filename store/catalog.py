"""Catalogue and store facts, loaded once and checked by gates (standard S2).

A catalogue that fails a gate stops the app at start-up instead of showing a wrong price.
"""
import json
import os
from dataclasses import dataclass

from store.whatsapp import wa_digits

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG_PATH = os.path.join(ROOT, "data", "catalog.json")
FACTS_PATH = os.path.join(ROOT, "data", "store_facts.json")

REQUIRED = ("id", "title", "category", "grade", "price_zar", "condition_notes", "story", "status", "intake_date")
STATUSES = {"available", "reserved", "sold"}
PHOTO_DIR = os.path.join(ROOT, "static", "img", "items")
PHOTO_TYPES = (".jpg", ".jpeg", ".png", ".webp")


class CatalogError(ValueError):
    """A gate failed: the data is not safe to publish."""


@dataclass(frozen=True)
class Store:
    items: dict          # id -> item dict, in catalogue order
    facts: dict          # the parsed store_facts.json
    catalog_version: str
    facts_version: str
    synthetic: bool

    @property
    def grades(self):
        return {g["grade"]: g for g in self.facts["grades"]}

    @property
    def delivery(self):
        """Every option an order can carry, retired ones included: old orders must still display."""
        return {d["id"]: d for d in self.facts["delivery_options"] + self.facts.get("retired_delivery_options", [])}

    @property
    def delivery_offered(self):
        """The options a shopper can choose today (checkout, quotes, new orders)."""
        return {d["id"]: d for d in self.facts["delivery_options"]}

    def fact(self, fact_id):
        return next(f for f in self.facts["facts"] if f["id"] == fact_id)

    def categories(self):
        return sorted({i["category"] for i in self.items.values()})


def check_catalog(raw, grades):
    """Return a list of problems; empty means every gate passed."""
    problems, seen = [], set()
    items = raw.get("items")
    if not isinstance(items, list) or not items:
        return ["catalog has no items"]
    for n, item in enumerate(items):
        where = item.get("id", f"row {n}")
        missing = [k for k in REQUIRED if item.get(k) in (None, "")]
        if missing:
            problems.append(f"{where}: missing {', '.join(missing)}")
            continue
        if item["id"] in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(item["id"])
        if item["grade"] not in grades:
            problems.append(f"{where}: grade {item['grade']!r} is not defined in store facts")
        if not isinstance(item["price_zar"], int) or item["price_zar"] <= 0:
            problems.append(f"{where}: price must be a positive whole number of rand")
        if item["status"] not in STATUSES:
            problems.append(f"{where}: status {item['status']!r} not in {sorted(STATUSES)}")
        if item.get("photo") is not None:
            problems.extend(f"{where}: {p}" for p in check_photo(item))
    return problems


def check_photo(item):
    """A listed photo must be the team's own picture of this exact piece, present, and described.

    Photos copied from other shops' sites are not allowed: they are someone else's work, and they
    would show a buyer a different object from the one-of-a-kind piece they are paying for."""
    problems = []
    name = item.get("photo")
    if not isinstance(name, str) or os.path.basename(name) != name or not name.lower().endswith(PHOTO_TYPES):
        return [f"photo must be a file name in static/img/items ending in {', '.join(PHOTO_TYPES)}"]
    if not os.path.isfile(os.path.join(PHOTO_DIR, name)):
        problems.append(f"photo {name} not found in static/img/items")
    if item.get("photo_source") != "own":
        problems.append("photo_source must be 'own' (taken by the team, of this piece)")
    if not str(item.get("photo_alt") or "").strip():
        problems.append("photo_alt (a short description for screen readers) is required")
    return problems


def check_facts(facts):
    problems = []
    for key in ("delivery_options", "grades", "facts"):
        if not facts.get(key):
            problems.append(f"store facts missing {key}")
    wa = (facts.get("contact") or {}).get("whatsapp")
    if wa and not wa_digits(wa):
        problems.append(f"store facts contact.whatsapp {wa!r} is not a South African number")
    ids = [f.get("id") for f in facts.get("facts", [])]
    if len(ids) != len(set(ids)):
        problems.append("store facts have duplicate ids")
    for f in facts.get("facts", []):
        if not f.get("answer") or not f.get("keywords"):
            problems.append(f"fact {f.get('id')}: needs answer and keywords")
    for d in facts.get("delivery_options", []) + facts.get("retired_delivery_options", []):
        if not isinstance(d.get("fee_zar"), int) or d["fee_zar"] < 0:
            problems.append(f"delivery {d.get('id')}: fee must be a whole number of rand, 0 or more")
    return problems


def load_store(catalog_path=CATALOG_PATH, facts_path=FACTS_PATH):
    with open(facts_path, encoding="utf-8") as f:
        facts = json.load(f)
    with open(catalog_path, encoding="utf-8") as f:
        raw = json.load(f)
    problems = check_facts(facts)
    problems += check_catalog(raw, {g["grade"] for g in facts.get("grades", [])})
    if problems:
        raise CatalogError("; ".join(problems))
    meta = raw.get("_meta", {})
    return Store(
        items={i["id"]: i for i in raw["items"]},
        facts=facts,
        catalog_version=meta.get("version", "unknown"),
        facts_version=facts.get("_meta", {}).get("version", "unknown"),
        synthetic=bool(meta.get("synthetic")),
    )
