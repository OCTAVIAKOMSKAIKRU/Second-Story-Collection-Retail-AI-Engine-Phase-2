# Assistant capabilities and agentic readiness

Status (2026-12-15): **live-data tools implemented and tested; everything under "Next" is proposed, not built.**

## 1. The problem, measured
On 25 common shopper questions (a scripted probe run against the demo catalogue), the retrieval-only assistant got:

- **9 handed off.** These included "is this in stock?", "what clothes do you have?", "anything cheaper than 500" and "do you deliver to Joburg?".
- **5 answered wrongly.** For example:
  - "does it work?" asked on the kettle's page answered about the microwave;
  - "where is my order?" returned the collection address.

The root cause had two parts:

1. **Retrieval can only find documents.** Stock, price filters and "my order" are not documents; they are facts in the shop's live records.
2. **It read stock from the catalogue file.** It used `catalog.json`'s `status`, not the order book's live reservations, so a reserved piece could be offered as available.

After this change, the same probe gives 0 wrong answers and 3 handoffs. All 3 are questions with no store fact behind them (opening hours, holding a piece, selling to the shop). Handing those to a person is correct until the owner adds the facts.

## 2. What was built: a router and tools, over the shop's own records
`store/shop_tools.py` runs **before** retrieval. Each tool owns one kind of question, reads one system of record, and names it in `sources`.

| Tool | Answers | Reads | Example source |
|---|---|---|---|
| `order_status` | "where is my order?" | order book, **this browser's session only** (same rule as the order page) | `live:orders` |
| `stock` | "is this in stock?", "is the chair available?" | live reservations (`OrderBook.availability`) | `live:availability:SSC-0005` |
| `item_field` | price / size on a product page | the page's own listing | `item:SSC-0004` |
| `delivery_place` | "do you deliver to Durban?" | delivery fact | `fact:delivery` |
| `browse` | "under R300", "what clothes", "cheapest", "how many", "what do you sell" | catalogue + live reservations | `live:availability`, `catalog` |

Guards, each with a test:
- On a product page, "it" or "this" means that page's piece. A vague question never lists a different piece; it hands off instead.
- "available" in a policy question ("is collection available?") is not treated as a stock question.
- Order answers show order ids only to the session that placed them. Ids are not logged as sources, and no contact details are shown.
- Answers are repeatable: the same question gives the same answer.

This is the **tool-calling pattern used by agentic assistants**: a router picks a tool, and the tool reads a system of record. The difference is that the router is deterministic patterns rather than a language model. A model can replace the router later without changing the tools, their sources or their tests.

The learning loop already exists:
- The weekly ops report lists the **top unanswered questions** (`store/reporting.py`, `top_unanswered`).
- Those questions tell the owner which store fact to add next. Opening hours, holds and buy-back are the first three.

## 3. What the world shows (public sources, checked 2026-12-15)

### Verified cases

**Liability: Moffatt v. Air Canada** (BC Civil Resolution Tribunal, 2024 BCCRT 149)
- What happened: the airline's chatbot invented a bereavement-refund rule, and the tribunal made the airline pay.
- Its argument that the bot was "a separate entity" was rejected.
- *Lesson:* the shop answers for every reply its assistant gives. That is why ours answers only from records and hands off otherwise. (It is a small-claims decision, so persuasive rather than binding.)
- Sources: [ABA Business Law Today](https://www.americanbar.org/groups/business_law/resources/business-law-today/2024-february/bc-tribunal-confirms-companies-remain-liable-information-provided-ai-chatbot/), [McCarthy Tétrault](https://www.mccarthy.ca/en/insights/blogs/techlex/moffatt-v-air-canada-misrepresentation-ai-chatbot)

**Brand risk: DPD, January 2024**
- After a system update, a customer got the parcel firm's generative chatbot to swear and mock the company. DPD disabled the AI element.
- *Lesson:* free-text generation needs output limits. Ours generates no free text.
- Source: [The Register](https://www.theregister.com/2024/01/23/dpd_chatbot_goes_rogue)

**Humans stay in the loop: Klarna, May 2025**
- After claiming in 2024 that AI did the work of 700 agents, Klarna's CEO said cost-first AI service gave "lower quality", and the company started hiring human agents again.
- *Lesson:* the WhatsApp handoff to a person is a feature, not a fallback.
- Sources: [Entrepreneur](https://www.entrepreneur.com/business-news/klarna-ceo-reverses-course-by-hiring-more-humans-not-ai/491396), [CX Dive](https://www.customerexperiencedive.com/news/klarna-reinvests-human-talent-customer-service-AI/747586/)

**Assistants reading live systems: Amazon Rufus**
- Amazon says Rufus answers from listings, reviews and Q&A. One AWS page says it uses tool calling to reach catalogue, pricing, order and inventory systems.
- Live inventory access is **not confirmed** by Amazon's own pages. Rufus was renamed Alexa for Shopping in May 2026.
- Sources: [About Amazon](https://www.aboutamazon.com/news/retail/how-to-use-amazon-rufus), [AWS](https://aws.amazon.com/solutions/amazon/one-amazon-lane/shopping-tools/)

### Agent-to-merchant standards (how outside AI agents may one day buy from us)

**Agentic Commerce Protocol** (OpenAI and Stripe, September 2025)
- Powers Instant Checkout in ChatGPT, US first.
- The merchant stays the merchant of record. Payment tokens are scoped to one merchant and one basket.
- Sources: [Stripe](https://stripe.com/newsroom/news/stripe-openai-instant-checkout), [OpenAI](https://openai.com/index/buy-it-in-chatgpt/)

**Agent Payments Protocol, AP2** (Google, September 2025)
- Uses signed "mandates" as proof of what the user authorised. It sits on A2A and MCP.
- Governance was moving to the FIDO Alliance; the date is unverified.
- Sources: [Google Cloud blog](https://cloud.google.com/blog/products/ai-machine-learning/announcing-agents-to-payments-ap2-protocol), [TechCrunch](https://techcrunch.com/2025/09/16/google-launches-new-protocol-for-agent-driven-purchases)

**Universal Commerce Protocol, UCP** (Google and Shopify, January 2026)
- Covers the whole flow from discovery to checkout. AP2 is its payment layer.
- Sources: [Google Developers](https://developers.googleblog.com/under-the-hood-universal-commerce-protocol-ucp/), [Shopify](https://www.shopify.com/za/ucp)

None of these is needed today. They all need the same thing we just built: clean, live, machine-readable stock and prices, plus a checkout that refuses double sales.

### South Africa

**Sixty60 "Pixie"** (Shoprite)
- In-app AI shopping assistant, launched in April 2026. Text, voice and image chat followed.
- Sources: [ITWeb](https://www.itweb.co.za/article/shoprite-adds-ai-shopping-assistant-to-sixty60-app/rxP3jqBELozMA2ye), [TechCentral](https://techcentral.co.za/checkers-answers-pick-n-pay-in-the-grocery-ai-race/284732/)

**Pick n Pay and Woolworths**
- AI shopping assistants, reported in 2026.
- Sources: [The Star](https://www.thestar.com.my/tech/tech-news/2026/07/03/pick-n-pay-launches-ai-grocery-shopping-assistant-in-south-africa), [eNCA](https://www.enca.com/business/woolworths-launches-ai-powered-shopping-assistant)

**WhatsApp as the channel**
- Vendor case studies: Homechoice with Infobip, Takealot with Techsys, Builders Warehouse with Clickatell. A sponsored CM.com piece puts WhatsApp use among SA smartphone users above 90%.
- *These are promotional sources; treat their numbers as unverified.*
- Sources: [Infobip / Homechoice](https://cdn-web.infobip.com/uploads/markdown-exports/www.infobip.com/customer/homechoice.md), [Techsys / Takealot](https://techsys.co.za/blog/takealot-ai-chat-commerce-whatsapp), [TechCentral (promoted)](https://techcentral.co.za/agentic-ai-is-turning-whatsapp-into-a-sales-channel/285336/)

**POPIA section 71**
- Limits decisions based *solely* on automated processing that have legal effect, or that amount to profiling.
- Answering questions is not such a decision (our reading, not legal advice). Approving refunds or scoring shoppers would be, which is why refunds keep a named human approver.
- Sources: [Information Regulator](https://inforegulator.org.za/knowledge-base/category/popia/chapter-8-rights-of-data-subjects-regarding-direct-marketing-by-means-of-unsolicited-electronic-communications-directories-and-automated-decision-making/), [ENSafrica](https://www.ensafrica.com/news/detail/12189/checkout-but-make-it-ai-legal-considerations-), [Webber Wentzel](https://www.webberwentzel.com/News/Pages/is-your-chatbot-popia-compliant.aspx)

## 4. The policy that follows
1. **Records answer; the assistant routes.** Every reply names its source. No source means a handoff to a person.
2. **Read live systems, never copies.** Stock comes from reservations; orders come from the order book, scoped to their owner.
3. **The assistant can read; it can't act.** It may look things up. Placing, cancelling or refunding stays with the shopper's own clicks or a named staff member, until a signed-mandate standard (AP2/UCP) and a human approval step exist.
4. **Grow by evidence.** The weekly top-unanswered list decides the next fact or tool.

## 5. Next steps, proposed and not built
| Step | Needs |
|---|---|
| Owner adds facts: opening hours, holds, buy-back/consignment | The owner's answers (I won't invent them) |
| Language-model router (or phrasing) on top of these same tools, with the tool tests as the safety net | Model provider, cost cap, POPIA operator agreement, your approval |
| "Notify me" for reserved pieces that come back on sale | A consented contact store; a POPIA purpose statement |
| Expose catalogue and stock in a machine-readable feed (the first step toward ACP/UCP) | Hosting decided (see `docs/data/DATA_PLATFORM_STRATEGY.md`) |
| WhatsApp Business API, so the same tools answer inside WhatsApp | Meta business verification, a provider choice, cost |
