// Shared definitions for the retail (shop) models. One place per rule (standard S10: one definition per metric).

// Reports and partitions use South African time; raw timestamps stay UTC.
const TZ = "Africa/Johannesburg";

// Events the server writes without a shopper's browser behind them. A webhook gets a fresh session cookie each
// time, so counting it would invent a visit; staff command-line events carry no session at all.
const SYSTEM_EVENT_TYPES = ["webhook_received", "webhook_rejected"];

// Every event type the shop can write: the same list as EVENT_TYPES in store/events.py. A test keeps the two equal
// (tests/test_dataform_naming.py), and retail_event_types_known fails on anything else.
const EVENT_TYPES = [
  "page_view", "product_view", "add_to_cart", "remove_from_cart",
  "chat_question", "checkout_started", "order_placed", "order_rejected",
  "payment_started", "payment_checked", "webhook_received", "webhook_rejected",
  "refund_updated", "fulfilment_updated", "return_updated", "whatsapp_opened",
  "save_item", "unsave_item",
  "account_link_requested", "account_signed_in", "account_signed_out",
];

// The journey steps, in order, as event types. A session "reached" a step if it has at least one such event.
const FUNNEL = [
  { step: "viewed_product", types: ["product_view"] },
  { step: "added_to_cart", types: ["add_to_cart"] },
  { step: "started_checkout", types: ["checkout_started"] },
  { step: "placed_order", types: ["order_placed"] },
];

function sqlList(values) {
  return values.map((v) => `'${v}'`).join(", ");
}

module.exports = { TZ, SYSTEM_EVENT_TYPES, EVENT_TYPES, FUNNEL, sqlList };
