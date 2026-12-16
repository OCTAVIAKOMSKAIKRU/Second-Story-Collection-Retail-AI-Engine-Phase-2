# Phase 2 finalisation run: 14 December 2026

What was run, in a cloud container (Linux, Python 3.13 for the shop, Python 3.11 for the Phase 2
model). All data synthetic. Nothing was sent to a payment provider.

## 1. The shop, live (Phase 3 build on the Phase 2 engine)

Server started with `PAYMENTS_DEMO=1` on a scratch database, then driven in Chromium.

| Step | Result |
|---|---|
| Home, shop filtered to Appliances | 3 appliances listed |
| Product page + assistant "does the microwave have any marks?" | answered, citing the listing, **but without the condition notes** (see §4) |
| Add microwave (R950) + lamp (R480) to cart | subtotal R1,430 |
| Checkout without consent | refused: "Please agree to how we use your details…" |
| Checkout with courier (R120) | order placed, total R1,550 |
| Second shopper, same lamp | page shows "reserved"; direct order attempt refused (409); paying for the first shopper's order refused (404) |
| Demo payment cancelled, then paid | stays "awaiting payment", then "paid" |
| Refund R480: same person approves | refused |
| Refund R1,200 while R1,070 remains | refused: "At most R1,070.00" |
| Refund R480 approved by a second person | complete; order page: "R480.00 of it has been refunded" |
| Refund the rest (R1,070) | order page: "Status: refunded. R1,550.00" |
| iPhone 13, shop page | no horizontal overflow |
| Browser console | one error: the intended 400 from the consent refusal |
| `scripts/events_report.py` on the run | balanced, 33 = 33 + 0 + 0; orders log 1 = db 1; no personal data |
| `scripts/validate_local.py` | 7 PASS, 1 WARN (legacy binaries still in git), 0 FAIL; 108 tests |

## 2. The Phase 2 model itself (`main.py`, TFLearn)

Installed the Phase 2 pins (`tensorflow==2.15.0`, tflearn 0.5.0, nltk, numpy, Pillow) in a separate
Python 3.11 environment. Ran it on a **copy** of the model files. Their checksums were checked
afterwards and are unchanged.

**Finding 1: `main.py` does not start on its own pinned versions.** Its compatibility patch sets
`nest.is_sequence` from `tf.nest.is_nested_iterable` or `tf.nest.is_structure`. TensorFlow 2.15 has
neither; the function is `tf.nest.is_nested`. The bare `except` swallows the `AttributeError`, so
`import tflearn` then fails with `cannot import name 'is_sequence'`. The never-run CI workflow
(`.github/workflows/main.yml`) would hit the same failure. The fix is one line (`tf.nest.is_nested`).
It was applied to a scratch copy first, to see what the trained model answers.

**Fixed on 16 December 2026** (you chose to keep Phase 2 running). `main.py` now uses `tf.nest.is_nested`,
falling back to the two older names. If none exists it stops with a clear message naming the
TensorFlow version to install, where before it failed silently and then crashed further on.
Verified with TensorFlow 2.15.0 and tflearn 0.5.0 on Python 3.11. The repository's `main.py` imports,
the model loads in about 2.5 s, and it answers the 10 questions of §3 with the same intents. Model
files and `market_intelligence.csv` were unchanged afterwards (checksums).

**Finding 2: NLTK 3.10's downloader refuses to fetch `punkt` here.** It reports a "Security Violation".
The data was fetched from the official `nltk/nltk_data` repository instead. On a normal machine the
download in `main.py` may work. Pin `nltk` if Phase 2 is kept.

With those two worked around, the model loads in about 2 seconds with 6 intents: grading_system,
greeting, location, payment_methods, shipping, warranty_trust.

## 3. Same 10 questions, Phase 2 vs Phase 3 (product page: Samsung Microwave, Grade B)

| Question | Phase 2 model | Phase 3 assistant |
|---|---|---|
| hello | greeting ✓ | greeting ✓ |
| how much is delivery | "3-5 days. Free delivery over R1000!" ✗ contradicts the delivery facts | PAXI R60 / Postnet R100 / Courier Guy R120 / Woodstock free ✓ cites `fact:delivery` |
| do you deliver to Johannesburg | hands off (`wa.me/YOURNUMBER` placeholder) | hands off ~ (should say "nationwide") |
| what does grade B mean | generic "Grade B, sanitized, tested" | this item's grade and condition notes ✓ |
| can I pay with card | "Visa, Mastercard, or Instant EFT" ✗ not live | "not connected yet" ✓ (true without a provider configured) |
| is there a warranty | 6 months ✓ (owner to confirm) | 6 months ✓ cites `fact:warranty` |
| can I collect in Woodstock | ✓ | ✓ free collection, cites `fact:collection` |
| does the microwave have any marks? | answers about **shipping** ✗ | names the item, no condition notes ~ |
| car tires | hands off ✓ | hands off ✓ |
| what is the return policy | answers about **grading** ✗ | "not published yet, won't guess" ✓ |

Phase 2: **4 of 10 wrong or untrue**, and every handoff points at a placeholder number. Phase 3: 8 right
with sources and 2 weak but safe. It never states something the facts file doesn't hold.

## 4. Open items from this run

1. ~~Phase 2 `main.py` fix (Finding 1)~~: **15 Dec 2026:** the fix was applied (`tf.nest.is_nested`), and the
   training workflow was moved to `actions/upload-artifact` v4 with pinned packages. Training now runs to
   completion (4,000 steps, about 9 s, checked locally on the pinned versions). **16 Dec 2026:** loading
   fails with a clear message if no replacement exists; the Phase 2 answers that contradicted the store
   facts were closed (see §5); the model was retrained on the extended training file (see §6);
   `miniconda.exe` (89 MiB) was removed from the repository, and with the owner's approval purged from the
   history of all 7 branches (force-pushed; commit messages, authors, dates and every other file unchanged).
   A fresh clone went from 87 MiB to 0.6 MiB. Every commit hash changed, so existing clones must be reset.
2. Assistant: "any marks?" on a product page should answer with that item's condition notes. "Is it
   damaged" hands off because the stemmer turns "damaged" into "damag" but leaves "damage" as it is.
   A delivery question naming a city should get the nationwide answer. These were logged as a
   separate task.
   **16 Dec 2026: closed.** "any marks?", "is it damaged?", "any flaws?", "is it new?" and similar wordings now
   answer with that piece's own notes and grade (`tests/test_assistant.py`); "do you deliver to Johannesburg?"
   gets the national answer.
3. Rand formatting: the cart shows "R1 430" (browser locale) and the order page "R1,550" (server).
   Pick one.

## 5. Phase 2 close-out: answers (16 December)

The model was **not retrained**: its tags, training phrases, vocabulary and weights are unchanged
(the test suite checks the phrases against `data_processed.pickle`, and the model files' checksums
were the same before and after the run). What changed is what it is allowed to say:

- `data/basic_ecom.json` (intents-v2): each intent names the store fact it answers (`fact_id`, the same
  mapping the Phase 3 assistant uses). The removed claims are listed in its `_meta`.
- `store/phase2_bridge.py`: the model picks a topic, and the reply is that fact from
  `data/store_facts.json`, so Phase 2 and the shop cannot disagree. Guardrails, in order: a topic the
  model never learned (returns, stock) is answered from its fact; below 0.75 confidence, a person
  answers; a greeting that carries a question is handed over; if the question's own words point to a
  different topic from the model's guess, a person answers. On a product page, grading uses the grade
  definitions. The WhatsApp link appears only when `WHATSAPP_NUMBER` is set.
- `main.py`: `get_response` returns the bridge's reply; the query log removes emails and phone and card
  numbers before writing.

Same 10 questions, real model (TensorFlow 2.15, scratch copy):

| Question | Before | After |
|---|---|---|
| how much is delivery | "free over R1000" ✗ | PAXI R60 / Postnet R100 / Courier Guy R120 / Woodstock free ✓ |
| can I pay with card | stated as live ✗ | "isn't connected yet" ✓ |
| does the microwave have any marks? | shipping answer ✗ | hands off ✓ (question and model disagree) |
| what is the return policy | grading answer ✗ | "not published yet, won't guess" ✓ |
| what does grade B mean | "sanitized, tested" | Grade B (Good) definition ✓ |
| do you deliver to Johannesburg / car tires | placeholder link | hands off, no placeholder ✓ |
| hello / warranty / collect in Woodstock | ✓ | ✓ in the store facts' words |

0 of 10 wrong (was 4); 3 handoffs. Tests: 126 passed; `validate_local.py` 7 PASS, 1 WARN, 0 FAIL.
New answers belong in `data/store_facts.json`. §6 replaced the model; this table is the model before it.

## 6. Phase 2 retrain on the extended training file (16 December)

`data/basic_ecom.json` intents-v3 adds 43 training phrases: wording the old model missed (marks, damage,
delivery to a named city, card brands, South African greetings) and two topics, `returns` and `stock`, that
the existing `returns` and `one_of_a_kind` facts answer. It is measured on **30 held-out questions**
(`tests/phase2_heldout.json`) that are not in the training file; a test fails if any of them is copied in.

Training is not reproducible run to run (tflearn feeds batches through threads; fixing seeds did not change
that), so each dataset was trained 5 times with the pinned TensorFlow 2.15 on scratch copies:

| Model | Correct of 30, bridge v1 rules | Correct of 30, with the evidence rule | Wrong answers, with it |
|---|---|---|---|
| Model in the repo before (v1 phrases) | 22 (2 wrong) | 23 | 0 |
| Retrained on v2 phrases, 5 runs | 19 every run (2–3 wrong) | 20 every run | 0 |
| Retrained on v3 phrases, 5 runs | 20–21 (3–5 wrong) | 21–23, median 23 | 0 |

Most wrong answers came from questions with no words for any topic ("what is the weather tomorrow" was
answered as grading at 0.94–0.99 by every model). Two rules were added to `store/phase2_bridge.py`: the
model's topic must be backed by at least one of that fact's keywords in the question, and a question about
one specific order goes to a person. After that, no model gave a wrong answer.

v3 replaced the model files because CI retrains from this file on every push to `main`: a fresh v3 model
answers 21–23, a v2 one 20. The committed files are run 1 of 5, whose score (23) is the median, so the pick
does not rest on the best held-out result. `checkpoint` now holds a relative path (it held a path on the
owner's machine; `main.py` loads the model by name and never reads it).

On the original 10 questions it answers 9 of 10: "do you deliver to Johannesburg" and "any marks?" are now
answered, and "what is the return policy" now goes to a person. The old model never learned returns, so the
bridge answered from the fact. v3 learned the topic but scores this wording at 0.55, below the 0.75 bar.

The 43 new phrases are kept out of the Phase 3 assistant's retrieval text (`_meta.phase2_only_patterns`):
they lengthened the grading document and pushed "Is it refurbished?" below its 0.18 threshold. The shop
assistant behaves exactly as before.

Re-run the check locally with the Phase 2 packages: `python scripts/phase2_eval.py` (exit code 1 on any wrong
answer). Tests: 322 passed, 1 skipped.

## 7. Phase 2 closed (16 December 2026)

**Decision:** Phase 2 is complete. What follows belongs to Phase 3 and 4. Nothing below handles real
customer data yet: every order, account and payment in tests and demos is synthetic.

### Business facts set by the owner on 16 December

| Fact | Now | Where it lives |
|---|---|---|
| Where we are | Cape Town, online only. No walk-in or collection point. Woodstock collection retired; old orders still show it. | `data/store_facts.json` (`facts-v2`), `retired_delivery_options` |
| Free option | **Cape Town hand delivery**: free in the metro, within 7 days, day and 2-hour window agreed on WhatsApp | delivery option `cpt_drop` |
| National | PAXI R60, Postnet R100, The Courier Guy R120 stay on. Delivery to Johannesburg and nationwide at scale is Phase 3/4. | same |
| Returns | 30 days from receipt; the order number is the receipt. Free collection on the Cape Town run; elsewhere back by PAXI or Postnet. Faulty or not as described: 6 months. | fact `returns` (confirmed) |
| WhatsApp | Owner's number, already in `contact.whatsapp`; `WHATSAPP_NUMBER` overrides it | `data/store_facts.json` |

The returns and 6-month wording follow common South African practice. **An attorney should confirm the
final wording before launch** (CPA s56 and ECTA s44 as described in published commentary; not checked
against the statute text here).

### Fixed in the close-out

- Sign-in tokens no longer reach server logs (`docs/security/SECURITY_TESTING.md` §9).
- Condition questions on product pages answer from the piece's own notes (§4 item 2).
- Footer: the floating assistant button no longer covers the last footer line, and short pages keep the
  footer at the bottom of the screen.
- Footer: a page ending in a tinted band (home) meets the footer without a pale stripe.
- Product-page condition answers: "has it got any wear" answers about the piece, not a clothing browse;
  "how old is it" hands off (listings don't record age).
- Returns: `scripts/returns.py open` enforces the 30 days from delivery; faulty or not as described is
  exempt (6 months); a late return needs `--late "reason"`, recorded on the return.
- Phase 2 bridge: handoffs say "our team" and link to the shop's WhatsApp from `store_facts.json`;
  `basic_ecom.json` response records match the v2 facts.

### What is verified, and what isn't

| Area | Status |
|---|---|
| Shop, cart, checkout, demo payment, orders, fulfilment, returns flow | Tested (pytest), verified end to end in a browser on synthetic data |
| Email-link sign-in, sessions, timeouts | Tested; verified end to end by the owner on their own machine (16 Dec) |
| Assistant (retrieval + Phase 2 bridge) | Tested; held-out evaluation in `scripts/phase2_eval.py` |
| Real email sending (Gmail), https domain | **Not done**: demo outbox only |
| Live payments (Ozow / Peach) | **Not done**: sandbox and demo only |
| Docker on the owner's Windows machine | **Broken locally** (WSL service). The venv route works. |
| External security review, OWASP ZAP scan | **Not done** (`SECURITY_TESTING.md` §7) |

### Before any real customer data (Phase 3 gate)

1. **Operator agreements (POPIA s21)** with every service that processes customer data for us: Google
   (Gmail, BigQuery), the payment provider, Botlhale if used. Not signed yet. Checklist: `docs/privacy/OPERATOR_AGREEMENTS.md`.
2. Accountant's answer on record retention (SARS asks for 5 years; the Companies Act period is unverified).
3. Attorney review of the returns, warranty and privacy wording.
4. Gmail sending, an https domain, a ZAP scan and the external review.
5. A **privacy notice page**: there is none yet. Who is responsible and how to reach them, what is collected
   and why, shoppers' rights (access, correction, objection) and how to complain to the Information Regulator;
   linked from the checkout consent box and the footer.
6. An **Information Officer** named and registered with the Information Regulator.
7. `PII_HASH_KEY` set in the real environment (secret store, never git).

### Phase 3 and 4 plan (proposed, owner's direction 16 Dec)

- **Phase 3: people and agents.** 50 test users first, then real users. Alongside them, build an agent
  system that explores and attacks **our own site only**:
  - agentic user discovery: agents shop the way people do, built from case studies of South African
    shoppers (first-time online buyers, bargain hunters, gift buyers, returners);
  - South African conditions: slow and dropping mobile data, load-shedding interruptions, low-end Android
    phones, small screens, data-saver browsers;
  - security agents: try sign-up bots, link replay, rate limits and checkout abuse against a test copy,
    never the live shop or anyone else's site;
  - each agent run leaves a report: where it got stuck, how long each step took, what broke.
- **Phase 3/4: delivery beyond Cape Town.** Johannesburg, then nationwide at scale: courier accounts,
  tracking, returns by courier, and a Johannesburg pickup or partner if the numbers justify it.
