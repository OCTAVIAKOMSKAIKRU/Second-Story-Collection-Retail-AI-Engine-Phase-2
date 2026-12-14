# Query Review: "Master Forensic Timeline" (the QA test)

**Reviewed:** 2026-12-14, against the standards in `PHASE3_DATA_ENGINEERING_STANDARDS.md`.
**Source:** `PEP _ Analytics End-to-End _ 2nd _ Vaildation.sql`, a client campaign query (scan-to-unlock, BigQuery).
**Redaction:** the client project ID, campaign ID and an email fragment have been left out of this repository. The rewritten query uses parameters instead.
**Verification level:** a static review only. I had no access to the client dataset, so nothing here was run against real data. The rewritten SQL and validation SQL parse as BigQuery syntax (checked with `sqlglot`). That's all I checked.

---

## 1. Score: 6.5 / 10

| Dimension | Score | Why |
|---|---|---|
| Analytical framing | **9** | You model the campaign as an event-sourced journey (entry → action → engagement → identity → reward → exit), not as a pile of counts. That's the right mental model, and most analysts don't reach it. |
| Structure and readability | **8** | Named CTEs, a universe-first anchor, a unified log, and comments that say why. Easy to review. |
| Correctness | **5** | There are five defects that change numbers: the time window, non-deterministic picks, code misattribution, silently dropped vouchers, and 0 standing in for unknown. See section 3. |
| Validation | **3** | The header says "QA test" and "Dashboard Parity", but the only test is finding one named person. That's a lookup, not a test. Nothing compares totals to the dashboard. |
| Governance and privacy | **3** | It outputs plain-text emails next to live voucher codes, and the file keeps a real person's email fragment in a comment. |
| Cost and robustness | **6** | The event tables have no partition or date filter, and the regex extraction has no hit-rate check. The hard-coded step 5 breaks if the campaign changes. |

**Weighted overall: 6.5.** The thinking is senior. The safeguards are junior. Apply the 10-point checklist in section 4 of the standards and the same query scores around 8.5. The ideas don't change; the safeguards catch up with them.

---

## 2. What's strong. Keep doing it.

1. **Universe first.** `TargetSessions` defines the population once, and everything joins to it. This is the most important habit in analytical SQL.
2. **One timeline, many sources.** `UNION ALL` into one event schema, then a window function over it. This is how event-stream and product-analytics models are built, and it scales to new event types.
3. **Graceful degradation.** `COALESCE` fallbacks and `LEFT JOIN` to metadata mean a config gap doesn't drop the event.
4. **Mining the content.** You recover what the user actually saw (headings, instructions) from the theme JSON. That turns a funnel into a UX audit.
5. **You anticipated variation.** You added the memory game alongside word search because you suspected other game types existed.

---

## 3. Defects, ranked by impact

| # | Defect | Effect on results | Fix (applied in `sql/forensic_timeline_hardened.sql`) |
|---|---|---|---|
| 1 | Emails in plain text alongside full voucher codes in one output | **Privacy and fraud exposure.** The export alone is enough to redeem vouchers. It's a POPIA exposure for the client. | Keyed-hash `user_key`; voucher shown as `****1234` |
| 2 | `BETWEEN '... 00:00:00' AND '... 23:59:59'` | Drops events in the last second (sub-second timestamps). If `createdat` is UTC and the dashboard uses SAST, the edges shift by 2 hours. **This alone can break dashboard parity.** | Half-open `>= start AND < end`, with the time zone stated |
| 3 | `MAX(IF(Name='Email', Value, NULL))` | With two form submissions, it picks the alphabetically larger email, not the latest one. The result is arbitrary. | `ARRAY_AGG(... ORDER BY createdat DESC LIMIT 1)` |
| 4 | Failed code entries fall back to the form's `raw_input_code` | The form's code belongs to the session, so it's copied onto every attempt. Three failed tries all show the same code. Misattribution. | Removed. The session-level `form_has_code` flag is kept. |
| 5 | Vouchers `INNER JOIN` codes | A voucher with a missing code row disappears without a trace. That's the very anomaly a forensic query should surface. | `LEFT JOIN` + `(CODE MISSING)` stage + check V4 |
| 6 | `COALESCE(TIMESTAMP_DIFF(LEAD ...), 0)` | The last event in every session reports 0 seconds, so average dwell time on the exit page is understated. | `NULL` for the last event. Renamed to `seconds_to_next_event`, because it measures the gap between logged events, not time on screen. |
| 7 | `LEAD ... ORDER BY interaction_time` with no tie-breaker | Events with the same timestamp (form + voucher, for example) come out in a random order. Reruns can disagree. | Ordered by time, then stage rank, then source, then ID |
| 8 | `step_order <= 1` / `>= 5` hard-coded | If the campaign version adds or removes a page, the entry and exit labels go wrong without any error. | `MIN`/`MAX(index)` per campaign version |
| 9 | Regex takes the first match on serialised JSON | A multi-page activity reports only one heading, and a key rename returns NULL without warning. | Columns renamed `heuristic_*`, plus join and hit-rate check V8 |
| 10 | Commented-out `WHERE User_Email LIKE '%<name>%'` | Personal data stored in a file that gets shared and versioned. | Deleted. QA is done with `user_key` |

**Validation added** (`sql/forensic_timeline_validation.sql`): universe vs dashboard parity (V1), vouchers issued with no successful code entry (V2, a monitor until the client confirms the rule), more than one voucher per session (V3), orphaned vouchers (V4), duplicate page events (V5), sessions with no events (V6), code success rate (V7), metadata join miss rate (V8), and events stamped before their own session started (V9).

---

## 4. Your querying mindset, formalised

What you do now, written down as a method:

> **Forensic Journey Method:** anchor the universe → bridge identity → decode the content → unify the events → measure the gaps → prove it with a known person.

The first five steps are sound. The sixth is where it breaks: **proving it with one known person shows the person is in the data. It doesn't show the data is right.** The Mamba version swaps step 6 and adds two:

> anchor → bridge (pseudonymised) → decode (flagged heuristic) → unify (deterministic) → measure (unknown ≠ 0) → **reconcile against an independent total** → **monitor the impossibles** → publish.

---

## 5. Critique against the physical-asset market, and the niche

### The pattern you're really building

Both this query and the Second Story Retail AI Engine do the same job. They turn an **anonymous physical moment** into an **observable digital journey**:

| | PEP campaign (client) | Second Story Collection (ours) |
|---|---|---|
| Physical anchor | A code on a product or pack in a value-retail store | A graded refurbished item (one unit, one condition) |
| Digital journey | scan → unlock → game → form → voucher | browse frame → ask chatbot → grade/warranty/shipping answer |
| Trust moment | "Is the prize real?" | "Is this used item any good?" |
| **Where the value is realised** | **Voucher redeemed in store** | **Item bought, kept and not returned** |
| What the data measures today | Up to *voucher issued* | Up to *question asked* |

**The main critique:** both stop one step short of the money. The forensic timeline ends at "voucher issued", so it measures engagement cost, not return. The chatbot log has no session, product or order ID, so it can't show that answering "is it scratched?" leads to a sale. In physical-asset businesses, the asset leaving the shelf (or the voucher being redeemed) is the only event that pays. Join to it, or the analytics are a cost report.

### Why the physical-asset market breaks generic analytics

These are assumptions drawn from the business model, not measured facts:

1. **Every refurbished item is unique (a SKU of one).** A Grade B microwave isn't interchangeable with another Grade B microwave. Generic e-commerce models work at product level. This market needs **item level**: condition, grade, intake date, price history and days on shelf, per unit.
2. **Condition is the product.** The data that matters most is whether our grading matches what the customer actually received. Returns and warranty claims are the **ground-truth labels** for grade accuracy. Nobody in the local market is likely to have that dataset, which is why it's worth building.
3. **Trust drives conversion more than price.** The chatbot's intents (grading, warranty, location) are trust questions. A query asked at low confidence is a **visible trust gap**, and the "car tires" row (logged as `payment_methods` at 0.44 confidence) is demand you can't currently serve, and it's being mislabelled.
4. **Local logistics are part of the offer.** PAXI, Postnet and Woodstock collection are product features in South Africa, not back-office details. Delivery facts must be consistent. Today the bot contradicts itself (see gap register S11).

### The niche we're attacking

**Trusted, data-backed condition and pricing intelligence for second-hand physical goods in South African value retail, captured where the physical item meets a digital question.**

- **The moat is the data, not the model.** An intent classifier is a commodity. A local, item-level history of *grade → price → questions asked → sold or returned* is not. The same conclusion came out of the Home Discovery work: "the data is the asset, not the AI".
- **The PEP-style campaign skill set carries over.** Scan-to-unlock journeys, identity bridging and reward fulfilment are exactly how you'd attach a QR code to a refurbished item and capture its digital life. The forensic method you already use is the analytics layer for that, once it's hardened as above.
- **Unverified:** I haven't validated market size, competitor coverage or willingness to pay. Treat the niche statement as a hypothesis for Phase 3 discovery, not a finding.

---

## 6. Next step

Run `sql/forensic_timeline_validation.sql` against the client dataset (read-only, after a dry run for bytes) and fill V1's expected value from the dashboard. If V1 doesn't match, defect #2 (the time window and time zone) is the first suspect.
