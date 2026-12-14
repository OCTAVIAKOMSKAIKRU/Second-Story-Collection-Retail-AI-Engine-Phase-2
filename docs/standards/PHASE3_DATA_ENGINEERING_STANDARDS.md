# Phase 3 Data & Analytics Engineering Standards

**Status:** Proposed. None of this is implemented in this repository yet. Section 5 shows how far the current code is from it.
**Applies to:** every Second Story product that collects, transforms or loads data: Retail AI Engine, Home Discovery, Finance MVP, and client analytics work done under the group.
**Related:** Home Discovery's `docs/PHASE3_DATA_STANDARDS.md` (v0.1, 13 Dec 2026) came first and covers caching, metric honesty and incident history in more depth. `PHASE2_ALIGNMENT_AUDIT.md` §6 recommends merging the two docs.
**Parent standard:** Mamba ("Understand the system. Protect the data. Make the right change. Verify the result. Report the truth.")

---

## 1. Mamba, translated for data

| Mamba rule | What it means for a pipeline or a query |
|---|---|
| Understand before changing | Profile the source before you load it: row counts, null rates, key uniqueness, time zone, and what one row represents. |
| Preserve working functionality | Backfills and reruns never overwrite data that is in use until the new version has passed its checks. |
| Smallest reliable change | Change one stage at a time. A parser fix doesn't come bundled with a schema change. |
| Protect existing data | The raw layer is append-only. Anything derived can be rebuilt from raw. |
| Test real behaviour | Reconcile against an independent number (a dashboard, the source system, last week's run), not against a sample you looked at. |
| Report the truth | Every run writes a log, and the log must add up. A run that loaded 0 rows is reported as a failure, not as a success with nothing to do. |

---

## 2. The six standards you named

Each standard has a **rule**, a **minimum implementation** and **evidence of done**. If you can't produce the evidence, the work isn't done.

### S1. Parsing: effective and timely

**Rule:** Data is parsed into a declared schema, by a versioned parser, within an agreed freshness window.

Minimum implementation:
- **Three layers.** `raw` holds the payload as received: append-only, never edited. `staged` holds it parsed and typed. `curated` holds business-ready tables. A parser bug must never destroy the raw payload.
- **Every parsed row carries** `run_id`, `parser_version`, `source_name`, `ingested_at` (UTC) and `source_event_at` (with its time zone stated).
- **JSON and regex extraction** (the `REGEXP_EXTRACT(TO_JSON_STRING(...))` pattern) gets labelled `heuristic` in the column name or the docs, and the run reports its hit rate. If the hit rate falls below the agreed threshold, the run fails instead of returning NULLs silently.
- **A freshness SLO per table**, written down. Example: "events visible in curated within 2 hours of creation". Timely means a number, not a feeling.

Evidence: a schema file per table, a parser version in each row, and a freshness check that alerts when it fails.

### S2. Validate

**Rule:** Nothing reaches `curated` until it passes gates. A failed gate quarantines the rows. It never drops them silently.

Gate types, in order:
1. **Schema:** required columns exist with the right types.
2. **Completeness:** null rate per required column is under its threshold.
3. **Uniqueness:** the declared primary key is unique.
4. **Validity:** values fall within their domain (enum values, non-negative amounts, timestamps not in the future).
5. **Referential:** foreign keys resolve. Unresolved rows go to quarantine with a reason.
6. **Business rules:** for example, "a voucher is issued only after a successful code entry". A rule is only written as a gate once the business owner has confirmed it. Until then it's a monitored hypothesis.

Evidence: gate results stored per run, with counts passed, quarantined and failed.

### S3. Log

**Rule:** Every run writes one run-log row, and the row must balance.

```
rows_read = rows_loaded + rows_quarantined + rows_rejected + rows_deduplicated
```

If it doesn't balance, the run failed, whatever the exit code says. This is the pattern Home Discovery already uses (`balanced: True`, `stop_reason`, `gate_problems`). Reuse that schema rather than inventing a new one.

Required fields: `run_id`, `pipeline`, `started_at`, `finished_at`, `outcome` (`success` | `rejected` | `failed` | `partial`), the counts above, `balanced`, `stop_reason`, `parser_version`, `bytes_processed` (for BigQuery), and `triggered_by` (`schedule` | `human` | `agent`).

Never in the log: raw user text, emails, phone numbers, voucher codes, credentials, or full request payloads.

### S4. Anomaly detection

**Rule:** Each curated table has named monitors, each with a threshold, an owner and an action.

| Monitor | Example signal | Default action |
|---|---|---|
| Volume | today's rows fall outside ±3 robust deviations of the trailing 28-day median for the same weekday | alert, don't publish |
| Freshness | the newest `source_event_at` is older than the SLO | alert |
| Distribution | the share of a category moves by more than X percentage points | alert, review |
| Join health | the metadata join miss rate (for example, `activity_label IS NULL`) goes above X% | fail the run |
| Model confidence | the share of chatbot predictions under the 0.75 threshold goes up week on week | review the intents |
| Business impossibles | a voucher issued with no successful code entry; negative dwell time; more than one voucher per session | quarantine, alert |

Start with fixed thresholds. Move to statistical ones only once you have 8 or more weeks of history. A monitor with no owner gets deleted.

### S5. Backfill

**Rule:** A backfill is a planned change to data people may be using. It follows the database-change rules in Mamba section 6.

1. **Scope:** state the date or partition range, the tables affected, and the reason.
2. **Dry run:** BigQuery `--dry_run` for bytes, plus the expected row counts per partition.
3. **Write-audit-publish:** write to a staging table, run every S2 gate and an S7 reconciliation against the current version, then swap partitions in one transaction (`MERGE`, or `CREATE OR REPLACE TABLE ... PARTITION` scoped to the range).
4. **Idempotent:** running the same backfill twice gives the same result. Use `MERGE` on the primary key. Never append blindly.
5. **Rollback:** keep the previous version (a time-travel window or a snapshot table) until the new one has been checked.
6. **Approval:** any backfill of production data needs Thabang's explicit approval, with steps 1 and 2 attached.

### S6. Governance and privacy (POPIA)

**Rule:** Collect the minimum, protect what you keep, and delete it when its purpose ends.

- **Classify every column** as `public`, `internal`, `personal` (email, phone, name, free-text chat) or `restricted` (voucher codes, payment references, anything redeemable for value).
- **Personal data** is pseudonymised at the `staged` layer. Use a keyed hash (HMAC-SHA256, with the key in Secret Manager, never in SQL or the repo). Plain unsalted SHA-256 of an email can be reversed by a dictionary attack.
- **Restricted data** (voucher codes) never appears in an analytical output. Show `voucher_id` or the last 4 characters instead. An export that pairs emails with live voucher codes amounts to a fraud kit.
- **Free text** (chat queries, form fields) is assumed to contain personal data until it has been scrubbed. Strip emails, phone numbers and SA ID-number patterns before logging.
- **Purpose and retention per table**, written down. Example: "chat queries: improve intent model; retained 12 months; then aggregated."
- **Access:** service accounts with least privilege. Analysts query authorised views, not raw tables. No personal data in sample files, screenshots, commit history or comments. That includes a commented-out `WHERE email LIKE '%name%'`.
- **Subject requests:** you can find and delete one person's data by their pseudonymous key.

---

## 3. Are we missing any standards? Yes, eight.

Your list covers the pipeline's mechanics. These cover correctness over time, money and trust. Each one traces back to a Mamba rule.

| # | Standard | Why your list doesn't cover it | Mamba root |
|---|---|---|---|
| S7 | **Reconciliation and parity** | Validation checks rows against rules. Reconciliation checks totals against an independent truth, like the client dashboard or the source system. Your PEP query's stated goal is "Dashboard Parity", yet nothing in it measures parity. | Test real behaviour |
| S8 | **Determinism and reproducibility** | The same query on the same data must return the same answer. Ties in `LEAD`/`ORDER BY`, `MAX()` picking an arbitrary row, and unseeded model training all break this. | Report the truth |
| S9 | **Cost governance** | On BigQuery, a correct query can still be a bad one. Require partition filters, `maximum_bytes_billed` on scheduled jobs, and a dry-run estimate on anything over 10 GB. | Protect the business |
| S10 | **Metric definitions (one source of truth)** | "Conversion", "engaged session" and "dwell time" each get one written definition and one SQL implementation that everything reuses. Otherwise two dashboards disagree and nobody knows which is right. | Respect existing interfaces |
| S11 | **AI and model governance** | Model version on every prediction. A fixed evaluation set. A confidence threshold with a logged fallback. Business facts (prices, warranty, delivery times) live in one fact table, not in the training responses. Section 5 shows this repo's chatbot giving two contradictory delivery promises. | Never pretend |
| S12 | **Agentic operations** | An agent may propose a run and execute it, but the S2 gates and S3 log decide what gets saved. Agent runs are logged as `triggered_by = agent`. Agents never widen their own access, bypass a block, or run a backfill without approval. | Least privilege |
| S13 | **Source ethics** | Respect robots.txt and terms of service, and stop when a source refuses. Home Discovery already does this. Make it group-wide before agents collect data on their own. | Security as a first-class requirement |
| S14 | **Testing pipelines and SQL** | Every transform has a test on a small synthetic fixture with known answers, covering edge cases like ties, nulls, duplicate forms, the last event in a session, and time-zone boundaries. CI runs them. | Verification is part of implementation |

Two more, lighter, which can be written up as checklists rather than standards:
- **Runbooks:** for each pipeline, what to do when it fails, who owns it, and how to rerun it safely.
- **Decision log:** for each threshold and business rule, who approved it, when, and why.

---

## 4. Query standard: the checklist for every analytical SQL

Run through this before a query's output leaves your machine.

1. **Grain stated:** a comment saying what one output row is.
2. **Universe anchored:** one CTE defines the population, and every other CTE joins to it (you already do this).
3. **Half-open time windows:** `>= start AND < end`, never `BETWEEN ... 23:59:59`. State the time zone.
4. **Parameters, not literals:** `@campaign_id`, `@window_start`. No IDs pasted into the body.
5. **Deterministic:** every window function has a unique tie-breaker, and every "pick one" uses `ARRAY_AGG(... ORDER BY ... LIMIT 1)`, not `MAX()`.
6. **Unknown isn't zero:** missing values stay `NULL`. `COALESCE(x, 0)` only where zero is actually true.
7. **Joins audited:** each `LEFT JOIN` has its miss rate measured, and each inner join has a note on what it drops.
8. **No personal or restricted data in output** unless the purpose needs it, and then only pseudonymised.
9. **Partition-pruned and dry-run checked.**
10. **Reconciled:** a companion query shows that totals match the independent source.

A worked example of this checklist applied to the PEP forensic timeline is in `QUERY_REVIEW_FORENSIC_TIMELINE.md`.

---

## 5. Gap register: this repository today

I checked each finding in the code on 2026-12-14. None of them has been fixed. They're recorded here so Phase 3 starts from evidence.

| Area | Finding | Evidence | Standard |
|---|---|---|---|
| Logging | The CSV log strips commas from queries and uses `", "` as the delimiter, so the data is altered and the file needs custom parsing. | `main.py` `log_query()` | S1, S3 |
| Logging | Raw user chat text is logged with no scrubbing. Users will type phone numbers and emails. | `main.py` `log_query()` | S6 |
| Logging | The log has no `session_id`, `model_version`, `product_id` or outcome, so you can't link a question to a sale. | `market_intelligence.csv` header | S3, S10 |
| Logging | Timestamps are local time with no time zone. | `datetime.datetime.now()` | S1 |
| API | The full request payload is printed to stdout, and exception text is returned to the client. | `app.py` lines 12 and 33–34 | S6 |
| API | CORS is open to all origins. | `app.py` `CORS(app)` | S6 |
| Model | No random seed, and the model retrains on import whenever the pickle is missing. | `main.py` init block | S8, S11 |
| Model | A low-confidence query is still logged with its wrong tag: "car tires" is logged as `payment_methods` at 0.44 confidence. | `market_intelligence.csv` row 5 | S4, S11 |
| Facts | The chatbot gives contradictory delivery promises. One response says PAXI is 7–9 days; another says "standard 3–5 days, free over R1000". | `data/basic_ecom.json` `shipping` | S11 |
| Facts | The WhatsApp handoff URL is a placeholder (`YOURNUMBER`). | `main.py` `get_response()` | S11 |
| CI | The workflow has never run on this repo (the Actions API shows 0 runs). It pins TF 2.15 while the README says 2.20, and it uses `actions/upload-artifact@v3`, which GitHub has deprecated. Expect it to fail once enabled. | `.github/workflows/main.yml` | S14 |
| Repo | A 93 MB `miniconda.exe` and the trained model binaries are committed. | `git ls-files` | Hygiene |
| Secrets | `.env` is tracked but empty in every commit. It isn't in `.gitignore`, so the next person to put a key in it will commit that key. | `git log -- .env` | S6 |

---

## 6. Recommended Phase 3 order

1. **S3 + S6 first, in this repo:** replace the CSV logger with a structured event log (JSON lines → BigQuery), add a scrubber, and add `session_id` and `model_version`. Everything else depends on trustworthy logs.
2. **S11:** move delivery, warranty and pricing facts into one table the bot reads from. Fix the contradiction.
3. **S2 + S4:** add gates and three monitors (volume, freshness, low-confidence share).
4. **S7 + S10:** define "conversion" once, and reconcile chat sessions against orders.
5. **S12:** only after 1–4 are in place, let agents trigger runs.

Backfill (S5) waits until there's a curated table worth backfilling.
