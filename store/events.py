"""Structured event log (standards S3 and S6).

Replaces Phase 2's `market_intelligence.csv`, which stripped commas from what people typed,
had no session, model version or product, and stored raw text. Each event is one JSON line in
data/events/events-YYYY-MM-DD.jsonl (UTC day). The session id is a random token, not a person.
No names, emails, phone numbers or order contact details are ever written here.
"""
import json
import os
import threading
import uuid
from datetime import datetime, timezone

from store.privacy import scrub

SCHEMA_VERSION = "events-v1"
EVENT_TYPES = {
    "page_view", "product_view", "add_to_cart", "remove_from_cart",
    "chat_question", "checkout_started", "order_placed", "order_rejected",
    "payment_started", "payment_checked", "webhook_received", "webhook_rejected",
    "refund_updated", "fulfilment_updated", "return_updated", "whatsapp_opened",
    "save_item", "unsave_item",
    "account_link_requested", "account_signed_in", "account_signed_out",  # server only, never from the browser
}
CLIENT_EVENT_TYPES = {"add_to_cart", "remove_from_cart", "checkout_started", "whatsapp_opened",
                      "save_item", "unsave_item"}  # the browser may send only these
# Where in the journey a WhatsApp link was opened (sent as "reason"); anything else is dropped.
WHATSAPP_TOUCHPOINTS = {"product", "assistant", "handoff", "checkout", "order", "footer"}
FRAMES = {"01_Home", "02_Shop", "03_Product", "04_Cart", "05_Checkout", "06_Order", "07_About", "08_Policies", "09_Profile"}
FIELDS = ("item_id", "order_id", "confidence", "handoff", "sources", "kb_version", "query", "reason", "value_zar",
          "provider", "outcome", "lang")

_lock = threading.Lock()


def now_utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class EventLog:
    def __init__(self, directory):
        self.directory = directory

    def path_for(self, ts):
        return os.path.join(self.directory, f"events-{ts[:10]}.jsonl")

    def record(self, event_type, session_id, frame, **fields):
        if event_type not in EVENT_TYPES:
            raise ValueError(f"unknown event type {event_type!r}")
        ts = now_utc()
        event = {"schema": SCHEMA_VERSION, "event_id": uuid.uuid4().hex, "ts": ts,
                 "event_type": event_type, "session_id": session_id,
                 "frame": frame if frame in FRAMES else "unknown"}
        for key in FIELDS:
            if fields.get(key) is not None:
                event[key] = fields[key]
        if "query" in event:
            event["query"] = scrub(event["query"])
        os.makedirs(self.directory, exist_ok=True)
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        with _lock, open(self.path_for(ts), "a", encoding="utf-8") as f:
            f.write(line + "\n")
        return event
