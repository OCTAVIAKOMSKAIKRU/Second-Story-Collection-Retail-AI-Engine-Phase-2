// Shared definitions for the retail (shop) models. One place per rule (standard S10: one definition per metric).

// Reports and partitions use South African time; raw timestamps stay UTC.
const TZ = "Africa/Johannesburg";

// Events the server writes without a shopper's browser behind them. A webhook gets a fresh session cookie each
// time, so counting it would invent a visit; staff command-line events carry no session at all.
const SYSTEM_EVENT_TYPES = ["webhook_received", "webhook_rejected"];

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

module.exports = { TZ, SYSTEM_EVENT_TYPES, FUNNEL, sqlList };
