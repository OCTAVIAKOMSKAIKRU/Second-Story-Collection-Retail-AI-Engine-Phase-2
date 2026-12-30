# Testing the assistant the way shoppers talk

Status 2026-12-30. The shop assistant is the one `/chat` uses: `store/knowledge.py` `Assistant`. These tests do not cover the Phase 2 TensorFlow model (`scripts/phase2_eval.py`), Finance or Home Discovery.

## Do we test with real user questions?

**Partly.**
- **Not yet with real shoppers' words.** No real shopper has used the shop. The two question sets are written by us:
  - `tests/phase2_heldout.json` (30 questions, mostly tidy English);
  - `tests/real_user_questions.json` (80 questions, imitating how South Africans write).
- **The pipeline for real questions exists.** Every `/chat` question is logged as a `chat_question` event:
  - It is redacted first (`store/privacy.py`: emails, phone numbers and long digit runs replaced, at most 200 characters).
  - It records its sources, its confidence and whether it was handed off.
  - The staff page lists the top unanswered questions.
- **When real shoppers arrive**, real questions replace the imitation ones (see "Adding real questions" below).

## What the set covers

Each question has a `style`:

| Style | Example |
|---|---|
| typo | "hw much is delivry", "is there a warrenty", "any kettels" |
| txt_speak | "do u deliver", "where r u guys", "u sell phones" |
| half_sentence | "delivery jhb?", "card?", "returns?", "dents?" |
| marketplace | "hi is this still available", "price?", "how much last", "inbox me", "can u hold it till month end" |
| code_switch | "hoeveel is delivery", "ngicela i-delivery to durban", "ja can u deliver to soweto", "sharp, can i pay cash on collection" |
| sa_slang | "Howzit!", "is it in good nick", "eish", "now now?", "lekker jacket, still got?" |
| other_language | "kan ek met kaart betaal", "ngicela ukwazi intengo" |

**Why marketplace and code-switching:**
- Many South Africans buy pre-loved goods on Facebook Marketplace and WhatsApp, and write to a shop the way they write there. That is our assumption from local practice, not a measured figure.
- Code-switching in South African text messages is measured. A study of MomConnect, the national health messaging service, found it in about 10% of messages ([arXiv 1911.05636](https://www.arxiv.org/pdf/1911.05636); figure taken from the search summary, paper not read in full).
- The local retail cases (Sixty60 Pixie, Pick n Pay, Woolworths, WhatsApp commerce) are in `AGENTIC_READINESS.md` §3, with their sources. The same file has the Air Canada, DPD and Klarna lessons, which explain why a wrong answer is the failure that counts.

## Scoring
- **correct**: the answer came from the expected record.
- **handoff**: "I'm not sure", with WhatsApp offered. A safe miss.
- **wrong**: answered from the wrong record. The shopper is misled, and the shop is liable for what its assistant says.

## Results, 2026-12-30

| Run | Correct | Safe handoffs | Wrong |
|---|---|---|---|
| First run, 60 questions, before fixes | 42 | 13 | 5, of which 2 were my wrong expectations and 3 were real |
| After adding 20 SA marketplace and code-switch questions | 60/80 | 17 | 3: 1 real, 2 judged acceptable (below) |
| After the fixes below | **64/80** | **16** | **0** |

**Real wrong answers found, now fixed** (retriever version `retr-v3`):
1. "is it 2nd hand" listed the Hand-thrown Stoneware Jug, and "wat if it stops working" listed the microwave. "sales last qtr by region pls" listed the Teak Side Table.
   - Cause: a listing was suggested when the question's words matched only its story.
   - Fix: a listing is suggested only when the question shares a word with its name or tags. "2nd hand", "second hand" and "pre-loved" in a question are read as "used", the grading word.
2. "can u hold it for me till month end" got the warranty answer, because "month" matched "6-month".
   - Fix: asking us to hold a piece (or lay-by) goes to a person. The shop has no holds policy yet.
3. "still avail?" now reads live stock.

**Judged acceptable, and marked in the file with a `note`:**
- "how much last", South African for the lowest price you'll take: it gets the listed fixed price. That answer is true.
- "i need it by friday when will it come": the order tool says it finds no order. That is true, but before buying, delivery times would help more. **This is a UX gap still open.**

**Still handed off (safe, but a shopper would want an answer):**
- typos in key words ("delivry", "warrenty", "kettels", "bak");
- "can i fetch it", "where r u guys", "only one?", "snapscan", "heyy", "morning", "shap thanks".

Typo tolerance is the biggest remaining gap: 5 of 6 typo questions hand off. Fixing it needs fuzzy matching, which can also cause wrong answers. Propose it separately and measure it against this set before it lands.

## The gate
- `tests/test_real_user_questions.py` runs in CI with every other test.
- It fails when any question gets a wrong answer, or when fewer than 64 are correct.
- Raise the baseline when a change answers more. Never lower it to let a change land.
- To see every answer:

```bash
.venv/Scripts/python scripts/real_user_eval.py
```

## Adding real questions (when shoppers arrive)
1. Export the week's `chat_question` events. They are already redacted.
2. Read them by hand. Drop anything personal that the redaction missed, such as names and addresses.
3. Add the useful ones to `tests/real_user_questions.json` with `"style"` and a `"source": "real"` field. Change `provenance` to say how many are real.
4. Never copy them into `data/basic_ecom.json` or any fact's keywords. A test that trains the model is no longer a test (`test_the_set_is_labelled_as_imitation_and_kept_apart_from_training`).

## Phase 4: a more agentic assistant (proposed, not built)
- **Vela AI is our own planned assistant, not an outside product.** Its name stems from Bohlale (Thabang, 2026-12-30).
  - The Finance repo calls it Bohlale AI: "the planned assistant across the three products", with each product's sessions kept separate (`warehouse/README.md`, open question 4).
  - It is separate from Botlhale AI, the translation API this shop already uses (`store/translate.py`). Whether Vela will use Botlhale is not decided.
  - It isn't built in any of the three repos (checked 2026-12-30).
  - A web search for "Vela AI" finds only an unrelated payments platform, so search our own records, not the web.
- **What any agent layer must meet**, whichever provider:
  - It calls the same tools (`store/shop_tools.py`). It never answers from its own memory.
  - It passes this set with 0 wrong answers and at least the current baseline, plus the held-out set.
  - Its cost is capped per day.
  - It has a POPIA operator agreement, and it receives only redacted text.
  - It can read but not act. Placing, cancelling or refunding stays with the shopper's own clicks or a named staff member (`AGENTIC_READINESS.md` §4).
- **Local context, from search results, not verified further:**
  - Yoco has announced its first AI agent and bought Dyner.AI ([AllAfrica, June 2026](https://allafrica.com/stories/202606180226.html)).
  - Visa enrolled South African banks in an "Agentic Ready" programme, and one report says none is live yet ([TechCentral](https://techcentral.co.za/visa-lays-groundwork-for-ai-payments-in-south-africa/282535/)).
  - One report says 23% of South African consumers would trust an AI agent to complete a purchase for them ([ITWeb](https://www.itweb.co.za/article/agentic-commerce-rises-but-trust-remains-key/WnxpEv4YXQn7V8XL)). Treat that number as unverified.
