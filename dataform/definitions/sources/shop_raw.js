// The raw layer: tables loaded by scripts/export_bigquery.py (allow-listed columns, no personal data).
// Dataform reads them and never writes them. Schemas: db/bigquery/*.json.
const raw = dataform.projectConfig.vars.shop_raw_dataset;

[
  ["events", "One row per shop event. Partitioned by DAY(ts); every query must filter ts."],
  ["orders", "Snapshot of orders. customer_key is a keyed HMAC of the email, never the email."],
  ["order_items", "Snapshot: the pieces in each order."],
  ["payments", "Snapshot: each payment attempt."],
  ["refunds", "Snapshot: refunds and who approved them (names are not exported)."],
  ["fulfilments", "Snapshot: dispatch and delivery, one per order."],
  ["returns", "Snapshot: returned pieces and the decision."],
].forEach(([name, description]) => declare({ schema: raw, name, description }));
