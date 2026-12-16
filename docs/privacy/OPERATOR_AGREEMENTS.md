# Operator agreements checklist (Phase 3 gate)

Started 16 December 2026. **Status: no agreement signed yet.** No real customer may sign in, order or pay
until every row marked "needed before real users" is done. Until then all data stays synthetic.

This is a working checklist for the owner and an attorney. It is not legal advice.

## Why this exists

- **POPIA s21:** a responsible party (us) must have a **written contract** with every operator that
  processes personal information for us. The contract makes the operator keep the s19 security measures,
  and s21(2) makes it tell us immediately if it suspects unauthorised access.
- **POPIA s20:** an operator processes only with our knowledge or authorisation, and keeps the data
  confidential.
- **POPIA s72:** personal information sent to a third party outside South Africa needs a lawful basis,
  for example the recipient being bound by protection substantially similar to POPIA, or the shopper's
  consent. In practice that means a transfer clause or agreement.
- Using an operator never moves our accountability to it.

Source note: the description above comes from published commentary (CMS, Fasken, MJK Inc., the
Information Regulator's knowledge base), **not checked against the Act's text**. The attorney confirms.

## What every operator agreement must cover

Tick each one per service in the table further down.

1. Processes our customers' data **only on our instructions** and for our purpose (s20).
2. Keeps it **confidential**; its staff are bound to confidentiality.
3. Keeps appropriate **security measures** (s19), described or referenced.
4. **Tells us immediately** of any suspected unauthorised access (s21(2)), with a contact and a time.
5. Names its **sub-operators** and needs our consent, or at least tells us, before adding one.
6. Says **where the data is stored and processed**, and the s72 basis if that is outside South Africa.
7. **Returns or deletes** the data when the service ends, and says how long backups keep it.
8. Lets us **check compliance** (audit report, certificate or questionnaire).
9. Helps us answer a shopper's **access, correction or deletion request**.

Large providers offer a standard data processing addendum. Accepting it usually covers 1–9. Keep a
copy (PDF and date accepted) in the shared drive, never in this repository.

## Services that would receive customer data

| # | Service | What it would get from us (from the code) | Leaves SA? | Our view of its role | Needed | Status |
|---|---|---|---|---|---|---|
| 1 | **Google: Gmail sending** (sign-in links, `store/accounts.py`; staff alerts, `store/alerts.py`) | The shopper's email address and the sign-in email. Alerts carry rule names, counts and order ids only. | Yes, likely | Operator | Before real users | Not started |
| 2 | **Google Cloud: BigQuery** (`scripts/export_bigquery.py`) | Orders and events with `customer_key` (HMAC-SHA-256 of the email). No name, email or phone. Still personal information, because we hold the key. | Depends on the dataset region | Operator | Before the first real export | Not started |
| 3 | **Couriers: PAXI, Postnet, The Courier Guy** | Name, phone and delivery address for each parcel. | No, probably | Attorney to decide: operator, or responsible party in its own right | Before the first courier parcel | Not started |
| 4 | **Payment provider: Ozow or Peach** (`store/payments.py`) | Amount and order reference only. The shopper enters bank or card details on the provider's own page. | Check | Probably a responsible party in its own right for payment data. Attorney to confirm. | Before live payments | Not started |
| 5 | **Botlhale translation** (`store/translate.py`, off by default) | The shopper's chat text, which can contain personal details. | Ask Botlhale | Operator | Before switching translation on for real shoppers | Not started |
| 6 | **Hosting** (not chosen) | Everything: the database, logs and backups. | Depends on the provider | Operator | Before go-live | Hosting not chosen |
| 7 | **WhatsApp** (the owner's number; shoppers choose to message it) | Whatever the shopper sends: name, number, address. | Yes | Meta's own terms apply; there is no operator contract to sign on a personal account. | Before real users: say so in the privacy notice | Not started |
| 8 | **GitHub** | Code only. It must never hold customer data; the validator checks that no `.env` is tracked. | Yes | Not an operator while no customer data goes there | Keep it that way | Holds today |

### Per service: what to do

**1. Gmail.** Check whether we send from a personal Gmail account or a Google Workspace account.
Workspace offers a data processing addendum in its admin console; a personal account most likely
doesn't (to verify). If it doesn't, move sending to Workspace or a transactional email service that
offers one. Record the date accepted.

**2. BigQuery.** Accept Google Cloud's data processing terms in the Cloud console. Prefer a dataset
in the Johannesburg region (`africa-south1`) if BigQuery is offered there; check this before creating
the real dataset. If not, note the s72 basis. Keep `PII_HASH_KEY` out of Google Cloud.

**3. Couriers.** Ask each courier for its POPIA or privacy terms for business accounts. Send only what
the parcel needs. Have the attorney decide whether each is our operator.

**4. Payments.** Ask which party is responsible for what in the merchant agreement. Check that the
agreement has a POPIA clause.

**5. Botlhale.** Ask where processing happens, whether it keeps our text, and for its operator
agreement. Keep translation off for real shoppers until it is signed.

**6. Hosting.** Make the operator agreement and data location part of choosing the host. Prefer a
South African region.

**7. WhatsApp.** Name WhatsApp in the privacy notice. Don't copy chats into other systems. Consider a
WhatsApp Business account. The attorney confirms the wording.

## Related items for the same gate

| Item | Status |
|---|---|
| Information Officer registered with the Information Regulator (commentary says every responsible party must register; **verify**) | Not started |
| Privacy notice that names every service above | Not started (`docs/privacy/PRIVACY_STANDARD.md` is the internal standard, not the notice) |
| Accountant's answer on retention (SARS: 5 years; Companies Act period unverified) | Not started |
| Attorney review of returns, warranty and privacy wording | Not started |
| Phase 3 test users: written consent to take part, what we record, and how to withdraw | Not started |
| Phase 3 agent testing: synthetic personas only, against a test copy of our own site | Planned |

## Order of work

1. Choose hosting (decides row 6 and part of 2).
2. Gmail account type (row 1), then BigQuery terms and region (row 2).
3. Couriers and payment provider (rows 3 and 4), with the attorney.
4. Privacy notice and Information Officer.
5. Only then: the 50 test users.

## Change log

- 2026-12-16: started. Services taken from the code on `main` at `90cc48c`. No agreement signed.
