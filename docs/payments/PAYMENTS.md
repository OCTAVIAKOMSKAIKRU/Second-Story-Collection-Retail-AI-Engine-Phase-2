# Payments: Ozow and Peach Payments

Status, 14 December 2026: **implemented and tested against fakes; not yet run against either
provider's sandbox** (no merchant account or sandbox credentials exist yet). Nothing in this
repository has called Ozow or Peach Payments.

## 1. Recommendation

**Start with Ozow (Pay by bank) alone. Add Peach Payments for card only once card demand is real.**

Why, for a young South African second-hand shop:

- **Cost.** On a typical R480 piece: Ozow Pay by bank is 1.5% (min R1) = **R7.20**. Peach card is
  2.95% + R1.50 ex VAT = **R15.66** ex VAT; Peach Pay by bank is 1.5% + R1.50 = R8.70 ex VAT.
  Ozow publishes no setup fee ("No setup fees. No hidden extras"). (Ozow's page doesn't say whether its
  rates include VAT. Ask them.)
- **Fit.** Second-hand buyers in SA are price-sensitive and often pay by bank. Pay by bank also
  carries no card chargeback.
- **One integration to run and reconcile** while the team is two people and the stock is still being
  photographed.
- **Why Peach second, not never:** cards matter for gifts, for buyers without online banking and for
  instalment options (Payflex etc.). Peach's FAQ says it accepts sole proprietors as well as
  registered businesses. That suits you if registration isn't done yet. Confirm what Ozow requires
  for its onboarding before you choose.
- **Ozow also sells card** (2.85% local, min R1, on its pricing page), enabled on request. If Ozow
  approves card for you, you may not need Peach at all: one provider, one settlement, one reconciliation.

This is a technical and cost comparison, not financial or legal advice. Fees change. Re-check both
pricing pages, and get the onboarding requirements in writing, before you sign.

| | Ozow (ozow.com/pricing) | Peach Payments (peachpayments.com/pricing, ex VAT) |
|---|---|---|
| Pay by bank / EFT | 1.5%, min R1.00 | 1.50% + R1.50 |
| Local card | 2.85% (R0–R249,999.99/month band), min R1.00 | 2.95% + R1.50 (3-D Secure) |
| International card | 3.5%, min R1.00 | 3.50% + R1.50 |
| Settlement | not checked | next business day (FAQ) |

Both pricing pages were read on 2026-12-14. Some cells on those pages are rendered from tables
whose row labels didn't survive extraction. Only the rows quoted above were clearly labelled.

## 2. How it works in this shop

```
checkout ─► order saved 'awaiting_payment' (pieces reserved)
order page ─► "Pay by bank (Ozow)" / "Card (Peach Payments)"
   POST /api/orders/<id>/pay  (same origin, and only from the browser that placed the order)
      server creates the payment with the provider ─► shopper goes to the provider's https page
provider ─► shopper back at /pay/return/<id>     (GET from Ozow, POST from Peach)
provider ─► POST /webhooks/ozow | /webhooks/peach  (signature verified on the raw bytes)
   both of these only trigger:  server asks the provider API for the payment's status
      paid  ⇔ final success AND amount, currency, reference match the order
```

**The trust rule.** Neither the return redirect nor a webhook marks an order paid. Each makes the
server ask the provider's API itself. A forged redirect or a replayed webhook can therefore at most
cause one extra status call. Both providers' docs require this ("Do not use the redirect response alone
to confirm payment status").

**Idempotency.** `OrderBook.settle()` runs in one `BEGIN IMMEDIATE` transaction and does three things:
- A second confirmation of the same payment returns `already_paid` and changes nothing.
- A unique index allows one paid payment per order. A second success on the same order returns
  `conflict` and is logged as an error for a person to refund or investigate, so it is never counted twice.
- An amount that differs from the order total is never credited.

**What is stored.** Two places:
- A `payments` table: provider, provider reference, amount in cents, status, detail, timestamps.
- The event log: `payment_started`, `payment_checked`, `webhook_received` and `webhook_rejected`,
  each with provider and outcome. No customer details and no secrets.

The table is added with `CREATE TABLE IF NOT EXISTS`, so an existing `data/store.db` keeps its orders.
That was checked against a database created by the previous version.

**Stale payments.** A pending payment older than 48 hours is no longer checked automatically. It
belongs in manual reconciliation.

## 3. What each claim rests on

| Claim in the code | Source (read 2026-12-14) | Checked how |
|---|---|---|
| Ozow One API: token at `/v1/token` (client credentials, scope `payments`), `POST /v1/payments`, `GET /v1/payments/{id}/transactions?fromDate&toDate` | hub.ozow.com: Quick start, Hosted Checkout, API reference | fields copied from the reference |
| Ozow staging is `stagingone.ozow.com/v1` | Hosted Checkout, "Environments" table | as documented |
| Ozow webhook = Svix: HMAC-SHA256 of `{svix-id}.{svix-timestamp}.{body}`, key = base64 after `whsec_`, ±5 min, any `v1` signature | "Verify a webhook signature" | **passes Ozow's published test vector**; rejects a changed byte and a 1-hour replay (`tests/test_payments.py`) |
| Ozow transaction statuses: `Successful` final and settles; compare without case; unknown id → 200 with empty list | Statuses page; API reference | as documented |
| Peach Checkout V2: token `POST {dashboard}/api/oauth/token` with clientId/clientSecret/merchantId; `POST {secure}/v2/checkout`; `GET /v2/checkout/{id}/status`; `Referer` must be an allowlisted domain | Hosted Checkout V2; OpenAPI in the API reference | fields copied from the OpenAPI spec |
| Peach `merchantTransactionId` is 8–16 characters | CheckoutStatus schema | our ids are 15 |
| Peach success = `^(000.000.|000.100.1|000.[36]|000.400.[1][12]0)`, pending = `^(000\.200)` | Response codes page | as documented |
| Peach webhook signing: hex HMAC-SHA256 of `{timestamp}.{webhook-id}.{url}.{raw body}`, URL as configured on the Dashboard | Checkout webhooks, "Webhook security" | tested against our own signer only; **no published vector exists** |

**Inconsistencies found in the providers' docs:**
1. Peach's *V1* signature page publishes an example HMAC (`311ed8e1…`) that does not reproduce from
   its own string and key, with or without the empty `notificationUrl`. This code doesn't use V1
   signing. It's recorded here so nobody copies that example as a test.
2. Peach's V2 page says new integrations should use "Peach Orchestration's Hosted Checkout" (on
   playground.peachpayments.com, which could not be reached from here). Ask Peach which product to
   onboard to before building further on V2.
3. Ozow marks One API webhooks as **beta** and calls `notifyUrl` the stable option. `notifyUrl`
   posts use the older Payments API hash, which this shop does not verify. So the shop does **not**
   send `notifyUrl` to Ozow. Configure the Svix webhook in the Ozow Dashboard instead. If webhooks
   misbehave, nothing is lost: the shopper's return still triggers the API check, and pending
   payments can be reconciled by hand. Peach does get `notificationUrl`, because those deliveries
   carry the same signature as Dashboard webhooks (**to confirm in sandbox**).

## 4. Running it

### Demo (no account, no money)
```bash
PAYMENTS_DEMO=1 python app.py
```
On Windows PowerShell: `$env:PAYMENTS_DEMO="1"; python app.py`. The order page then offers
"Demo payment (no money moves)". The demo page says plainly that it is not a payment page. Demo
outcomes live in memory and are lost on restart. **Never set `PAYMENTS_DEMO` on a public server.**
`scripts/validate_local.py` fails if it is set next to live credentials.

### Sandbox (once you have credentials)
Set the variables in your shell or a secret manager. Don't put them in a committed file: `.env` and
`.env.*` are git-ignored.

| Variable | Provider | Notes |
|---|---|---|
| `PUBLIC_BASE_URL` | both (required) | the public https address, e.g. a tunnel; return and webhook URLs are built from it, never from the request. **Ozow rejects localhost URLs (403).** Peach needs this domain allowlisted |
| `OZOW_CLIENT_ID`, `OZOW_CLIENT_SECRET` | Ozow | Dashboard → One API → Clients, scope `payments`. The secret is shown once |
| `OZOW_SITE_CODE` | Ozow | XXX-XXX-XXX, not secret |
| `OZOW_WEBHOOK_SECRET` | Ozow | `whsec_…` from Get Webhook Secret; webhook URL `PUBLIC_BASE_URL/webhooks/ozow`, event `transaction.complete` |
| `OZOW_ENV` | Ozow | `staging` (default) or `production` |
| `PEACH_CLIENT_ID`, `PEACH_CLIENT_SECRET`, `PEACH_MERCHANT_ID`, `PEACH_ENTITY_ID` | Peach | sandbox Dashboard |
| `PEACH_WEBHOOK_SECRET` | Peach | after enabling webhook signing; webhook URL `PUBLIC_BASE_URL/webhooks/peach` |
| `PEACH_ENV` | Peach | `sandbox` (default) or `live` |

A provider switches on only when all of its required variables are set. `python scripts/validate_local.py`
shows which are on without printing any value.

## 5. Before going live (checked against Ozow's "Building a secure integration" list)

Done in code:
- [x] credentials only from environment; not logged; error messages carry no secret (tested)
- [x] webhook signature verified on raw bytes; failures logged (`webhook_rejected`) and answered 401
- [x] paid only via API confirmation, never the redirect (tested)
- [x] amount, currency and reference checked before crediting (tested)
- [x] duplicate notifications idempotent; one paid payment per order (tested)
- [x] errors to callers carry no stack trace

Still to do (not code that can be finished here):
- [ ] merchant accounts; sandbox credentials; one real sandbox payment per provider, run through
      Ozow's "Money in test cases" and Peach's sandbox test cards
- [ ] HTTPS hosting (TLS 1.2+) and a fixed `PUBLIC_BASE_URL`
- [ ] named owner and rotation process for each credential; production keys only on the server
- [ ] alerting on `webhook_rejected` and `conflict` (today: logged only)
- [ ] periodic reconciliation of `payments` against the providers' records and settlement reports
- [ ] decide what happens to a held piece when payment never arrives. Today it stays reserved until
      the team cancels the order, which is a business rule for the owners to set
- [x] refunds: built with two-person approval (§6); still to run once in each sandbox
- [ ] fund the Ozow float before the first refund
- [ ] update the `payment` fact in `data/store_facts.json` from `not_live` once live, so the assistant
      answers correctly

## 6. Refunds

Refunds move money out, so they are run by a person on the server, never from the web shop. The shop
has no staff login.

```bash
python scripts/refund.py request SS-ABC123 --by Thabang --reason "Lamp shade arrived cracked" --amount 480
python scripts/refund.py approve 1 --by Kamo     # sends it to the provider
python scripts/refund.py check                   # asks the provider about pending refunds
python scripts/refund.py list
```

Rules (all tested, `tests/test_refunds.py`):
- **Two people.** The approver must be someone other than the requester. `--single-approver` lets one
  person do both, for when the other is away, and it is recorded on the refund. Names are typed, not
  logged in: this is a process control, not authentication.
- **Never more than was paid.** Requested, approved, pending and completed refunds all count against
  the payment. The limit is checked and the refund recorded in one transaction.
- **Sent once.** Only an `approved` refund is sent, and approval can only happen once. Ozow also gets an
  `Idempotency-Key` of `refund-<id>`.
- **A failed send is parked, not retried.** Peach's refund call has no idempotency key, so after a
  timeout nobody can tell whether money moved. The refund goes to `pending` with no provider
  reference. A person checks the provider dashboard and records the outcome with `refund.py resolve`.
- **No customer bank details stored.** Ozow's refund response names the account paid to (`paidTo`);
  it is ignored.
- Orders keep the status `paid`; the order page shows what has been refunded. Refund state lives
  in a new `refunds` table, an additive change that leaves existing orders untouched.
- A refund does **not** put pieces back on sale. Whether the item came back, and in what grade, is a
  decision for the team.

| | Ozow One API | Peach Payments Checkout |
|---|---|---|
| Call | `POST /v1/transactions/{transaction id}/refunds` (token scope `refunds`) | `POST {testapi,api}.peachpayments.com/v1/checkout/refund`, form-encoded, `paymentType=RF` |
| Auth | Bearer token; a separate token per scope, so a client without `refunds` still takes payments | per-request HMAC-SHA256 signature with `PEACH_SECRET_TOKEN` over the sorted parameters |
| Outcome | asynchronous: `Pending`/`Submitted` until `Complete`, or `Failed`/`Cancelled`/`Returned`. Checked by `refund.py check` and on every signed webhook (`refund.complete`) | synchronous: result code in the response |
| Before go-live | refunds are paid from your **Ozow float**, which must be funded first; real-time refunds cost extra (`realTimePayment` is false) | confirm which payment methods can be refunded (code `700.300.100` means it can't) |

**Unverified:** Peach's refund signature follows the string format in its refund doc, which our test
reproduces character for character. But Peach publishes no worked signature for it, and its V1 example
didn't reproduce (§3). Run one sandbox refund before trusting it.

## 7. Product photos: why this shop doesn't scrape them

The request was to take product photos from retailers' sites for the demo. That isn't done, for two reasons:

1. **They're someone else's work.** Retailers' product photos are copyrighted, and most sites' terms
   forbid copying them. Using them on a shop that will sell to the public creates legal exposure for
   the business.
2. **They would misrepresent the stock.** Every piece here is one of a kind and graded. A
   manufacturer photo of a *new* microwave shown above a Grade B used one is the exact mismatch the
   grading system exists to prevent.

What's in place instead:
- The tiles keep their honest placeholder art until a real photo exists.
- `static/img/items/README.md` is a 5-step guide for phone photos.
- The catalogue gate (`store/catalog.py: check_photo`) only accepts a photo that exists, is marked
  `"photo_source": "own"`, and has alt text.

While Kamo is away, anyone with a phone can photograph the pieces that are at hand.
