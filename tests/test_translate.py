"""Botlhale translation layer: other SA languages in and out, facts still only from our records.

Everything runs against a fake Botlhale (no network). The key and org id are made up.
"""
import json
from urllib.parse import parse_qs, urlparse

import pytest

from app import create_app
from store.catalog import load_store
from store.knowledge import Assistant
from store.translate import (BotlhaleTranslator, MonthlyBudget, MultilingualAssistant, RateLimit,
                             TranslateError, looks_english, translator_from_env)
from store.knowledge import tokens

FAKE_KEY, FAKE_ORG = "test-refresh-key-not-real", "org-test"
ZULU_DELIVERY = "Ningithumelela kanjani ngePAXI?"          # "How do you send it to me with PAXI?"
ZULU_UNKNOWN = "Ngabe nithengisa amathayi ezimoto?"         # "Do you sell car tyres?"
TO_ENGLISH = {ZULU_DELIVERY: "How much is delivery with PAXI?", ZULU_UNKNOWN: "Do you sell car tyres?"}


class FakeBotlhale:
    def __init__(self, detected="zu-ZA", fail=None):
        self.calls, self.detected, self.fail, self.tokens = [], detected, fail, 0

    def __call__(self, method, url, headers=None, body=None, timeout=None):
        path, data = urlparse(url).path, json.loads(body)
        self.calls.append({"path": path, "headers": dict(headers or {}), "body": data})
        if path == "/auth/generate":
            self.tokens += 1
            return 200, json.dumps({"token": f"token-{self.tokens}", "expires": 600})
        if self.fail == "network":
            raise OSError("boom")
        if self.fail:
            return self.fail, json.dumps({"error": "nope"})
        if data["target_code"] == "en-ZA":
            return 200, json.dumps({"translation": TO_ENGLISH.get(data["text"], data["text"]),
                                    "detected_source_language": self.detected})
        return 200, json.dumps({"translation": f"[{data['target_code']}] {data['text']}"})

    def translations(self):
        return [c for c in self.calls if c["path"] == "/translate/v2"]


@pytest.fixture(scope="module")
def store():
    return load_store()


def make(store, tmp_path, fake, limit=100000, limiter=None, whatsapp=""):
    budget = MonthlyBudget(str(tmp_path / "usage.json"), limit)
    t = BotlhaleTranslator(FAKE_KEY, FAKE_ORG, budget, transport=fake)
    return MultilingualAssistant(Assistant(store, whatsapp), t, limiter or RateLimit(count=50))


def test_off_without_settings(tmp_path):
    assert translator_from_env(str(tmp_path), env={}) is None
    assert translator_from_env(str(tmp_path), env={"BOTLHALE_API_KEY": "x"}) is None


@pytest.mark.parametrize("message, english", [
    ("How much is delivery?", True), ("do you sell car tyres", True), ("Is the microwave scratched?", True),
    (ZULU_DELIVERY, False), ("Hoeveel kos aflewering na Durban?", False), ("Ngicela i-price ye-microwave", False),
])
def test_english_is_recognised_so_it_costs_nothing(store, message, english):
    assert looks_english(message, set(Assistant(store, "").idf), tokens) is english


def test_english_questions_never_reach_botlhale(store, tmp_path):
    fake = FakeBotlhale()
    r = make(store, tmp_path, fake).answer("How much is delivery?")
    assert fake.calls == [] and r["lang"] is None and "fact:delivery" in r["sources"]


def test_zulu_question_answered_from_our_records_in_zulu(store, tmp_path):
    fake = FakeBotlhale()
    r = make(store, tmp_path, fake).answer(ZULU_DELIVERY)
    assert r["lang"] == "zu-ZA" and r["translation"] == "translated"
    assert "fact:delivery" in r["sources"]                  # the facts came from our records
    assert r["reply"].startswith("[zu-ZA] ") and "R60" in r["reply_en"]
    into, back = fake.translations()
    assert into["body"] == {"org_id": FAKE_ORG, "text": ZULU_DELIVERY, "target_code": "en-ZA"}
    assert back["body"]["target_code"] == "zu-ZA" and back["body"]["language_code"] == "en-ZA"
    assert into["headers"]["Authorization"] == "Bearer token-1"
    # The API key goes only to /auth/generate, in the body; never as a header on translations.
    assert all(FAKE_KEY not in json.dumps(c) for c in fake.translations())
    assert fake.calls[0]["body"] == {"refresh_token": FAKE_KEY}


def test_token_is_reused_then_refreshed_on_401(store, tmp_path):
    fake = FakeBotlhale()
    bot = make(store, tmp_path, fake)
    bot.answer(ZULU_DELIVERY)
    bot.answer(ZULU_DELIVERY)
    assert fake.tokens == 1
    fake.fail = 401
    with pytest.raises(TranslateError):
        bot.translator.translate("Sawubona")
    assert fake.tokens == 2  # one fresh token was tried before giving up


def test_personal_details_are_removed_before_sending(store, tmp_path):
    fake = FakeBotlhale()
    make(store, tmp_path, fake).answer("Ngicela ningithinte ku 082 123 4567 noma ku thandi@example.com")
    sent = fake.translations()[0]["body"]["text"]
    assert "082" not in sent and "example.com" not in sent and "[phone]" in sent and "[email]" in sent


@pytest.mark.parametrize("fail", ["network", 500, 400])
def test_any_failure_falls_back_to_english(store, tmp_path, fail):
    r = make(store, tmp_path, FakeBotlhale(fail=fail)).answer(ZULU_DELIVERY)
    assert r["lang"] is None and r["translation"].startswith("failed:") and r["reply"]


def test_quota_used_up_pauses_calls(store, tmp_path):
    fake = FakeBotlhale(fail=429)
    bot = make(store, tmp_path, fake)
    bot.answer(ZULU_DELIVERY)
    n = len(fake.calls)
    assert "quota" in bot.answer(ZULU_DELIVERY)["translation"] and len(fake.calls) == n  # no further calls


def test_monthly_budget_caps_what_is_sent(store, tmp_path):
    fake = FakeBotlhale()
    bot = make(store, tmp_path, fake, limit=len(ZULU_DELIVERY) + 5)
    assert bot.answer(ZULU_DELIVERY)["translation"] == "reply_failed:our monthly translation budget is used up"
    assert bot.answer(ZULU_DELIVERY)["translation"] == "failed:our monthly translation budget is used up"
    assert json.loads((tmp_path / "usage.json").read_text())  # counted on disk, so restarts don't reset it


def test_rate_limit_per_session(store, tmp_path):
    fake = FakeBotlhale()
    bot = make(store, tmp_path, fake, limiter=RateLimit(count=1, window=600))
    assert bot.answer(ZULU_DELIVERY, session="a")["lang"] == "zu-ZA"
    assert bot.answer(ZULU_DELIVERY, session="a")["translation"] == "rate_limited"
    assert bot.answer(ZULU_DELIVERY, session="b")["lang"] == "zu-ZA"  # other shoppers unaffected


def test_unsupported_language_is_answered_in_english(store, tmp_path):
    r = make(store, tmp_path, FakeBotlhale(detected="fr-FR")).answer(ZULU_DELIVERY)
    assert r["lang"] is None and r["translation"] == "unsupported_language"


def test_handoff_keeps_the_shoppers_own_words_for_whatsapp(store, tmp_path):
    r = make(store, tmp_path, FakeBotlhale(), whatsapp="082 000 0000").answer(ZULU_UNKNOWN)
    assert r["handoff"] and r["lang"] == "zu-ZA"
    assert ZULU_UNKNOWN in parse_qs(urlparse(r["whatsapp"]).query)["text"][0]
    assert r["reply"].endswith("https://wa.me/27820000000")  # the link isn't sent for translation


def test_chat_endpoint_and_log(tmp_path, notifier):
    fake = FakeBotlhale()
    t = BotlhaleTranslator(FAKE_KEY, FAKE_ORG, MonthlyBudget(str(tmp_path / "u.json"), 100000), transport=fake)
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "ev"), whatsapp_number="",
                     payment_providers={}, alert_notifier=notifier, translator=t)
    c = app.test_client()
    assert "any South African language" in c.get("/").get_data(as_text=True)
    body = c.post("/chat", json={"message": ZULU_DELIVERY}).get_json()
    assert body["lang"] == "zu-ZA" and body["lang_label"] == "isiZulu" and "R60" in body["reply_en"]
    assert body["reply_en"] != body["reply"] and body["context_echo"] == "01_Home"
    logged = [json.loads(l) for f in (tmp_path / "ev").glob("*.jsonl") for l in f.open()]
    chat = [e for e in logged if e["event_type"] == "chat_question"][-1]
    assert chat["lang"] == "zu-ZA" and chat["outcome"] == "translated"
    assert FAKE_KEY not in json.dumps(logged) and "token-1" not in json.dumps(logged)
