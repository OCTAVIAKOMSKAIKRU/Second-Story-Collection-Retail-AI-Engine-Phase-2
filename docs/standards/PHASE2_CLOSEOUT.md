# Phase 2 close-out

**Date:** 16 December 2026 · **Status:** Phase 2 closed. Phase 3 starts with the entry conditions in §4.
**Evidence:** `docs/standards/PHASE2_FINALISATION_RUN.md` (runs, scores, decisions) and the commits on `main`.

## 1. Verdict: can Phase 2 stop?

**Yes, for Phase 2's scope.** That scope is the intent model in `main.py` and the shop it grew into, running on
synthetic data with payments off. Phase 2 is not ready for real shoppers, and was never meant to be: real users
are Phase 3, and §4 lists what has to be true before the first one arrives.

## 2. What Phase 2 ends with

| Area | Final state | Verified by |
|---|---|---|
| Phase 2 model (`main.py`) | Loads on the pinned TensorFlow 2.15; retrained on intents-v3 (8 topics) | Real-model run on a scratch copy |
| What it says | Only `data/store_facts.json` answers, behind guardrails: confidence ≥ 0.75; the question's words must back the model's topic; order questions go to a person | 30 held-out questions: 23 right, **0 wrong**, 7 handoffs (`scripts/phase2_eval.py`) |
| Shop assistant | Answers from the same facts; on a product page, condition questions (marks, damage, wear, defects, scuffs, cracks) answer with that piece's own notes | `tests/test_assistant.py` |
| Returns | Published: within 30 days of delivery, with the order number as proof of purchase; refund or swap; faulty appliances under the 6-month warranty. The returns tool enforces the window (`--late` records an exception) | `tests/test_fulfilment.py` |
| Location and the free option | Cape Town based, no walk-in store; free **Cape Town meet-up** at a safe public spot agreed on WhatsApp (owner to confirm) | Pages and assistant checked |
| WhatsApp | The shop's number from `store_facts.json` (`WHATSAPP_NUMBER` overrides it); Phase 2 handoffs use it too | `tests/test_whatsapp.py`, `tests/test_phase2_bridge.py` |
| Repository | `miniconda.exe` removed from every branch's history; a fresh clone is 0.6 MiB | Fresh clone |
| Checks | 328 tests passed, 1 skipped; `validate_local.py` 9 pass, 3 warn (local settings), 0 fail | Run on 16 December |

## 3. Data protection (POPIA) status

This is a technical checklist, not legal advice. Have someone qualified review it before real users.

**Built and tested**
- Checkout requires a consent box that states the purpose; marketing is a separate consent.
- Chat text and the Phase 2 query log are scrubbed of emails and phone and card numbers before anything is
  written. The tracked `market_intelligence.csv` holds 5 rows and none of that data.
- Event logs hold no personal data (`validate_local.py` checks every run).
- Exports carry only allow-listed fields; email becomes a keyed HMAC (`PII_HASH_KEY`), never plain SHA-256.
- WhatsApp is click-to-chat only: no API call, and nothing is sent unless the shopper sends it.
- Every personal field, where it lives and what leaves the shop is mapped in `docs/privacy/PRIVACY_STANDARD.md` §3.

**Open, and needed before real users (Phase 3)**
1. **Privacy notice page.** There is none yet. It should say who the responsible party is and how to reach them,
   what is collected and why, shoppers' rights (access, correction, objection), and how to complain to the
   Information Regulator. Link it from the consent box and the footer.
2. **Operator agreements (the DPAs).** A written agreement with each service that processes shoppers' data for
   the shop: the payment provider (Ozow or Peach), the host, Gmail (alerts and sign-in emails), and Botlhale if
   translation is switched on.
3. **Information Officer.** Name one and register them with the Information Regulator.
4. **Retention periods.** Still "to confirm" for names, emails, phones and backups (privacy standard §3).
5. **Set `PII_HASH_KEY`** in the real environment, kept in a secret store and never in git.
6. **Security review register.** Payments, outbound APIs, exports and staff pages are still "not yet"
   (privacy standard §2).

## 4. Phase 3 entry conditions and plan

**Entry conditions:** §3's open items 1–5 done, payments on in sandbox, and the owner decisions in §5 made.

**Plan, as the owner set it (16 December).** The details below are proposals until the owner confirms them.
- **50 users, test and real.** Test users sign up knowing they are testing, with consent for how their sessions
  are used (privacy notice §3.1 first). Real users only after the operator agreements are in place.
- **An agent system that attacks the site, to learn agentic user discovery.** Agents play shoppers built from
  case studies of real user types. They run only against a staging copy with synthetic data, never production
  or real shoppers' data, and their traffic is labelled so it never counts as real demand in reports.
- **South African conditions to simulate (proposed):** slow and dropping mobile connections, low-end Android
  phones, prepaid data (page weight matters), load-shedding interrupting a checkout halfway, shared phones,
  and questions in more than one language.
- **Delivery beyond Cape Town** (Johannesburg and nationwide): the PAXI, Postnet and Courier Guy options exist
  in the facts. Fulfilling them at scale is Phase 3 and 4 work.

## 5. Owner decisions still open
- Confirm the **Cape Town meet-up** wording, and the facts still marked "owner to confirm" (delivery, grading,
  warranty). The policies page shows the draft label until then.
- **Rename the legacy delivery id `woodstock`?** Shoppers never see it, but renaming it changes stored orders,
  reports and exports. That needs a planned migration with a backup.
- **GitHub copy of `miniconda.exe`.** GitHub's hidden pull-request refs for PRs 1–17 still hold it. Only GitHub
  Support can remove them, and normal clones don't download them.
- **Product tile outline.** On two-line titles, the decorative square crosses the text. Keep, soften or move it.
