# Phase 2 → Phase 3 Standards Alignment Audit

**Date:** 2026-12-14
**Question:** Does the Phase 2 work in our other two products meet the Phase 3 data standards?
**Products audited:**
- **Home Discovery:** `OCTAVIAKOMSKAIKRU/Second-Story-Home-Discovery-Tool`, `main` at `63bf8ce`
- **Finance:** `OCTAVIAKOMSKAIKRU/Second-Story-Finance-MVP-Phase-2`. Phase 2 is the unmerged PR branch `claude/affectionate-darwin-hwigmx` at `89419a4`. `main` (`5141425`) was checked for what is public today.
- **Retail AI Engine** (this repo) is included for comparison. Its detailed gaps are in `PHASE3_DATA_ENGINEERING_STANDARDS.md` §5.

**Standards used:** Home Discovery's `docs/PHASE3_DATA_STANDARDS.md` (v0.1, 13 Dec) plus S7–S14 from this repo's draft. See "Two standards docs" at the end.

**Verdict:** **Partly aligned.** Finance's Phase 2 meets the data-integrity standards best of the three, but its public `main` breaks the privacy standard. Home Discovery meets the ingestion and logging standards, but not anomaly detection, raw retention or reconciliation. The Retail AI Engine meets almost none of them.

---

## 1. What was run

| Check | Home Discovery | Finance (Phase 2 branch) |
|---|---|---|
| Full test suite | **123 passed** (pytest, pinned `requirements.txt`) | **40 passed**, including the 9 database integration tests run against a throwaway local MariaDB with synthetic data |
| Data checks | `scripts/check_data.py` → **0 problems** | `sql/audit_readonly.sql` → **16/16 checks PASS**, but on the synthetic test data only, not a real ledger |
| Backfill/migration tool | n/a | `migrate_phase2b.py` dry run → "Dry run only. Nothing was changed." |
| Run ledger | `data/scrape_runs.jsonl`: 2 runs, both `balanced: true`, both `outcome: rejected` (robots.txt disallow, 0 rows) | No persisted run log exists to check |
| Secrets in git history | `.env` never committed (`.env.example` only) | The `.env` committed to `main` holds only `DATABASE_URL` for a **local SQLite file with no password**. No hard-coded credential was found in the fetched history (values never printed). |
| Personal data in public git | `Agent` column: 134 non-empty rows in `listing_history.csv` and 16 in `property24_listings.csv` | `main` tracks **two bank-transaction files** (133 and 78 rows; date ranges 2024-09→10 and 2025-12→2026-01), **not marked synthetic** |

Not run: either app's UI end to end; any live scrape; anything against a real database. CI history for the two repos couldn't be read from this session (no GitHub API access). Home Discovery's CI status comes from its own session on 14 Dec: tests green.

---

## 2. Scorecard

✅ meets · 🟡 partial · ❌ gap · — not applicable yet

| Standard | Home Discovery | Finance (Phase 2) | Retail AI Engine |
|---|---|---|---|
| **S1 Parsing** (land raw, version, unknown ≠ 0) | 🟡 `parser_version` is per run, not per row. POA and parse failures are stored as `0` (`scraper/scraper.py:19-22`). No `price_raw`. | 🟡 Strong parsers with balance checks. No `parser_version`. The source file isn't kept, only `file_hash`. | ❌ Commas stripped from logged text. No versioning. |
| **S2 Validate** (gates, quarantine) | ✅ Gates in `run_scrape.py`, atomic writes, `check_data.py` clean. One gap: `data/market_summary.csv` still states a **R519 billion** average price. Nothing reads or checks it, so it's an orphaned, wrong public file. | ✅ Every line is checked against the running balance before reaching the ledger (`logic/validation.py`). The user chooses how flagged lines are handled. | ❌ None |
| **S3 Run log that balances** | ✅ for the listing scrape (`scraper/ledger.py`). ❌ for geocoding, outlines, area profile and drive times. | 🟡 `save_statement` returns `inserted` + `already_in_ledger`, but nothing is stored, and lines the user left out aren't counted. | ❌ CSV append only |
| **S4 Anomaly detection + alerting** | 🟡 Alerting works (`scripts/alert.sh` opens one GitHub issue per failing workflow). The baseline comparison (their §4.2) isn't built. | ❌ No checks across statements (for example, spend jumping against the user's own history) | ❌ |
| **S5 Backfill** (idempotent, dry run, approval) | 🟡 `listing_history.csv` keeps history, but the snapshot CSV is overwritten each run (their §2.1). | ✅ `migrate_phase2b.py`: dry run by default, `--apply` in one transaction, backup instruction. Verified. | — |
| **S6 Governance & privacy (POPIA)** | 🟡 Logs carry no personal data. Agent names are personal data in a public repo. | ❌ **Critical:** the public `main` holds transaction files that aren't marked synthetic. The PR stops tracking them but doesn't remove them from history, and the PR isn't merged. Passwords are hashed with bcrypt and there's a lockout. `encrypt_file()` exists but nothing calls it, so statements are stored unencrypted. | ❌ Raw chat logged; request payload printed |
| **S7 Reconciliation** | ❌ No comparison against the portal's own result count | ✅ Running-balance reconciliation for each statement. The audit SQL recomputes the app's KPIs so the two can be compared. | ❌ |
| **S8 Determinism** | ✅ Deduplicated by listing path; tests cover it | ✅ `tx_hash` + per-user unique key; re-uploading changes nothing (integration test) | ❌ Unseeded training |
| **S9 Cost** | — BigQuery schema ready, not live | — MySQL, local | — |
| **S10 Metric definitions** | ✅ Yield is labelled an assumption and never ranks or colours anything (`app.py:133`, `logic/assumptions.py:38`) | ✅ Income = `Monthly Income` credits only. Other credits are shown separately. Matches your rule that a category isn't proof of income. | ❌ |
| **S11 AI/model governance** | — | — (OCR is optional) | ❌ Contradictory delivery facts; no model version |
| **S12 Agentic operations** | 🟡 Scheduled retries obey every gate and stop when refused. Not yet logged as `triggered_by`. | — | — |
| **S13 Source ethics** | 🟡 robots.txt is obeyed and requests are spaced 30–60 s apart. Property24's terms haven't been read by a person, and the source is currently refusing (HTTP 503). | — (the user uploads their own statements) | — |
| **S14 Tests** | ✅ 123 tests; CI actions pinned by SHA | ✅ 40 tests, with a guarded integration suite | ❌ No tests; CI never ran |

---

## 3. Must fix before Phase 3 work starts

1. **Finance: personal financial data on a public `main`.** Either confirm both `user_1.json` files are synthetic and label them, or treat them as real: make the repo private, then purge them from history (`git filter-repo`). Purging is history rewriting, so it needs your explicit approval. Merging PR #1 alone does **not** remove them.
2. **Home Discovery: agent names in a public repo.** Drop or pseudonymise the `Agent` column before any commerce work (§5.1 of their doc).
3. **Home Discovery: delete or regenerate `data/market_summary.csv`.** It publishes R519 billion as an average price, the exact Phase 1 incident their own doc lists.

## 4. Close in Phase 3 (ordered)

| # | Product | Work | Standard |
|---|---|---|---|
| 1 | Home Discovery | Store POA and parse failures as `NULL` with a reason code; add `price_raw` | S1 |
| 2 | Finance | Persist one ingest record per upload: lines read = inserted + already in ledger + left out, plus `parser_version` | S1, S3 |
| 3 | Both | Add `parser_version` per row | S1 |
| 4 | Home Discovery | Run ledger for geocode, outline, area and drive-time jobs | S3 |
| 5 | Home Discovery | 7-run median baselines (their §4.2) once runs succeed again | S4 |
| 6 | Finance | Encrypt stored statement text at rest, or document why not | S6 |
| 7 | Home Discovery | Compare listing count to the portal's own result count | S7 |

## 5. One correction to an open item

The open item "rotate the Finance database password" (raised in the Finance PR session) **isn't backed by anything in git**. The only `.env` ever committed points to a local SQLite file with no password. MySQL credentials have always come from environment variables. Rotate anyway only if the real password was ever shared outside git, for example in chat, a screenshot or a document. Otherwise this item can be closed.

---

## 6. Two standards docs: recommendation

Home Discovery's `docs/PHASE3_DATA_STANDARDS.md` (v0.1, 13 Dec) came first and is more detailed on caching, metric honesty and incident history. This repo's draft (14 Dec) adds AI/model governance, agentic operations, cost, determinism, and the PEP query example.

Keeping two docs risks them drifting apart. **Recommendation:** make Home Discovery's v0.1 the group base, merge S7–S14 and the query review into it as v0.2, and replace this repo's copy with a link. That needs your go-ahead, because it changes another repo.

---

## 7. Design assets received

The four uploaded zips are Figma exports: brand identity (palette, typography, logo, stacked logo rules), social banners, and **The Second Story Internal Playbook 2025**. The playbook's five-phase workflow ends in "Test & Audit → QA report". This document is that QA report for the data layer. The zips contain no code, so nothing in them could be run.

Two résumé files were in the zips. I didn't open them, they aren't relevant to this audit, and they shouldn't be committed to any repo.
