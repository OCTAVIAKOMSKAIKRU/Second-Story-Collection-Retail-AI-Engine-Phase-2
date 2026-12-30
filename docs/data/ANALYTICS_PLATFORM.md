# Second Story analytics platform: endpoints, security and Dataform

**Status (2026-12-22):**
- **Built and verified end to end in BigQuery:** the retail tables and checks, in project `gtm-5vw2v855-zgezz` (production, decided 2026-12-22), from the synthetic export. 17/17 checks pass, and every column has a description (section 6).
- **Removed 2026-12-30:** the four empty `ssc_finance_*` datasets reserved here on 2026-12-22. Finance builds `finance_*` in its own project (Finance repo `warehouse/`).
- **Designed, not built:** the embedded-analytics endpoint, service accounts, Dataform repository and schedule in GCP, budget alert, CMEK.
- **Waiting on you:** the decisions in section 9.

It builds on what is already on `main`:
- `docs/data/DATA_PLATFORM_STRATEGY.md`: the policy. The shop is the truth; BigQuery is where we learn; no PII leaves.
- `docs/data/ERD.md`: the ledger rules L1 to L11.
- `docs/standards/PHASE3_DATA_ENGINEERING_STANDARDS.md`: standards S1 to S14 and the query checklist.

This page doesn't repeat them.

## 1. The shape, in one picture

```
 product (shop, Finance, Home Discovery)
   │  E1  allow-listed export, keyed HMAC on any person            (inside the product's own host)
   ▼
 ssc_<product>_raw        loaded, never edited by hand              E2  load job, loader identity
   │  E3  Dataform, its own identity, runs once a day
   ▼
 ssc_<product>_core       users · sessions · events (one definition each, S10)
   │
   ▼
 ssc_<product>_marts      small, aggregate, no keys                 E4  read by the product's backend only
   │                                                                 E5  the product's own signed-in page
   ▼
 in-product dashboards (embedded analytics)
 ssc_<product>_assertions failing rows from every check (S2, S7)
```

**One rule above the others:** a browser never talks to BigQuery. Dashboards ask their own product's backend. The backend asks BigQuery for a mart, with an identity that can read marts and nothing else.

## 2. Endpoints: every place data crosses a boundary

| # | From → to | Who is calling | Can do | Carries | In transit | Built? |
|---|---|---|---|---|---|---|
| E1 | shop database → export files | `scripts/export_bigquery.py` on the shop's host | read the shop DB (opened read-only) | allow-listed columns; `customer_key` = HMAC(email); `session_key` = hash(session) | local disk | **yes** |
| E2 | export → `ssc_retail_raw` | **loader** service account (`retail-loader`) | write raw tables only (`bigquery.dataEditor` on that one dataset) + run jobs (`bigquery.jobUser`) | the export files | TLS (Google APIs accept HTTPS only) | the command is printed; first real load was by hand (ERD §6) |
| E3 | raw → core/marts/assertions | **Dataform** service account | read raw; write core, marts, assertions | SQL only, nothing leaves Google Cloud | inside BigQuery | **code yes, GCP setup no** |
| E4 | marts → product backend | **embedded-analytics reader** service account, one per product | read that product's marts only (`bigquery.dataViewer` on `ssc_<product>_marts`) + run jobs | aggregates | TLS | no |
| E5 | product backend → signed-in browser | the product's own session (shop: account cookie, `docs/accounts/ACCOUNTS_DESIGN.md`) | see the dashboards its role allows | chart data (JSON) | TLS | no |
| E6 | people → BigQuery console | named Google accounts | owner: Thabang; who else reads marts is your call (§9) | anything they query | TLS | partly (project exists) |

### Rules for every endpoint
1. **No key files.**
   - A service account authenticates as the place it runs: attached to Cloud Run, or through Workload Identity Federation from GitHub Actions.
   - Turn on the organisation policy `iam.disableServiceAccountKeyCreation`, so nobody can download a key that later leaks.
2. **One identity per job, least privilege.**
   - The loader can't read marts.
   - The dashboard reader can't read raw or core.
   - Dataform can't change IAM.
   - Rights are granted on a dataset, not the whole project, except `jobUser`, which only lets an identity run jobs.
3. **Encryption in transit.**
   - Every call to Google APIs is HTTPS.
   - Our code uses Google's client libraries or `bq`, which check certificates.
   - Never turn certificate checks off to get past an error (Mamba §7).
4. **Encryption at rest.**
   - BigQuery encrypts all stored data by default with Google-managed keys. That is on today, at no cost.
   - Customer-managed keys (CMEK, Cloud KMS) add control: we can revoke the key and every table becomes unreadable. They also add a monthly key cost and one more thing that can break a run.
   - Recommendation: default keys now. Decide on CMEK (section 9) before real customer data, or sooner if a client contract asks for it.
5. **Encryption before it leaves.**
   - Personal data never reaches BigQuery: E1 is the control.
   - Emails become `customer_key` with a keyed HMAC. `PII_HASH_KEY` stays with the product, in Secret Manager when hosted, never in BigQuery.
   - Without the key, BigQuery holds nothing that can be turned back into a person.
6. **Products stay apart.**
   - Each product has its own datasets, its own reader identity and its own HMAC key. A Finance key and a shop key for the same person don't match (ERD §5).
   - A join across products needs a consent grant, never a shared table.

### The embedded-analytics endpoint (E4 + E5), when it is built
- **One route per dashboard.**
  - Example: `GET /insights/funnel?from=2026-12-01&to=2026-12-22`.
  - The backend checks that the signed-in user's role may see it, then runs a **parameterised** query (`@from`, `@to`). SQL is never built from request text (injection).
- **Every query from the backend sets limits.**
  - `maximumBytesBilled`, so a bad query fails instead of costing money.
  - A job timeout.
  - Job labels `product=shop, endpoint=funnel`, so cost can be traced to a screen.
- **Marts only, aggregates only.** A slice that could point at one person (a count under 5 for an item, a day or a language) is shown as "fewer than 5". That rule lives in the endpoint, next to the role check.
- **Repeat requests are served from a short cache**, per route and date range (BigQuery also reuses identical results for about 24 hours at no charge). A rate limit stops one user from running up costs.
- **Audit.** BigQuery writes data-access audit logs for queries. *Verify in the console that they're on for the project.* The endpoint's own log records route, role and row count, never the result.

## 3. Datasets, names and labels

**One namespace per product.** No product's build can write into another's:

| Product | Repo | Datasets | Tables |
|---|---|---|---|
| Retail (the shop) | Retail AI Engine (this repo) | `ssc_retail_raw`, `ssc_retail_core`, `ssc_retail_marts`, `ssc_retail_assertions` | `retail_*` |
| Finance | Finance MVP | `finance_raw`, `finance_core`, `finance_marts`, `finance_assertions`, in **its own GCP project** (Finance repo `warehouse/`, decided 2026-12-22; project not created yet) | `finance_*` |
| Home Discovery | Home Discovery Tool | `homes_raw`, `homes_core`, `homes_marts`, `homes_assertions`, in this project (built 2026-12-22 by that repo) | `homes_*` |
| Across products | none yet | proposed: `ssc_group_marts`, counts by day only (`CROSS_PRODUCT.md`) | `group_*` |

- **`ssc_finance_*` was deleted on 2026-12-30, with Thabang's yes.**
  - Why it went: I reserved these four datasets on 2026-12-22, before reading the Finance repo. That repo plans its own project, because of standard S1: real Finance data must not share a project with synthetic data, and this project holds `ssc_shop_synthetic`. Its code writes `finance_*`, never `ssc_finance_*`, on `main` and on all three open branches.
  - The check before: all four datasets had no tables and no grants beyond the project defaults. They were dropped with `RESTRICT`, which refuses to drop a dataset that isn't empty.
  - Still yours to decide: the Finance runbook marks "a new project for Finance only" as proposed. Deleting these datasets doesn't settle it either way.

- **`ssc_shop_*` is not ours.** Another Dataform project, "second-story-warehouse", built `ssc_shop_core`, `ssc_shop_marts` and `ssc_shop_assertions`, plus `raw_spend`. Its shop tables and views were dropped on 2026-12-24, when Retail became the only owner of the shop's tables; the three datasets remain, empty. This repo never writes there. The check below fails the build if anything points at those datasets.
- **Enforced on every push:** `scripts/check_dataform.py`, run by `tests/test_dataform_naming.py` and the CI job "dataform". It fails the build if:
  - a table or check is outside `ssc_retail_*` or its name lacks `retail_`;
  - a table has no description, no column descriptions, or lacks the `product` and `managed_by` labels;
  - a source is read from anywhere other than `vars.raw_dataset`.
- **Retail, today:**

  | Dataset | Written by | Read by | Holds |
  |---|---|---|---|
  | `ssc_retail_raw` (empty; source today is `ssc_shop_synthetic`) | loader | Dataform | the export, as loaded |
  | `ssc_retail_core` | Dataform | Dataform, Thabang | `retail_events`, `retail_sessions`, `retail_users` |
  | `ssc_retail_marts` | Dataform | embedded reader, named staff you approve | `retail_daily_funnel`, `retail_assistant_daily` |
  | `ssc_retail_assertions` | Dataform | Thabang | one view per check; an empty view means it passed |

- **Readable in the console:** every dataset, table, column and check view has a plain description.
- **Labels:** `product`, `layer`, `repo`, `managed_by=dataform`, and `served=embedded` on marts. `data_class=synthetic` stays on until real exports replace the synthetic source. Billing reports can group cost by these.
- **No automatic deletion:** the `ssc_retail_*` datasets have no table or partition expiry. `ssc_shop_synthetic` keeps its 60-day expiry.
- **Region:** `africa-south1` (Johannesburg), so data stays in South Africa.

## 4. Users, sessions and events: one definition each (S10)
| Model | One row is | Key | Definition |
|---|---|---|---|
| `retail_events` | one event | `event_id` | The raw event, de-duplicated on `event_id` (a reloaded day can't double-count). It is placed in its visit. Webhooks (`webhook_received`/`rejected`) are `is_system` and never join a visit. Staff events have no browser and no visit. |
| `retail_sessions` | one **visit** | `session_id` = `browser_key-0001` | Events from one browser with less than **30 minutes** between them (`session_gap_minutes`). `browser_key` is the 30-day shop cookie, hashed: one browser, not one visit. That's why visits are cut by the gap. |
| `retail_users` | one **buyer** | `user_key` = `orders.customer_key` | A user exists only once they place an order. Anonymous browsers are never stitched into people. A browser links to a buyer only through an order it placed. |

**Metrics, defined once:**

| Metric | Definition | Where |
|---|---|---|
| Engaged visit | 2 or more page or product views, or any cart, chat, WhatsApp, checkout or order event | `retail_sessions.is_engaged` |
| Conversion | visits that placed an order ÷ all visits | `retail_daily_funnel.conversion_rate` |
| Paid value | totals of orders placed that day and paid by now, before refunds | marts and `retail_users` |
| Low confidence | assistant answers below 0.25, the same threshold as `scripts/events_report.py`, so the alert and the dashboard agree | `retail_assistant_daily` |
| Repeat buyer | 2 or more paid orders | `retail_users.is_repeat_buyer` |

**Duration:** last event minus first event. A one-event visit is 0 seconds, because time on the last page isn't observable. The dashboard must say so rather than call it bounce time.

## 5. How the queries are written (Thabang's method, applied)
The query checklist (standards §4) and the forensic method (`QUERY_REVIEW_FORENSIC_TIMELINE.md` §4), in these models:

- **Universe first.** `retail_events` is the one population. Sessions, users and marts all read from it or from the orders snapshot, never from raw a second way.
- **Deterministic.** Every window orders by `ts, event_id`. Every "pick one" (landing and exit frame) is `ARRAY_AGG(... ORDER BY ... LIMIT 1)`. The same data always cuts the same visits (S8).
- **Time stated.** Raw `ts` is UTC. Days are South African time (`Africa/Johannesburg`), and that's the partition.
- **Unknown isn't zero.** `conversion_rate` is NULL on a day with no visits. A one-event visit's duration is 0 and labelled as such.
- **Reconcile, then monitor the impossible:**
  - `retail_ledger_order_totals` (L1, L2)
  - `retail_ledger_paid_amounts` (L4, L5)
  - `retail_ledger_piece_sold_once` (L3). It now allows a resale after a restocked return or a cancelled order, which the original `reconcile.sql` check would have flagged.
  - `retail_ledger_refunds_within_paid` (L7) and `retail_ledger_returns_were_sold` (L8). Both were gaps in the ERD.
    - Made stricter on 2026-12-24 and replaced in BigQuery the same day. Refunds: also a refund against another order's payment, and an amount that is missing, zero or negative. Returns: also an unpaid order, and the same piece returned twice.
    - `scripts/dataform_fault_test.py` runs both against made-up good and bad rows: in SQLite on every push, and in BigQuery by hand.
  - `retail_behaviour_meets_money` (L9)
  - `retail_funnel_matches_sessions`: the dashboard agrees with core.
  - Added 2026-12-24 and created in BigQuery the same day (views only, no table was rebuilt):
    - `retail_orders_have_one_event` (L9 from the order's side): every order has exactly one `order_placed` event.
    - `retail_event_types_known`: no event type outside `store/events.py`.
    - `retail_source_matches_core` (L10): events, orders and paid rand are equal in the export, core and the dashboard.
    - `retail_ledger_order_totals` and `retail_behaviour_meets_money` now fail on a missing amount. Before, a NULL passed.
- **Proof next to the figure** (rules P2 and P3 of the warehouse standard). Built in BigQuery on 2026-12-24 (two marts and their row checks).
  - The confirmation query reports each check as "0 violations out of N", with `PASS`, `FAIL` or `NOT TESTED` (N is 0, so the check proved nothing).
  - Three columns must always be 0, and the row checks fail if they aren't or are missing: `retail_daily_funnel.paid_recon_cents` (paid orders against payments), `retail_daily_funnel.orders_unmatched` (orders without exactly one `order_placed` event) and `retail_assistant_daily.questions_recon` (questions against the raw export).
  - They are for reviewers. A dashboard endpoint must name the columns it reads, never `SELECT *`.
  - An order placed while an export runs can count as unmatched until the next export.
  - **Known limit:** the shop's schema allows the order status `fulfilled`, but no code sets it. If it is ever used, those orders leave paid value and fail the paid checks, so update both first.
- **Pseudonymised output.** No model outputs an email, name, phone, chat text or raw session id.

## 6. What was verified, 2026-12-22
| Check | Result |
|---|---|
| `dataform compile` (CLI 3.2.1, installed outside the repo) | 22 actions: 5 tables, 17 assertions, no errors |
| All models + 17 checks run **read-only** on `ssc_shop_synthetic` | **17/17 checks: 0 failing rows.** 37 events → 6 visits → 2 buyers. That matches the synthetic run: 6 browsers, 2 distinct customer keys (ERD §6). Billed 60 MiB: BigQuery's 10 MB minimum for each of the 6 raw tables read (3,952 bytes actually processed). |
| Session fixture with known answers (S14) | Gap at 29:59 stays one visit, 30:00 starts a new one. Tied timestamps are ordered by `event_id`. A webhook and a staff event make no visit. A 21:59 UTC event is dated by its South African day. All as expected. |

**How it was run:** the compiled SQL with each model inlined as a CTE, before any tables existed. The built-in uniqueness and row checks were run in an equivalent combined form, not byte-for-byte as Dataform emits them.

**The build, later the same day (2026-12-22):**

| Step | Result |
|---|---|
| Datasets | `ssc_retail_raw/core/marts/assertions` (and the reserved `ssc_finance_*`, deleted 2026-12-30) created in `africa-south1`, with descriptions and labels and no expiry. Confirmed by reading their settings back. |
| Tables | `scripts/dataform_build_sql.py` turned the compiled graph into SQL. It produces exactly the SQL that ran (compared statement by statement). 5 tables built, then 17 check views. |
| Confirmation (`db/bigquery/qa/retail_dataform_checks.sql`, read-only) | **17/17 checks: 0 rows. 0 of 75 columns without a description.** 37 events, 6 visits, 2 buyers. Paid R1 840 three ways: buyers table, dashboard table, and the payments snapshot (= 184 000 paid cents in `reconcile.sql`). |
| Naming check | `scripts/check_dataform.py --compiled`: passes. Its tests prove it fails on a wrong dataset, `ssc_shop_*`, an unprefixed table, missing labels, and a target in another project. |

- **Why not a real `dataform run`:** this session has no Google Cloud sign-in, only the BigQuery connector. The generator issues the same statements by hand.
- **One problem hit and fixed:** setting each column's description in its own statement hit BigQuery's limit on table-metadata updates. The generator now sets all of a table's column descriptions in one statement.

**To rebuild** (until the Dataform schedule exists), run each command, then run the two SQL files in BigQuery in order, then the confirmation query:

```bash
dataform compile dataform --json > graph.json
```
```bash
python scripts/check_dataform.py --compiled graph.json
```
```bash
python scripts/dataform_build_sql.py graph.json build/
```

**Written, not switched on:** a daily read-only run of the confirmation query from GitHub Actions, with an email on a problem ([WAREHOUSE_CHECKS.md](WAREHOUSE_CHECKS.md)).

**Not verified:**
- a `dataform run` from a GCP Dataform repository;
- the GCP Dataform repository, release and workflow configs, and service accounts;
- whether Dataform is offered in `africa-south1`. *Check before creating; if it isn't, the repository needs a supported region in the same multi-region policy, which needs a decision.*

## 7. Cost (cloud optimisation, S9)
- **Full rebuild, on purpose.** The core tables rebuild in full each run. That's correct by construction and costs almost nothing at this size.
  - **Switch rule:** when a run's dry-run passes 10 GB, or it runs longer than 10 minutes, make `retail_events` incremental with a 3-day lookback, and rebuild only the visits that touch that window.
  - Don't add incremental complexity before it pays.
- **Partitions and clusters.**
  - Raw `events` refuses any query without a date filter (`require_partition_filter`).
  - Core and marts are partitioned by South African day and clustered on what the dashboards filter by.
- **Dashboards read marts.** A dashboard reads a mart of one row per day, not millions of events. Results are cached.
- **Hard ceilings:**
  - a project budget with alerts at 50, 90 and 100%;
  - a BigQuery custom quota on query bytes per day;
  - `maximumBytesBilled` on every scheduled and endpoint query.
- **A weekly look at what cost what,** grouped by the labels in section 3. Run it read-only, by hand:

  ```sql
  -- Grain: one row per label value per day, last 7 days. Read-only; reads job metadata, not data.
  SELECT DATE(creation_time, 'Africa/Johannesburg') AS day,
         (SELECT value FROM UNNEST(labels) WHERE key = 'product') AS product,
         COUNT(*) AS jobs, ROUND(SUM(total_bytes_billed) / POW(1024, 3), 2) AS gib_billed
  FROM `region-africa-south1`.INFORMATION_SCHEMA.JOBS_BY_PROJECT
  WHERE creation_time >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 7 DAY)
  GROUP BY day, product ORDER BY day DESC, gib_billed DESC
  ```

  *Not run yet.* It needs permission to read job metadata.
- **Retention is a decision, not a default.**
  - The synthetic raw `events` table has a **60-day partition expiry**: events older than 60 days are deleted. That is fine for test data.
  - For real data, set retention from the POPIA retention answer (S6). A silent expiry would lose history that the reconciliation relies on.

## 8. Meridian
You asked for this to follow the Meridian methodology and the cloud-optimisation document you took part in. **I couldn't find either.** I searched this repo and your Notion workspace, and found nothing for "Meridian".

So nothing here claims to follow it. Share the document, or the points that matter, and section 7 will be aligned to it.

(Google also publishes an open-source marketing-mix model called Meridian. It measures media effect on sales, not cloud cost, so I haven't assumed that's what you meant.)

## 9. Decisions only you can make
1. **Production project: decided.** It is `gtm-5vw2v855-zgezz` (2026-12-22). On 2026-12-30 Thabang chose to **keep it there**, although the ID suggests it was auto-created for the Tag Manager container GTM-5VW2V855. If that container is ever deleted, check first that this project isn't deleted with it.
   **Next shape (decided 2026-12-30):** one project per product, on one billing account. Finance gets its own project now; Retail and Home move once, when the Workspace organisation exists. The plan and steps are in `DOMAINS_AND_WORKSPACE.md` §3.
2. **The remaining GCP pieces:** the service accounts, the Dataform repository, and the nightly release and workflow configs. They are written as Cloud Shell steps in `DATAFORM_GCP_SETUP.md`, not run yet. CI makes the `dataform-release` branch (decided 2026-12-30). Still open there: what happens if `africa-south1` doesn't offer Dataform.
3. **Budget alert and hard caps: done by Thabang** (reported 2026-12-30; amounts not recorded in the repo). Design: the budget alert is in `WAREHOUSE_CHECKS.md` step 1. The caps are in `DATAFORM_GCP_SETUP.md` § Hard cost caps:
   - Per dataset: not possible.
   - Per product: by each product's own accounts and the per-user daily quota.
   - Per project: the project daily quota.
   - Per query: `maximumBytesBilled`.
   - The amounts proposed were 10 GiB a day per identity and 50 GiB a day for the project; the ones actually set are yours to record.
4. **CMEK now or later** (section 2, rule 4).
5. **Dashboard front end:** charts built into each product (full control, no extra licence), or an embedded BI tool (faster, but adds a vendor that processes data). Either way, E4 stays the only door to BigQuery.
6. **Retention** for real events (section 7).
