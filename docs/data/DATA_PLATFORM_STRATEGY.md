# Data platform strategy: PostgreSQL for the shop, BigQuery for learning

Status: **actions 1–3 done and proven (2026-12-15); actions 4–7 wait on the decisions at the end.**
A strategy here means three things: what is true now (diagnosis), the one guiding policy, and actions that follow from it. Each action has a proof.

## 1. Diagnosis: what is true now
Read from the code, not assumed:

- **Two stores.** The shop's operational truth is one SQLite file (`data/store.db`, 7 tables: orders, order_items, reservations, payments, refunds, fulfilments, returns). Behaviour is an append-only JSONL event log (`data/events/`, schema `events-v1`).
- **The rules that matter are database constraints, not code:**
  - one reservation per piece (no double sale);
  - one paid payment per order;
  - total = subtotal + delivery;
  - one open return per sold item.
- **Concurrency.** `BEGIN IMMEDIATE` serialises writers. That is correct on one machine and impossible across several.
- **Volume is not the problem.** The catalogue is 12 synthetic items. Nothing here is slow.
- **The real limits:**
  1. A SQLite file can't be shared by more than one server, or survive a host that wipes its disk (e.g. Cloud Run), so the shop can't be hosted the modern way as it is.
  2. Questions such as which journey step loses people, which WhatsApp touchpoint converts, and which language people ask in are answered today by scripts over files, one machine at a time.
- **Group stack.** Finance uses MySQL; Home Discovery writes CSV/JSONL shaped for BigQuery. The Phase 3 standards (proposed) name JSONL → BigQuery and cost governance (S9).

## 2. Guiding policy
**One transactional database is the shop's truth (PostgreSQL). BigQuery is where we learn. Data flows one way, shop → BigQuery, never back. Personal data never leaves the shop.**

What follows from that, and what we therefore **don't** do:
- BigQuery comes first. It is cheap (batch loads, no streaming), it can't break a sale, and it starts paying back now.
- PostgreSQL is proven now but switched on only when the shop is hosted for real. Until then SQLite stays, and running Cloud SQL for an unhosted shop would cost money for nothing.
- Every move is reversible:
  - a copy is all-or-nothing;
  - totals are reconciled before anything is trusted;
  - the old store stays readable for rollback.
- **No PII in BigQuery** (POPIA). Columns leave the shop only from an allow-list. Session ids are one-way hashed. Free text stays home.

## 3. Actions

### Done today, with proof
| # | Action | Proof |
|---|---|---|
| 1 | **PostgreSQL schema** `db/postgres/001_orders.sql`: the 7 tables with every guard kept as a constraint, real types (`timestamptz`, identity ids), own `shop` schema, creates only | `test_postgres_schema_has_exactly_the_sqlite_columns` fails if the two schemas drift |
| 2 | **Rehearsal** `scripts/pg_rehearsal.py`: copies a SQLite shop into an empty PostgreSQL in one transaction, then reconciles rows, NULLs per column and money; probes each guard; races two checkouts for one piece | Ran on PostgreSQL 16: 21 rows across all 7 tables. The double sale, second paid payment and total mismatch were each refused by their named constraint; the second checkout waited 1.3 s, then was refused. Now runs in CI on every push (`tests.yml` Postgres service). |
| 3 | **BigQuery export** `scripts/export_bigquery.py` + schemas in `db/bigquery/`: events per UTC day (loaded by replacing that day's partition, so re-runs never double-count), snapshots of the 7 tables from an allow-list, and a manifest with totals to reconcile after loading | Tests show no name, email, phone, session id, note or tracking ref in the output; every row fits its schema; the same input gives the same files; the ledger balances (read = exported + quarantined + duplicates) |

The rehearsal also caught two real bugs before they could hurt:
- NULLs were arriving as empty text;
- a probe reference could collide with a real payment.

### Next
| # | Action | Needs | Proof it worked |
|---|---|---|---|
| 4 | **Stand up BigQuery:** dataset `ssc_shop`, load one export of synthetic data with the printed `bq load` commands, then reconcile the manifest totals with a query | GCP project id + your OK to send data to Google Cloud | BigQuery's order count and `SUM(total)` equal the manifest |
| 5 | **Teach the shop to speak PostgreSQL:** `OrderBook` reads `DATABASE_URL`, SQLite stays the default. Changes: `?` → `%s`; `lastrowid` → `RETURNING`; `BEGIN IMMEDIATE` → a transaction plus `SELECT … FOR UPDATE` where a check and a write must happen together (refund limits, settling payments); timestamps returned as ISO text | Your OK to add **psycopg** (the standard PostgreSQL driver for Python) | The whole test suite passes twice in CI, on SQLite and on PostgreSQL |
| 6 | **Daily learning loop:** the export + load runs once a day where the shop runs; the validator warns if a day is missing or totals don't reconcile | Action 4, and where the shop is hosted | A missed day raises an alert email |
| 7 | **Cutover** (only when the shop is hosted): announce a quiet window, back up `store.db`, run the rehearsal on the real file into the new database, reconcile, switch `DATABASE_URL`, keep the SQLite file read-only for 30 days | Hosting decided; Cloud SQL cost accepted | Rehearsal PASS on the real data, then a real order placed and refunded on the new database |

## 4. Decisions only you can make
1. **GCP project and billing owner** for Second Story, and who else gets access (Kamo).
2. **Region.** Johannesburg (`africa-south1`) keeps data in South Africa. *Unverified:* that BigQuery and Cloud SQL are both offered there; check in the console before creating anything.
3. **When the shop gets hosted.** That date is the trigger for actions 5 to 7. Before it, SQLite is the right tool.
4. **psycopg** as a new dependency (action 5).

## 5. Verified, assumed, unknown
- **Verified here:** the schema, the copy, the reconciliation, the guards and the race, on PostgreSQL 16.15; the export's privacy and schema fit; all tests (216 passed, plus the rehearsal with a live database: 7/7).
- **Assumed:** the `bq load` commands work as printed. They follow the bq CLI's documented flags but have **not** been run against a real project. Loading into a day partition (`events$YYYYMMDD`) may need the table created first; action 4 settles this.
- **Unknown:** prices for Cloud SQL and BigQuery in our region, and whether the shop will run on Cloud Run, a VM or elsewhere.
