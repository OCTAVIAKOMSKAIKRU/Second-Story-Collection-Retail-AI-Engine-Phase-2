"""Shoppers can ask in any South African language; answers still come only from our records.

Botlhale AI (https://docs.api.botlhale.ai, API v2.3.0) translates, nothing more:

    shopper's words --redact--> Botlhale -> English -> our retrieval assistant -> English answer
    English answer  ----------> Botlhale -> the shopper's language

So a translation can change how an answer is worded, never which facts it states, and the
assistant's sources and handoff rules are unchanged. Anything that goes wrong (no key, network,
budget, rate limit, an unsupported language) falls back to answering in English.

Settings (all unset = off; values are never logged or printed):
  BOTLHALE_API_KEY          the API key ("refresh token") from the Botlhale dashboard
  BOTLHALE_ORG_ID           the organisation id the key belongs to
  BOTLHALE_BASE_URL         default https://api.botlhale.ai
  BOTLHALE_MONTHLY_CHARS    characters we may send per calendar month (default 100000); a guard
                            on cost while pricing is unconfirmed, not a number from Botlhale
"""
import json
import math
import os
import re
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from store.knowledge import tokens as _tokens
from store.payments import urllib_transport
from store.privacy import redact

ENGLISH = "en-ZA"
# The eleven languages the Botlhale docs list, by the codes they use.
LANGUAGES = {
    "en-ZA": "English", "af-ZA": "Afrikaans", "zu-ZA": "isiZulu", "xh-ZA": "isiXhosa", "nr-ZA": "isiNdebele",
    "ss-ZA": "siSwati", "st-ZA": "Sesotho", "tn-ZA": "Setswana", "nso-ZA": "Sepedi", "ts-ZA": "Xitsonga",
    "ve-ZA": "Tshivenda",
}
_URL = re.compile(r"https://\S+")

# Words that mark a message as English, on top of the assistant's own vocabulary. Most English
# questions never reach Botlhale, which keeps the monthly bill to the messages that need it.
COMMON_ENGLISH = set("""
a about after again all also am an and any anything are as ask at available back be because been
before best big buy by can cheap cheaper cost costs could day days deliver delivered delivery did do
does doing don done each else even ever every fit for from get give go going good got great had has
have he hello help her here hey hi him his how i if in is it its just know last left let like long
look looking make many may me more most much must my need new no not now of off ok okay on one only
or order other our out over pay please price really right same see sell sells send she should show
size so some still such sure take tell than thank thanks that the their them then there these they
thing this those through time to today too try up us use used very want was way we well were what
when where which while who why will with would yes yet you your
""".split())


class TranslateError(RuntimeError):
    """A translation could not be made. The message is safe to log: no key, no shopper text."""


class MonthlyBudget:
    """Characters sent this calendar month, kept in a small JSON file so restarts don't reset it."""

    def __init__(self, path, limit, clock=time.time):
        self.path, self.limit, self.clock = path, int(limit), clock
        self._lock = threading.Lock()

    def _month(self):
        return datetime.fromtimestamp(self.clock(), timezone.utc).strftime("%Y-%m")

    def _read(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def used(self):
        return int(self._read().get(self._month(), 0))

    def spend(self, chars):
        """Count chars against this month; False (nothing counted) if that would pass the limit."""
        with self._lock:
            data, month = self._read(), self._month()
            if data.get(month, 0) + chars > self.limit:
                return False
            data = {month: data.get(month, 0) + chars}  # only the current month is kept
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
            return True


class RateLimit:
    """At most `count` calls per key per `window` seconds, kept in memory (used for translation and /chat).

    Memory stays bounded: at most `max_keys` keys are kept. Idle keys go first; if every key is busy (for
    example a client that drops its cookie on every call), the least recently seen keys are dropped.
    """

    def __init__(self, count=12, window=600, clock=time.time, max_keys=10000):
        self.count, self.window, self.clock, self.max_keys = count, window, clock, max_keys
        self.hits = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key):
        now = self.clock()
        with self._lock:
            q = self.hits[key or "anon"]
            while q and q[0] <= now - self.window:
                q.popleft()
            if len(q) >= self.count:
                return False
            q.append(now)
            if len(self.hits) > self.max_keys:
                for k in [k for k, v in self.hits.items() if not v or v[-1] <= now - self.window]:
                    del self.hits[k]
                if len(self.hits) > self.max_keys:  # all busy: keep the most recently seen 90 percent
                    keep = int(self.max_keys * 0.9)
                    for k in sorted(self.hits, key=lambda k: self.hits[k][-1])[:len(self.hits) - keep]:
                        del self.hits[k]
            return True

    def retry_after(self, key):
        """Whole seconds until `key` may call again; 0 if it may call now."""
        now = self.clock()
        with self._lock:
            q = self.hits.get(key or "anon")
            if not q or len(q) < self.count:
                return 0
            return max(1, math.ceil(q[0] + self.window - now))


class BotlhaleTranslator:
    def __init__(self, api_key, org_id, budget, base_url="https://api.botlhale.ai", transport=urllib_transport,
                 clock=time.time):
        self._key, self.org_id, self.budget = api_key, org_id, budget
        self.base = base_url.rstrip("/")
        self.transport, self.clock = transport, clock
        self._token, self._token_until = None, 0.0
        self._paused_until = 0.0  # set when Botlhale says the monthly quota is used up
        self._lock = threading.Lock()

    # ---- auth: API key -> short-lived bearer token (POST /auth/generate) ----------------------
    def _bearer(self, fresh=False):
        with self._lock:
            if fresh or not self._token or self.clock() >= self._token_until:
                status, text = self._call("POST", "/auth/generate", {"refresh_token": self._key})
                if status >= 400:
                    raise TranslateError(f"token request answered HTTP {status}")
                data = self._json(text)
                if not data.get("token"):
                    raise TranslateError("token request answered without a token")
                self._token = data["token"]
                expires = data.get("expires") or data.get("expires_in") or 600
                # The docs don't say if `expires` is seconds or a timestamp; accept either, refresh a minute early.
                ttl = expires - self.clock() if expires > 1e9 else expires
                self._token_until = self.clock() + max(30, min(ttl, 3600) - 60)
            return self._token

    def _call(self, method, path, payload, token=None):
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            return self.transport(method, self.base + path, headers=headers,
                                  body=json.dumps(payload).encode("utf-8"), timeout=8)
        except Exception as e:  # network trouble: fall back to English, never break the chat
            raise TranslateError(f"could not reach Botlhale ({e.__class__.__name__})")

    @staticmethod
    def _json(text):
        try:
            data = json.loads(text)
        except ValueError:
            raise TranslateError("Botlhale did not answer JSON")
        if not isinstance(data, dict):
            raise TranslateError("Botlhale answered an unexpected shape")
        return data

    # ---- POST /translate/v2 ----------------------------------------------------------------
    def translate(self, text, target=ENGLISH, source=None):
        """(translation, detected_source_code). Raises TranslateError instead of guessing."""
        if self.clock() < self._paused_until:
            raise TranslateError("monthly quota used up")
        text = redact(text)  # no emails, phone numbers or ID/card numbers leave the shop
        if not text:
            raise TranslateError("nothing to translate")
        if not self.budget.spend(len(text)):
            raise TranslateError("our monthly translation budget is used up")
        payload = {"org_id": self.org_id, "text": text, "target_code": target}
        if source:
            payload["language_code"] = source
        status, body = self._call("POST", "/translate/v2", payload, self._bearer())
        if status == 401:  # token expired early: one fresh try
            status, body = self._call("POST", "/translate/v2", payload, self._bearer(fresh=True))
        if status == 429:
            self._paused_until = self.clock() + 3600
            raise TranslateError("Botlhale's monthly quota is used up")
        if status >= 400:
            raise TranslateError(f"translation answered HTTP {status}")
        data = self._json(body)
        out = data.get("translation")
        if not isinstance(out, str) or not out.strip():
            raise TranslateError("translation came back empty")
        return out.strip(), data.get("detected_source_language") or source


def translator_from_env(root, env=None, transport=urllib_transport):
    env = os.environ if env is None else env
    key, org = env.get("BOTLHALE_API_KEY"), env.get("BOTLHALE_ORG_ID")
    if not key or not org:
        return None
    try:
        limit = int(env.get("BOTLHALE_MONTHLY_CHARS") or 100000)
    except ValueError:
        limit = 100000
    budget = MonthlyBudget(os.path.join(root, "data", "translate_usage.json"), limit)
    return BotlhaleTranslator(key, org, budget, env.get("BOTLHALE_BASE_URL") or "https://api.botlhale.ai", transport)


def looks_english(message, vocabulary, tokenize):
    """True when most words are English or our own catalogue words, so no translation is needed."""
    words = [w for w in re.findall(r"[a-z]+", str(message).lower()) if len(w) > 1]
    if not words:
        return True
    known = sum(1 for w in words if w in COMMON_ENGLISH or any(t in vocabulary for t in tokenize(w)))
    return known / len(words) >= 0.6


class MultilingualAssistant:
    """Wraps the retrieval assistant: translate in, answer from our records, translate out."""

    def __init__(self, assistant, translator, limiter=None):
        self.assistant, self.translator = assistant, translator
        self.limiter = limiter or RateLimit()
        self.vocabulary = set(assistant.idf)

    def answer(self, message, frame="01_Home", product_id=None, product_meta=None, session=None):
        """The assistant's result, plus `lang` and, when translated, `reply_en` and `translation`."""
        result = None
        lang, outcome = None, None
        if self.translator and not looks_english(message, self.vocabulary, _tokens):
            if not self.limiter.allow(session):
                outcome = "rate_limited"
            else:
                try:
                    english, detected = self.translator.translate(message, ENGLISH)
                    if detected in LANGUAGES and detected != ENGLISH:
                        lang = detected
                        result = self.assistant.answer(english, frame, product_id, product_meta, shown_question=message,
                                                   session=session)
                        outcome = "translated"
                    else:
                        outcome = "not_needed" if detected == ENGLISH else "unsupported_language"
                except TranslateError as e:
                    outcome = "failed:" + str(e)[:60]
        if result is None:
            return {**self.assistant.answer(message, frame, product_id, product_meta, session=session), "lang": None,
                    "translation": outcome}
        try:
            urls = _URL.findall(result["reply"])
            local, _ = self.translator.translate(_URL.sub("", result["reply"]).strip(), lang, ENGLISH)
            reply = " ".join([local, *urls])
            return {**result, "reply": reply, "reply_en": result["reply"], "lang": lang, "translation": outcome}
        except TranslateError as e:  # understood them, but can't answer in their language: English it is
            return {**result, "lang": None, "translation": "reply_failed:" + str(e)[:60]}
