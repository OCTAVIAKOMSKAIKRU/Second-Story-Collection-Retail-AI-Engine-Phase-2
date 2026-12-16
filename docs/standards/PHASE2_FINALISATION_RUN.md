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

1. ~~Phase 2 `main.py` fix (Finding 1)~~: done 16 December. Still open: `miniconda.exe` (89 MiB) in
   the repository, and the Phase 2 answers in `data/basic_ecom.json` that contradict the store facts
   (§3: card payment stated as live, "free delivery over R1000", placeholder WhatsApp number).
2. Assistant: "any marks?" on a product page should answer with that item's condition notes. "Is it
   damaged" hands off because the stemmer turns "damaged" into "damag" but leaves "damage" as it is.
   A delivery question naming a city should get the nationwide answer. These were logged as a
   separate task.
3. Rand formatting: the cart shows "R1 430" (browser locale) and the order page "R1,550" (server).
   Pick one.
