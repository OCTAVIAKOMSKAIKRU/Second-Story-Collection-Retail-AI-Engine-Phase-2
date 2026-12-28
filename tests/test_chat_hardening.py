"""The /chat endpoint: origin, request size, rate limits; and redaction of what shoppers type.

All personal data here is synthetic: numbers follow the South African format but belong to nobody.
"""
import io
import time

import pytest

from app import CHAT_MAX_BYTES, create_app
from store.privacy import redact
from store.translate import RateLimit


def chat_events(app):
    lines = []
    for p in sorted((app.config["TMP"] / "events").glob("*.jsonl")):
        lines += [line for line in p.read_text(encoding="utf-8").splitlines() if '"chat_question"' in line]
    return lines


# ---- origin ---------------------------------------------------------------------------------

def test_cross_site_chat_is_refused_before_any_work(app, client):
    r = client.post("/chat", json={"message": "hello"}, headers={"Origin": "https://elsewhere.example"})
    assert r.status_code == 403
    assert r.get_json()["status"] == "error"
    assert chat_events(app) == []


def test_same_site_and_no_origin_chat_still_work(client):
    assert client.post("/chat", json={"message": "hello"}, headers={"Origin": "http://localhost"}).status_code == 200
    assert client.post("/chat", json={"message": "hello"}).status_code == 200  # e.g. curl, server-to-server


def test_allowed_origins_may_still_call_chat(tmp_path, notifier, monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://prototype.example")
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "events"), whatsapp_number="",
                     payment_providers={}, alert_notifier=notifier)
    c = app.test_client()
    assert c.post("/chat", json={"message": "hello"}, headers={"Origin": "https://prototype.example"}).status_code == 200
    assert c.post("/chat", json={"message": "hello"}, headers={"Origin": "https://other.example"}).status_code == 403


# ---- size -----------------------------------------------------------------------------------

def test_large_chat_body_is_refused_before_parsing(app, client):
    big = '{"message": "' + "a" * (CHAT_MAX_BYTES + 10) + '"}'
    r = client.post("/chat", data=big, content_type="application/json")
    assert r.status_code == 413
    assert r.get_json()["status"] == "error"
    assert chat_events(app) == []


def test_large_chunked_chat_body_without_length_is_refused(app, client):
    body = io.BytesIO(b'{"message": "' + b"a" * (CHAT_MAX_BYTES * 3) + b'"}')
    r = client.post("/chat", input_stream=body, content_type="application/json",
                    headers={"Transfer-Encoding": "chunked"}, environ_overrides={"wsgi.input_terminated": True})
    assert r.status_code == 413
    assert chat_events(app) == []


def test_deeply_nested_json_is_a_bad_request_not_a_crash(app, client):
    r = client.post("/chat", data="[" * 16000, content_type="application/json")
    assert r.status_code == 400
    assert chat_events(app) == []


def test_the_size_limit_is_for_chat_only(client):
    # A large form elsewhere is judged on its content, never refused for its size.
    r = client.post("/checkout", data={"name": "Test Shopper", "notes": "n" * (CHAT_MAX_BYTES * 2)})
    assert r.status_code != 413
    r = client.post("/webhooks/demo", data="x" * (CHAT_MAX_BYTES * 2), content_type="application/json")
    assert r.status_code != 413


# ---- rate limits ----------------------------------------------------------------------------

def small_limits(app, session_count, address_count):
    app.config["CHAT_LIMITS"] = (RateLimit(count=session_count, window=60), RateLimit(count=address_count, window=60))


def test_a_browser_session_is_rate_limited(app, client):
    small_limits(app, session_count=3, address_count=100)
    for _ in range(3):
        assert client.post("/chat", json={"message": "hello"}).status_code == 200
    r = client.post("/chat", json={"message": "hello"})
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) >= 1
    assert "try again" in r.get_json()["message"]
    assert len(chat_events(app)) == 3  # the refused call is not logged as a question


def test_dropping_cookies_does_not_escape_the_address_limit(app):
    small_limits(app, session_count=100, address_count=3)
    codes = [app.test_client().post("/chat", json={"message": "hello"}).status_code for _ in range(5)]  # new cookie jar each time
    assert codes == [200, 200, 200, 429, 429]


def test_forwarded_for_is_not_trusted_for_the_limit(app):
    small_limits(app, session_count=100, address_count=2)
    codes = [app.test_client().post("/chat", json={"message": "hello"},
                                    headers={"X-Forwarded-For": f"198.51.100.{i}"}).status_code for i in range(4)]
    assert codes == [200, 200, 429, 429]


def test_default_limits_leave_room_for_a_real_shopper(app, client):
    for _ in range(25):  # far more than a shopper asks in a few minutes
        assert client.post("/chat", json={"message": "hello"}).status_code == 200


def test_rate_limit_memory_stays_bounded():
    clock = [1000.0]
    lim = RateLimit(count=5, window=600, clock=lambda: clock[0], max_keys=100)
    for i in range(5000):  # every caller new, all inside one window
        assert lim.allow(f"k{i}")
    assert len(lim.hits) <= 100


def test_retry_after_counts_down():
    clock = [1000.0]
    lim = RateLimit(count=1, window=60, clock=lambda: clock[0])
    assert lim.allow("a") and not lim.allow("a")
    assert lim.retry_after("a") == 60
    clock[0] += 45
    assert lim.retry_after("a") == 15
    assert lim.retry_after("never-seen") == 0


# ---- redaction ------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "call (082) 123-4567 please",
    "my number is 27821234567",
    "ring +27 (0)82 123 4567",
    "phone 082.123.4567",
    "ID:9001015009087x",
    "acc 1234567890",
    "account no: 12345678",
    "0821234567",
    "+27 82 123 4567",
    "083/123/4567",
    "0 8 2 1 2 3 4 5 6 7",
])
def test_redact_removes_numbers_that_identify_people(text):
    out = redact(text)
    assert not any(ch.isdigit() for ch in out), out


@pytest.mark.parametrize("text", [
    "Is the R12 500 table still here?",
    "R 39 544 in total",
    "What about SSC-0012?",
    "My order SS-62597F5F007D",
    "Delivered on 2026-12-16 at 14:30",
    "Will a 120 x 80 cm rug fit?",
    "Size 38 shoes, 2 pairs",
    "Ordered 16/12/2026, delivered 23/12/2026",
    "Grades 1 2 3 4 5 on a 0 to 5 scale",
])
def test_redact_keeps_shop_words_readable(text):
    assert redact(text) == text


def test_redact_is_fast_on_hostile_input():
    hostile = ["a" * 200_000, "1" * 200_000, "0 " * 100_000, "+27(" * 50_000, "a@" * 100_000, "a." * 100_000]
    for text in hostile:
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 1.0, text[:10]
