# Second Story Collection: Retail AI Engine (Phase 2)

### 🚀 Overview
The Second Story Collective is a shop for pre-loved and refurbished goods in South Africa. Each item is graded and its marks are shown before you pay. The assistant answers from the shop's own records, cites them, and hands over to a person when it does not know.

**Status:** built and tested, not deployed. The catalogue is sample data and no real payment has been taken.

### 🧠 The Tech Stack
| Part | Built with |
|---|---|
| Shop and API | Python 3.12, Flask, Flask-CORS, server-rendered templates |
| Assistant | Retrieval (TF-IDF and cosine similarity) in plain Python over `data/store_facts.json` and the catalogue. No neural network and no language model |
| Orders and payments data | SQLite |
| Event log | JSON lines. Emails, phone numbers and long numbers are removed before writing |
| Packaging | Docker and Docker Compose, for local use |
| Tests and checks | pytest and GitHub Actions |

**Built, but not live**
- PostgreSQL: the move from SQLite is rehearsed in the tests. The shop does not run on it.
- BigQuery and Dataform (`dataform/`): every push compiles the project. It holds no real shop data.
- Ozow and Peach Payments: coded, not yet run against either sandbox.
- Botlhale AI translation: optional, and off unless its keys are set.

**Retired:** the Phase 2 TensorFlow/TFLearn model (`main.py`) and its `market_intelligence.csv` log. They are kept for reference. The workflow `main.yml` still retrains the old model on each push to `main`, but the shop does not use the result and nothing is deployed.

### 🛠️ Collaboration Workflow
1. **Design (Kamo):** Figma components are assigned Frame IDs (e.g., `03_Product`).
2. **Engineering (Thabang):** the Flask API receives the Frame ID, the question and the item being viewed.
3. **Delivery:** the assistant answers from the shop's records for that item or topic.

### 🇿🇦 Logistics Integration
- **PAXI:** 7-9 days (R60)
- **Postnet:** 2-3 days (R100)
- **Courier Guy:** Door-to-Door (R120)
- **Cape Town hand delivery:** free in the metro, on our weekly run (Woodstock collection retired 2026-12-16)

### 📊 Professional Intelligence
The event log (`store/events.py`) records questions, with emails, phone numbers and long numbers removed. `scripts/events_report.py` checks it, and `/ops/report` turns it into a weekly view of sales, stock and the shopper journey.

---
*Built for the South African Circular Economy.*

---

## Phase 3: the Second Story Collective shop

A working storefront that replaces the Phase 2 engine and follows the Phase 3 data standards (`docs/standards/`).
Brand, type and palette follow Kamo's Figma files.

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python app.py            # http://127.0.0.1:5000
.venv/bin/python -m pytest -q      # 452 pass, 1 needs PostgreSQL (2 January 2027)
.venv/bin/python scripts/events_report.py   # validate, balance and reconcile the event log
.venv/bin/python scripts/validate_local.py  # one-command check of the whole build (Windows: .venv\Scripts\python)
PAYMENTS_DEMO=1 .venv/bin/python app.py     # shows the payment flow with a simulated provider, no money moves
```

**Shopper sign-in (off by default).** It uses email links, with no passwords. To try it on your own computer, create your untracked `.env` with a freshly generated key; the key is never printed and existing values are kept:

```bash
python scripts/setup_local_env.py    # Git Bash on Windows: .venv/Scripts/python scripts/setup_local_env.py
```

`docker compose up` reads `.env` by itself. For `python app.py`, load it first with `set -a; source .env; set +a`. Signed-in sessions end after 30 minutes idle or 12 hours, or after 7 / 30 days with "Keep me signed in".
Demo mode shows links to whoever asks, so it is for your own computer only: it refuses to start next to live payments, and sign-in answers only requests from this computer (`python app.py`). From another device, a hosted server, a proxy or `docker compose` (Docker forwards from its own network address), sign-in behaves as if it were off. Phase 3 test users need the real email mode. Real emails need Gmail sending and an https `PUBLIC_BASE_URL`. Design: `docs/accounts/ACCOUNTS_DESIGN.md`. Threats and tests: `docs/security/SECURITY_TESTING.md`.

**Shareable local stack (Docker).** Anyone with Docker gets the same shop:

```bash
docker compose up --build          # http://localhost:5000, demo payments, data kept in a Docker volume
```

- If Docker Hub rate-limits the pull, add `--build-arg BASE=public.ecr.aws/docker/library/python:3.12-slim`.
- Optional settings go in an untracked `.env` file next to `docker-compose.yml`. `.env` is never copied into the image.
- Staff pages (`/ops/...`) answer 404 in the container unless `OPS_KEY` is set. They fail closed, because the container never sees you as "this computer".
- `docker compose --profile data up -d postgres` starts PostgreSQL 16 for `scripts/pg_rehearsal.py`. The rehearsal needs `psql` on your machine.
- **Development only:** this is Flask's built-in server, not a production deployment.

Data model, ledger rules and the BigQuery QA checks: `docs/data/ERD.md`.

| Part | Where | Standard |
|---|---|---|
| Catalogue (single items, graded) with start-up gates | `data/catalog.json`, `store/catalog.py` | S2 |
| One source of business facts: delivery, grading, warranty, payment, returns | `data/store_facts.json` | S11 |
| Shop assistant: retrieval over facts + listings, cites its sources, hands off instead of guessing | `store/knowledge.py` | S8, S11 |
| Orders: server-side prices, one-sale-per-item guard, consent recorded | `store/orders.py` | S2, S6 |
| Event log: session, frame, model version; no personal data | `store/events.py`, `store/privacy.py` | S3, S6 |
| Pipeline: quarantine, balanced ledger, monitors, question→order link, order reconciliation | `scripts/events_report.py` | S2–S4, S7 |
| Payments: Ozow (Pay by bank) and Peach Payments (card); paid only on the provider API's confirmation | `store/payments.py`, `docs/payments/PAYMENTS.md` | S2, S7, S12 |
| Refunds: operator tool, two-person approval, never more than was paid | `scripts/refund.py`, `store/refunds.py` | S3, S7, S12 |
| Item photos: the team's own only, gated | `static/img/items/README.md` | S13 |
| Fulfilment and returns: dispatch, delivery, collection, restock or write-off; backup before the tables are added | `scripts/fulfil.py`, `scripts/returns.py`, `docs/fulfilment/FULFILMENT.md` | S3, S6, S10 |
| Weekly operations report: sales, stock age and sell-through, delivery mix, payment success, funnel; staff page `/ops/report`, Monday email | `store/reporting.py`, `scripts/ops_report.py` | S10 |
| Shopper sign-in by email link: no passwords, claim rules, bot and abuse limits (off by default) | `store/accounts.py`, `docs/security/SECURITY_TESTING.md` | S6 |
| Email alerts (Gmail): security, payment risk and data problems; staff setup page `/ops/alerts`; GitHub Actions on failure | `store/alerts.py`, `scripts/alerts_check.py`, `docs/alerts/ALERTS.md` | S4, S6 |

**Not real yet:** the catalogue is synthetic sample data; payment is built for Ozow and Peach Payments but has
not been run against either sandbox (no merchant account yet; see `docs/payments/PAYMENTS.md`); delivery, grading and warranty facts are drafts awaiting owner confirmation; the returns policy
isn't written. The site says all of this to shoppers. `POST /chat` keeps the Phase 2 contract, so `simulate_ux.py`
still works. The Phase 2 TFLearn model (`main.py`) is kept for reference but the shop doesn't need it.
