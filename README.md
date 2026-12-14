# Second Story Collection: Retail AI Engine (Phase 2)

### 🚀 Overview
A context-aware Neural Network backend for the South African circular economy. This engine powers the Second Story Collection e-commerce experience, bridging the gap between curated thrift/refurbished goods and consumer trust.

### 🧠 The Tech Stack
- **Inference Engine:** TensorFlow 2.20 / TFLearn (Deep Neural Network)
- **API Bridge:** Flask with CORS (Production Ready)
- **Context Handling:** Frame-aware logic mapping Figma Design IDs to AI Intent.
- **Automation:** GitHub Actions CI/CD for automated training and deployment.
- **Intelligence:** Proprietary Market Intelligence Logger (`.csv` to `MySQL` pipeline).

### 🛠️ Collaboration Workflow
1. **Design (Kamo):** Figma components are assigned Frame IDs (e.g., `03_Product`).
2. **Engineering (Thabang):** Flask API receives Frame ID + User Intent + Product Metadata.
3. **Delivery:** AI responds based on the user's specific location in the buyer journey.

### 🇿🇦 Logistics Integration
- **PAXI:** 7-9 days (R60)
- **Postnet:** 2-3 days (R100)
- **Courier Guy:** Door-to-Door (R120)
- **Woodstock Collection:** Local pickup (Free)

### 📊 Professional Intelligence
The system logs all queries to `market_intelligence.csv`. This data is used to identify high-demand products, gaps in consumer trust, and conversion friction points for our SME partners.

---
*Built for the South African Circular Economy.*

---

## Phase 3: the Second Story Collective shop

A working storefront built on the Phase 2 engine and the Phase 3 data standards (`docs/standards/`).
Brand, type and palette follow Kamo's Figma files.

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python app.py            # http://127.0.0.1:5000
.venv/bin/python -m pytest -q      # 65 tests
.venv/bin/python scripts/events_report.py   # validate, balance and reconcile the event log
```

| Part | Where | Standard |
|---|---|---|
| Catalogue (single items, graded) with start-up gates | `data/catalog.json`, `store/catalog.py` | S2 |
| One source of business facts: delivery, grading, warranty, payment, returns | `data/store_facts.json` | S11 |
| Shop assistant: retrieval over facts + listings, cites its sources, hands off instead of guessing | `store/knowledge.py` | S8, S11 |
| Orders: server-side prices, one-sale-per-item guard, consent recorded | `store/orders.py` | S2, S6 |
| Event log: session, frame, model version; no personal data | `store/events.py`, `store/privacy.py` | S3, S6 |
| Pipeline: quarantine, balanced ledger, monitors, question→order link, order reconciliation | `scripts/events_report.py` | S2–S4, S7 |

**Not real yet:** the catalogue is synthetic sample data; online payment isn't connected (orders are saved as
"awaiting payment"); delivery, grading and warranty facts are drafts awaiting owner confirmation; the returns policy
isn't written. The site says all of this to shoppers. `POST /chat` keeps the Phase 2 contract, so `simulate_ux.py`
still works. The Phase 2 TFLearn model (`main.py`) is kept for reference but the shop doesn't need it.
