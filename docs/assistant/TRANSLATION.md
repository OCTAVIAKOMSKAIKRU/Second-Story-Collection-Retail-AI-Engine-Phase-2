# Assistant in every South African language (Botlhale AI)

Status: **built and tested against a fake Botlhale; not yet run against the real API.**

## What it does
A shopper can ask in isiZulu, Afrikaans, Sesotho, isiXhosa or any of the 11 languages Botlhale lists.

1. If the message is mostly English (or our own catalogue words), nothing is sent anywhere, so it costs nothing.
2. Otherwise emails, phone numbers and long digit runs are removed (`store/privacy.redact`). The text then goes to Botlhale `POST /translate/v2`, which returns English and the language it detected.
3. The retrieval assistant answers the English question from **our** listings and policies, exactly as before: same sources, same handoff rule.
4. The answer is translated back into the shopper's language. The chat marks it "Translated into isiZulu by Botlhale AI" with a **Show English** toggle, so the original wording of our records is always one tap away.

**If anything fails, the shopper still gets an answer in English.** That covers a missing key, a network error, the budget or rate limit, a language outside the 11, or Botlhale's monthly quota being used up (HTTP 429).

On a handoff, the WhatsApp message carries the shopper's **own words**, not the translation.

## Turn it on (Windows PowerShell, on the machine that runs the shop)
Get the API key and organisation id from the Botlhale dashboard. Don't paste them into chats, commits or tickets.

```powershell
setx BOTLHALE_API_KEY "<from the dashboard>"
```

```powershell
setx BOTLHALE_ORG_ID "<your org id>"
```

Optional: change the monthly cost guard (characters per calendar month; default 100000).

```powershell
setx BOTLHALE_MONTHLY_CHARS "100000"
```

Open a new terminal, then:

```powershell
.venv\Scripts\python scripts\validate_local.py
```

It should show `translation env  Botlhale translation: ON, 0 of 100,000 characters used this month`.

## Guards
| Guard | Where | Default |
|---|---|---|
| Monthly character budget, counted on disk (`data/translate_usage.json`, not in git) | `MonthlyBudget` | 100,000; WARN in the validator at 80% |
| Per-browser rate limit on translated messages | `RateLimit` | 12 per 10 minutes |
| Botlhale says the quota is used up (429) | `BotlhaleTranslator` | pause calls for 1 hour |
| Personal details removed before sending | `redact` | always |
| Key never logged; the key goes only to `/auth/generate`, and translations carry a short-lived bearer token | `BotlhaleTranslator` | always |

The 100,000 default is our own cost guard, **not** a Botlhale number. Set it once their pricing is confirmed.

## Before real shoppers use it
- **POPIA:** translations go to Botlhale. Their v2 endpoint says it caches translations, so they are kept on their side. Confirm with them, in writing, where the data is processed and how long it is kept, and sign an operator agreement.
- **Quality:** write 10–20 real questions per language the pilot users speak, with the answer each should get. Run them and have a speaker check the wording. The facts can't drift (they come from our records), but the phrasing can.
- **Measure:** `chat_question` events now carry `lang` and `outcome` (`translated`, `rate_limited`, `failed:…`, `unsupported_language`). Watch how often each happens in the pilot.
