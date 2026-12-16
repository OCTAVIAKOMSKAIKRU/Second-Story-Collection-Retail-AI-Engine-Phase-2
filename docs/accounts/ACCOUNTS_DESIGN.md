# Accounts and data keys: design for approval

Status: **2026-12-15. Steps A and B are built, off by default (`ACCOUNTS_ENABLED`).** Decision 1 is answered: email link.
Decisions 2 to 5 are still open, and step E (real shoppers) waits for them. Testing and threats: `docs/security/SECURITY_TESTING.md`.

**Where the build differs from this design, and why:**
- Claims live in a new `account_orders` table. The `orders` table is not altered (no `account_id` column), so no existing row or column changes.
- `sign_in_links.email` holds the address only until the link is used or expires: it's needed to create the account.
- Sign-in sets a separate account cookie (`ss_acc`, only its hash stored) and leaves the shop session alone. Rotating the shop session would have cost the placing browser its payment option. Fixation is still prevented: the account cookie is always new.
- No `saved_items` table yet: that's step C.

## 1. What we're deciding
Shoppers can browse, save, buy and see their orders today **without an account**, on one browser ("Your pieces"). Accounts add three things:

1. The same pieces and orders on any device.
2. Permanent keys that tie sessions, pieces, orders and money together for Phase 3 analytics.
3. A relationship we can return to: a piece "comes back on sale", a new arrival in a saved category.

The cost is that we start keeping logins and more personal data under POPIA.

## 2. What Finance does today (read from its code, `2sc_finance_mvp/`)
| Aspect | Finance (as built) | Keep for the shop? |
|---|---|---|
| Entry | Login / Register tabs **before** anything works (`main.py`) | **No.** A gate before browsing costs sales; see the policy in section 3 |
| Identity | Username + password, bcrypt-hashed (`db_manager.register_user`) | Hashing yes; username no (it can't be used for recovery) |
| User key | `INT AUTO_INCREMENT` | **No.** It reveals how many users there are, can be guessed, and clashes when systems merge. Use UUIDs |
| Sessions | `user_sessions` table with `expires_at` and `is_active` (whether it's enforced wasn't checked) | Yes: sessions that expire and can be revoked |
| Data scoping | Every query is filtered `WHERE user_id = ...` | Yes: the same rule as the shop's `is_owner` today |

Seen in passing, not changed: Finance's `database/security.py` sets a file-encryption key. The file does read an environment variable, but I couldn't confirm whether it also has a built-in fallback value. **Worth checking in that repo:** a fallback key in code would mean the encryption isn't secret.

## 3. Guiding policy: ask at the moment of value, never at the door
- **Never a gate.** Browsing, saving, the cart and checkout stay open to everyone. Guest checkout stays.
- **Ask once, at the natural moment, with what we already have.** Checkout already collects name, email and phone, with consent. Right after the order, offer one tap: *"Keep your pieces and orders on any device: send me a sign-in link."*
- **No passwords (recommended).** Sign in with a one-time **email link**.
  - We store no password, so there's nothing to leak and no "forgot password" flow.
  - Sending can use the Gmail sender already built for staff alerts (`store/alerts.py`). Google Workspace sending limits need checking before launch.
  - **Alternative:** passwords hashed with bcrypt, as Finance does. More friction and more risk; only worth it if email links are refused.
- **Nothing leaves the shop that isn't needed.** BigQuery gets a one-way hashed account key, never an email (standard S6).

### The journey
| Stage | Shopper does | We know | Key |
|---|---|---|---|
| 0 Browse | looks, saves, adds to cart | a random browser session | `session_id` (exists) |
| 1 Guest checkout | gives name, email, phone + consent | contact details for **this order** | `order_id` (exists) |
| 2 Keep your pieces | one tap on the order page → opens the emailed link | a **verified** email | `account_id` (new) |
| 3 Any device | "Sign in" on Your pieces → email link | the account; the new browser's session is linked | `session_id` → `account_id` |
| 4 Come back | opts in to "tell me when similar pieces arrive" (separate consent) | marketing consent with a timestamp | `consent_id` (new) |

## 4. The key model (Phase 3)
| Key | Form | Exists? | Rules |
|---|---|---|---|
| `account_id` | UUID v4 | new | Internal. Never in URLs or emails. Never reused. |
| `session_id` | 32 random hex characters, httponly cookie | yes | One browser. Many sessions → one account (`account_sessions`). **Rotated at sign-in** (stops session fixation). |
| `item_id` | `SSC-0001` | yes | The product id. Every piece is one of a kind, so the item is the SKU. Never reused, even after sale. |
| `order_id` | `SS-` + 12 hex characters | yes | Shown to the shopper. Guessing one gives nothing: the order page checks ownership. |
| `payment_id` / `refund_id` / `return_id` | identity integers | yes | Internal. Payments are unique on `(provider, provider_ref)`. |
| `event_id` | UUID v4 hex | yes | One per event. Makes re-runs idempotent in BigQuery. |
| `consent_id` | UUID v4 | new | One row per consent given or withdrawn, with purpose, wording version and time. |
| `account_key` (analytics) | sha256(secret salt + `account_id`), first 20 characters | new | The only account identifier in BigQuery. The salt is a secret held in an env var or secret manager. |
| `session_key` (analytics) | sha256 of the session id | yes (`export_bigquery.py`) | Already used. |

**No group-wide user id across Finance, Home Discovery and the shop.** Sharing a person across products needs their consent for that purpose (POPIA purpose limitation). Each product keeps its own `account_id`. Linking them later needs a separate consent and design.

## 5. Schema (additive only; written for PostgreSQL, with SQLite parity in tests)
```sql
CREATE TABLE shop.accounts (
  account_id        uuid PRIMARY KEY,
  email             text NOT NULL,                -- normalised; needed to send sign-in links
  email_key         text NOT NULL UNIQUE,         -- pii_key('email', ...): HMAC-SHA-256, used for every lookup
  email_verified_at timestamptz NOT NULL,         -- an account exists only once a link was opened
  display_name      text,                         -- optional, from checkout
  status            text NOT NULL CHECK (status IN ('active','closed')),
  created_at        timestamptz NOT NULL,
  closed_at         timestamptz
);
CREATE TABLE shop.account_sessions (             -- many browsers, one account
  session_id   text PRIMARY KEY,
  account_id   uuid NOT NULL REFERENCES shop.accounts,
  linked_at    timestamptz NOT NULL,
  last_seen_at timestamptz NOT NULL,
  revoked_at   timestamptz                       -- "sign out everywhere"
);
CREATE TABLE shop.sign_in_links (                -- one-time email links
  token_hash  text PRIMARY KEY,                   -- sha256 of the token; the token itself is never stored
  email_key   text NOT NULL,                      -- the keyed hash, never the address
  expires_at  timestamptz NOT NULL,               -- 15 minutes
  used_at     timestamptz
);
CREATE TABLE shop.saved_items (
  account_id uuid NOT NULL REFERENCES shop.accounts,
  item_id    text NOT NULL,
  saved_at   timestamptz NOT NULL,
  PRIMARY KEY (account_id, item_id)
);
CREATE TABLE shop.consents (
  consent_id   uuid PRIMARY KEY,
  account_id   uuid NOT NULL REFERENCES shop.accounts,
  purpose      text NOT NULL CHECK (purpose IN ('account','new_arrivals')),
  wording_ver  text NOT NULL,
  given_at     timestamptz NOT NULL,
  withdrawn_at timestamptz
);
ALTER TABLE shop.orders ADD COLUMN account_id uuid REFERENCES shop.accounts;  -- NULL = guest order
```
Migration rules, from the existing practice in `store/orders.py`:
- back up before adding tables;
- `CREATE IF NOT EXISTS`, adds only;
- no existing row is changed;
- guest orders stay guest orders until claimed.

### Claiming past orders (where mistakes would leak data)
An order joins an account only if **both** hold:
1. its email's keyed hash equals the account's **verified** `email_key`; and
2. it was placed from a session that is now linked to that account, **or** the shopper confirms the order from the verified-email link.

A link sent to an address someone merely typed proves nothing until it's opened. Typing someone else's email at checkout must never reveal their other orders.

## 6. "Ledger accounts": answered 2026-12-15

**Your answer:** "Ledger accounts" isn't a feature. It's a mindset: the numbers always align, are true, and are protected from fakes and wrong information. There is no wallet, no store credit and no stored balance. The rules below are how that mindset shows up in accounts:
I've read "math ledger accounts" as: **every account's money reconciles exactly, the way a ledger does.** That means:

`paid_total(account) − completed_refunds(account) = net_revenue(account)`

- It's computed from `payments` and `refunds`, never stored as a balance that could drift.
- Every order's own guards still hold: `total = subtotal + delivery_fee`, one paid payment per order, refunds capped at what was paid.
- A daily check (in PostgreSQL, and in BigQuery after loading) sums every account's net and compares it with the shop's total. Any difference raises an alert (standard S7).
- Guest orders reconcile under one "guest" bucket.

- **Against fakes:** an account exists only after a link is opened from the inbox, so typed addresses never become accounts. Orders join an account only by the verified-address rules in section 5.

## 7. Security and POPIA
Follows `docs/privacy/PRIVACY_STANDARD.md`:
- lookups and joins use `email_key` (keyed HMAC-SHA-256), never the address;
- the address itself is kept only to send links;
- accounts go on the security review register before go-live.

- **Sign-in links:**
  - 32 random bytes; only the hash is stored; single use; valid 15 minutes;
  - at most 3 requests per email per hour;
  - the same reply whether or not the email exists, so no one can test which emails have accounts.
- **Sessions:** a new account cookie at sign-in (never one the browser brought); httponly + SameSite=Lax (+ Secure on https); "sign out everywhere" revokes every linked browser.
- **Requests:** the existing same-origin checks on POST; no account data in URLs.
- **Logs and events:** `account_id` never appears in the event log, only `account_key`; emails never appear (the `scrub()` rules apply).
- **POPIA:**
  - The purpose is stated at the moment of asking.
  - Marketing is a separate, optional consent.
  - Access request: an export of the account's own data.
  - Close account: the account's personal fields are cleared. Orders are kept for the period the law and accounting require (**the exact period still needs checking**), with contact details removed once that period ends.
  - Operators: Google for email sending; the operator agreement is already an open item.

## 8. Rollout, each step with its proof
| Step | Builds | Proven by |
|---|---|---|
| A **(built)** | Tables, account-key derivation, claim rules, behind `ACCOUNTS_ENABLED=0` (off by default) | Tests: claim rules (including "typed someone else's email"), link expiry and single use, new account cookie: `tests/test_accounts.py` |
| B **(built)** | "Keep your pieces" on the order page + email link + sign-in on Your pieces | Browser run: order → link → second browser signs in → sees the same orders (saved pieces wait for step C) |
| C | Saved pieces sync (localStorage ↔ `saved_items`, merged on sign-in) | Test: merging keeps both lists and never drops a piece |
| D | Account ledger check + BigQuery `account_key` | Daily reconciliation equals shop totals on synthetic data |
| E | Turn on for real shoppers | Decisions below made; POPIA wording approved |

Conversion measures, each defined once (S10):
- **account opt-in rate:** order pages shown → links opened;
- **returning-buyer rate:** accounts with 2 or more orders;
- **saved → cart rate.**

## 9. Decisions needed
1. ~~**Sign-in method:** email link (recommended) or password.~~ **Answered: email link** (2026-12-15). Passkeys come later as an optional prompt after sign-in: `docs/security/SECURITY_TESTING.md` section 4. Session timeouts (sign-out of unattended browsers) are built: section 8 there.
2. ~~**"Ledger accounts":** is section 6 what you meant?~~ **Answered: a mindset, not a feature** (2026-12-15). See section 6.
3. **Retention period for closed accounts.** Still open; this is what it means:
   - **Closed** means the account itself is ended. Either the shopper asks us to delete it (their POPIA right), or we close it after confirmed abuse.
   - Signing out, or signing in again later, never closes an account.
   - When an account closes, its sign-ins end at once, and its address and links are cleared.
   - **The question:** how long we must keep the *orders* (money records) afterwards.
   - **Verified:** the Tax Administration Act, section 29, requires records to be kept **five years** from the date the return was submitted ([SARS: record keeping](https://www.sars.gov.za/businesses-and-employers/record-keeping/)). Electronic records must be kept in South Africa unless SARS authorises otherwise. Our BigQuery dataset is in `africa-south1`.
   - **Not verified:** whether the Companies Act adds a longer period. That depends on whether the shop trades as a company. **Ask your accountant.**
   - **Proposal:** keep the order and payment rows for the legal period, but remove the name, email and phone once the order is delivered and the returns window has closed. Only the keyed `customer_key` stays.
4. **Who can see accounts on the staff side:** today the ops pages show no customer accounts. Should Kamo and you see a customer's order history?
5. **When to build:** steps A to C can run on SQLite now. Real use needs hosting (see `docs/data/DATA_PLATFORM_STRATEGY.md`).
