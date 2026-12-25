# The Second Story ledger: ERD, keys and checks

Status, 2026-12-15:
- **Built:** the shop tables, keys and checks.
- **Loaded on GCP:** synthetic data only (section 6).
- **Proposed:** the accounts layer and the consent-only link between products. These are marked *proposed* and need the decisions in `docs/accounts/ACCOUNTS_DESIGN.md` section 9.

## 1. The story in one paragraph
Every Second Story product is a ledger. Something enters (a visit, a piece, a rand, a bank line). It moves through states, and it has to balance at the end.

The shop tracks two things, and both must reconcile:
- **Stock.** Each piece exists once, so it can be reserved, sold or returned only once.
- **Money.** Every rand in an order is accounted for in items plus delivery, and every paid cent equals the order total.

Finance does the same with a bank statement. Each transaction line belongs to a document, and the running balance must close.

The checks are not a layer on top. Each one is a constraint on a relationship in the diagram, so the diagram and the checks are the same thing drawn two ways.

## 2. The shop (built; SQLite today, PostgreSQL rehearsed, BigQuery loaded)

```mermaid
erDiagram
    SESSION ||--o{ EVENT : "emits (session_key = sha256, 20 chars)"
    SESSION ||--o{ ORDER : "places (session_id, never exported raw)"
    ITEM ||--o{ EVENT : "viewed / saved / asked about"
    ITEM ||--o| RESERVATION : "held by at most ONE order"
    ORDER ||--|{ ORDER_ITEM : "contains"
    ITEM ||--o| ORDER_ITEM : "sold at most once"
    ORDER ||--o{ PAYMENT : "attempted by"
    ORDER ||--o| FULFILMENT : "dispatched as"
    PAYMENT ||--o{ REFUND : "reversed by"
    ORDER_ITEM ||--o{ RETURN : "comes back as"
    ACCOUNT |o--o{ ORDER : "claims (proposed)"
    ACCOUNT |o--o{ SESSION : "links devices (proposed)"

    ITEM {
        string item_id PK "SSC-0001, catalog-v1"
        int price_zar
    }
    SESSION {
        string session_id PK "32 hex, httponly cookie"
    }
    EVENT {
        string event_id PK "dedupe key"
        timestamp ts "partition"
        string event_type
        string frame
        string session_key "hashed"
    }
    ORDER {
        string order_id PK "SS-xxxxxxxxxxxx"
        int subtotal
        int delivery_fee
        int total "= subtotal + fee"
        string customer_key "HMAC, BigQuery only"
    }
    ORDER_ITEM {
        string order_id PK "FK"
        string item_id PK "FK"
        int price_zar
    }
    RESERVATION {
        string item_id PK "one live hold"
        string order_id FK
    }
    PAYMENT {
        int payment_id PK
        string order_id FK
        string provider_ref "UNIQUE with provider"
        int amount_cents
        string status
    }
    REFUND {
        int refund_id PK
        int payment_id FK
        int amount_cents
        int single_approver
    }
    FULFILMENT {
        string order_id PK "FK, one per order"
        string status
        string address_arranged
    }
    RETURN {
        int return_id PK
        string order_id FK
        string item_id FK
        string status
    }
    ACCOUNT {
        uuid account_id PK "proposed"
        string email_key "HMAC, proposed"
    }
```

## 3. The ledger rules, and where each is enforced
Each rule is an equation. It is enforced where data is written, and checked again where data lands. A rule that is only checked at the end is a report, not a control.

| # | Rule | Enforced at write (code) | Re-checked in BigQuery (`db/bigquery/qa/reconcile.sql`) |
|---|---|---|---|
| L1 | `total = subtotal + delivery_fee` | `CHECK` on `orders` | `orders_subtotal_ne_items` |
| L2 | `subtotal = Σ order_items.price_zar` | `OrderBook.quote` prices every line from the catalog, never from the browser | `orders_subtotal_ne_items` |
| L3 | A piece is sold once | `reservations.item_id` PRIMARY KEY | `item_sold_twice` |
| L4 | At most one successful payment per order | partial unique index `one_paid_payment_per_order` | `paid_amount_mismatch` |
| L5 | Paid cents = `total × 100`; unpaid orders hold no paid cents | settlement compares amounts | `paid_amount_mismatch` |
| L6 | A provider callback counts once | `UNIQUE (provider, provider_ref)` | n/a (ids aren't exported) |
| L7 | Refunds ≤ what was paid, with two people or a flagged single approver | `request_refund` refuses more than paid minus already refunded; `approve_refund` needs a second person or a flagged single approver | `retail_ledger_refunds_within_paid` checks the amounts, not who approved. Fault-tested, and passes on the synthetic refunds |
| L8 | A return names an item that was actually sold | FK `(order_id, item_id) → order_items` | `retail_ledger_returns_were_sold`. Fault-tested, and passes on the synthetic returns |
| L9 | Every `order_placed` event points at a real order of the same value | event written by the order route | `order_event_mismatch` |
| L10 | Nothing lost in transit | `manifest.json` counts + `sum_total_zar` + `sum_paid_cents` | the eight count/total checks |
| L11 | One person = one key, however they type their email | `privacy.pii_key` normalises, then keyed HMAC | `distinct_customer_keys` |

## 4. Keys: what governs what
| Key | Form | Lives in | Leaves the shop as |
|---|---|---|---|
| `item_id` | `SSC-0001` | catalog | itself (public) |
| `session_id` | 32 hex, random | cookie, `orders.session_id` | `session_key` = sha256(`"ssc-session:"+id`)[:20] |
| `order_id` | `SS-` + 12 hex, random | orders and every child table | itself (not personal) |
| `payment_id`, `refund_id`, `return_id` | integer | SQLite | itself. Fine inside one store; see S-keys below |
| `event_id` | uuid4 hex | event log | itself. It is the dedupe key for backfills |
| `customer_key` | HMAC-SHA-256 of the normalised email, 32 hex | **BigQuery only**, computed at export | never reversible without `PII_HASH_KEY` |
| `account_id` | UUID | *proposed* | itself |
| `email_key` | HMAC, same as `customer_key` | *proposed* | the join between guest orders and an account |

Why `customer_key` and `email_key` are the same function: when accounts arrive, older guest orders join to the account without anyone looking at an email address. This is the backfill path below.

## 5. Across products (proposed, consent first)
Each product keeps its own identity and its own data (group rules 6–8). Products are **not** joinable by default:

- Each product hashes emails with **its own secret**. The shop uses `PII_HASH_KEY`; Just like our Finance Product would use a different one. The same person therefore gets unrelated keys in each product, and BigQuery cannot join them, even if both datasets sit in one project.
- A link between products exists only as a **consent grant**. It is created when the customer asks for it inside the product that holds the data. It covers one narrow purpose (for example, "send my affordability figure to Home Discovery"), and the customer can revoke it.
- What crosses is the **result** the purpose needs, stored with its assumptions and calculation date (for example, one monthly affordability figure). It is never raw rows, a ledger or an email address.

```mermaid
erDiagram
    SHOP_ACCOUNT ||--o{ CONSENT_GRANT : "customer authorises"
    FINANCE_USER ||--o{ CONSENT_GRANT : "customer authorises"
    CONSENT_GRANT ||--o{ SHARED_RESULT : "permits exactly"
    FINANCE_USER ||--o{ USER_SESSION : "signs in"
    FINANCE_USER ||--o{ USER_SESSION : "signs in"
    FINANCE_USER ||--o{ DOCUMENT : "uploads (file_hash = dedupe)"
    DOCUMENT ||--o{ TRANSACTION : "parsed into"
    FINANCE_USER ||--o{ RECEIPT : "uploads"
    RECEIPT |o--o| TRANSACTION : "matches (receipt_matched)"

    FINANCE_USER {
        int user_id PK "AUTO_INCREMENT today; UUID proposed"
        string username
    }
    DOCUMENT {
        int doc_id PK
        string file_hash "SHA-256 of file"
    }
    TRANSACTION {
        int id PK
        date date
        decimal amount
        decimal balance
        string category
    }
    RECEIPT {
        int receipt_id PK
        decimal total_amount
    }
    SHOP_ACCOUNT {
        uuid account_id PK "proposed"
        string email_key "HMAC with the shop's own secret"
    }
    CONSENT_GRANT {
        uuid grant_id PK
        string from_product "holds the data"
        string to_product "receives the result"
        string purpose "one narrow use"
        timestamp granted_at
        timestamp revoked_at "null while active"
    }
    SHARED_RESULT {
        uuid result_id PK
        uuid grant_id FK
        string kind "e.g. monthly affordability"
        string assumptions "and calculation date"
    }
```

The Finance ledger rule mirrors the shop's L1 and L10:
- `balance[n] = balance[n-1] + amount[n]` within a document.
- `file_hash` stops the same statement being imported twice.

As far as this read of `db_manager.py` shows, neither is enforced as a database constraint today. The balance rule is a recommended check for that repo.

A category on a transaction is a label. It does not make the line reconciled or verified (Thabang's standard). A `receipt_matched` row is the only "verified" state Finance has.

There is no shared table between products, and there shouldn't be one. What can be shared is the group's **way of working**: the same hashing standard (keyed HMAC, S6), the same consent pattern, and later one sign-in service once the domain and Workspace exist. That is the domino. Shared sign-in says *who you are*; it does not open another product's records. Each product still decides, through a grant, what you have allowed it to send.

Within the shop, `customer_key` and the proposed `email_key` stay the same function, so guest orders can join a shop account (section 4). That join stays inside one product.

## 6. Validation, backfill and QA/QC as part of the flow
```
write ──► SQLite constraints (L1–L8)        rejects bad rows at the door
   │
export ─► scripts/export_bigquery.py        allow-listed columns, hashing, quarantine bad events,
   │                                          dedupe by event_id, manifest with counts + control totals
load ───► BigQuery                          schema from db/bigquery/*.json; events partitioned by DATE(ts),
   │                                          require_partition_filter = TRUE (a query with no date filter is refused)
reconcile ► db/bigquery/qa/reconcile.sql    16 got/want checks; any FAIL = run not trusted
   │
backfill ► reload one day: events$YYYYMMDD --replace   idempotent, the partition is replaced whole and never appended twice
```

**What ran on GCP, 2026-12-15** (project `gtm-5vw2v855-zgezz`, dataset `ssc_shop_synthetic`, region `africa-south1`):
- **Data.** A synthetic run made by driving the real app: 3 fake shoppers at example.com and 3 browse-only visitors, with 37 events, 3 orders (R2 180), 2 paid (184 000 cents) and 2 fulfilments. One shopper typed their email in two different ways, and it still produced one `customer_key`.
- **Loading.** Tables were created with `CREATE TABLE … AS SELECT` from the export lines, with schemas taken from `db/bigquery/*.json`.
- **Reconciliation.** `reconcile.sql`: **16/16 PASS**.
- **Refunds and returns, added 2026-12-24.** 3 refunds (R180 complete, R300 requested, R890 rejected) and 2 returns (one restocked, one received), made with the shop's own refund and return functions in a throwaway database, then inserted by hand. They carry nearly the same timestamp, and their `refund_updated` and `return_updated` events were not added. `reconcile.sql` now expects 3 and 2.
- **Partition guard.** Querying `events` without a date filter was refused, as designed.
- **Labels and expiry.** Every table has the label `data_class=synthetic`. The six order tables expire on 2027-02-13. The `events` table shows no table expiry. Treat it as a cleanup item.

**Not yet verified:**
- the `bq load … events$YYYYMMDD --replace` command that the export prints. This session had no `gcloud` login.
- the backfill path end to end.
- scheduled runs.
- refund and return events in BigQuery, and refunds and returns loaded by the export itself.
- the sandbox-versus-billing status of the project.

## 7. Phase 3 key note (S-keys)
Integer ids (`payment_id` and the others, and Finance's `user_id`) are safe inside one database. They clash when two stores or two products meet. Before any second shop or merge, either:
- move them to UUIDs, or
- always export them as `(source, id)` pairs.
