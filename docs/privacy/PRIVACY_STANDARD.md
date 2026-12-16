# Privacy standard (POPIA, the Mamba way)

Owner: Thabang Kganana. Status: **adopted for this repo, 2026-12-15.** It extends standard S6 in `docs/standards/PHASE3_DATA_ENGINEERING_STANDARDS.md`.

This is how the owner works in production: **push privacy early, and collect data pristine.**
- Collect only what the purpose needs.
- Make it clean at the point of entry.
- Make it unreadable everywhere it doesn't need to be read.
- Have security people review the scripts before anything goes live.

This document records the method; it is not legal advice. Points that need a lawyer's answer are marked.

## 1. The rules
1. **Personal data is hashed server-side, with a key.**
   - Anywhere outside the operational database (analytics, exports, logs, joins between systems), an email or phone becomes `pii_key(kind, value)`: HMAC-SHA-256 of the *normalised* value with a secret key (`PII_HASH_KEY`). Code: `store/privacy.py`.
   - *Why keyed and not plain SHA-256:* there are about 10⁹ SA mobile numbers, and emails can be guessed from names. An unkeyed SHA-256 of either can be reversed by hashing every candidate. With the key held outside the code and the dataset, the hashes can't be recomputed or matched.
   - No key means no hash: the code never falls back to an unkeyed one (tested).
   - *Status note:* a keyed hash is **pseudonymised** data, not anonymous. Whoever holds the key can re-link it. Treat the key as a secret, and treat the hashed data as still protected.
2. **Pristine at collection.**
   - Validate and normalise at the boundary, so one person is one record:
     - emails trimmed and lower-cased;
     - SA phones in one form, `+27XXXXXXXXX`, used for hashing;
     - names whitespace-tidied.
   - Reject what can't be valid, with a plain message saying why (`OrderBook.validate_customer`).
   - Ask only for what fulfilling the order needs. Checkout has no address field: delivery details are arranged directly with the shopper and never stored.
3. **Purpose and consent are recorded, not assumed.**
   - The checkout consent box is required for an order, and its wording is versioned.
   - Marketing is a separate, optional consent (see `docs/accounts/ACCOUNTS_DESIGN.md`).
4. **Free text is personal until scrubbed.** What shoppers type is passed through `redact()`/`scrub()` before it reaches a log or an outside service (Botlhale translation).
5. **Allow-lists, not block-lists.** Exports name the columns that may leave (`ALLOW` in `scripts/export_bigquery.py`). A new column stays home until someone adds it on purpose, and a test fails if a personal column is ever listed.
6. **Least sight.**
   - Shoppers see only their own orders (session ownership).
   - The profile shows delivery status, not staff names, notes or courier references.
   - Staff pages need the ops key.
7. **Secrets never in code, logs, commits or screenshots.** They come from environment variables or a secret manager. The validator reports whether a secret is set, never its value.
8. **Security review before go-live.** Each item below is reviewed with a cybersecurity partner (scripts **and** their documentation) before it handles real customers. The review's outcome is recorded here.

## 2. Security review register
| Surface | Files | What to review | Reviewed |
|---|---|---|---|
| Payment webhooks and returns | `store/payments.py`, `app.py` (`/webhook`, `/pay/...`) | signature and amount checks; the API re-query; replay; error leakage | not yet |
| Outbound APIs | `store/translate.py` (Botlhale), `store/alerts.py` (Gmail SMTP) | what text leaves; redaction; rate and spend caps; token handling | not yet |
| Exports | `scripts/export_bigquery.py`, `db/bigquery/*.json` | allow-lists; keyed hashing; key handling; the load runbook | not yet |
| Staff pages | `/ops/*` in `app.py` | ops-key handling, lockout, same-origin checks | not yet |
| Accounts (built, off by default) | `store/accounts.py`, `app.py` (`/account/*`), `docs/security/SECURITY_TESTING.md` | link tokens, the account cookie, the claim rules, rate limits, demo-mode refusal | self-tested 2026-12-15 (tests, browser run, bandit, pip-audit); **external review not yet** |
| Data platform | `scripts/pg_rehearsal.py`, `db/postgres/` | connection secrets; copying a real database holds personal data | not yet |

## 3. Personal data inventory
| Data | Where it lives | Why | Leaves the shop as | Retention |
|---|---|---|---|---|
| Customer name | `orders.customer_name` | address the shopper, arrange delivery | never | **to confirm (legal/accounting)** |
| Email | `orders.customer_email` | order contact | `customer_key` = HMAC (BigQuery), only with `PII_HASH_KEY` | to confirm |
| Account email | `accounts.email` (lookups use `accounts.email_key`, the HMAC) | send sign-in links | only as the recipient of the link email (Gmail) | **to confirm**; cleared when the account is closed |
| Email on a pending link | `sign_in_links.email` | create the account when the link is opened | never | until the link is used or expires (15 minutes), then set to NULL |
| Account cookie | browser cookie `ss_acc`; only its SHA-256 in `account_sessions` | keep the browser signed in | never | 30 days, or until signed out |
| IP address (sign-in requests) | process memory only, never written down | per-IP rate limit | never | one hour, lost on restart |
| Phone | `orders.customer_phone` | delivery arrangements | never (a `phone_key` HMAC is available if ever needed) | to confirm |
| Browser session | cookie + `orders.session_id` + events | ownership of orders and the profile; journey analytics | `session_key` (sha256 of a 128-bit random id: not guessable) | events: to set |
| Chat text | not stored raw; the event `query` is scrubbed | improve answers (top unanswered) | never exported (excluded from `EVENT_FIELDS`) | with events |
| Saved pieces | browser `localStorage` (item ids only) | Your pieces | `save_item` events (item id only) | the shopper's browser |
| Staff names | refunds, fulfilments (`requested_by`, `dispatched_by`) | accountability, two-person approval | never | with the order |
| Backups | `data/backups/*.db` (owner-only file mode) | recovery before schema changes | never | **to set: delete after a defined period** |

## 4. What a new feature must answer before it ships
1. What personal data does it collect, and is every field needed for the stated purpose?
2. Is it validated and normalised at the boundary?
3. Where is it stored, who can see it, and what leaves the shop (only allow-listed fields, only keyed hashes)?
4. Is there a test proving the personal fields don't appear in logs, pages for other people, or exports?
5. Is it on the security review register?
