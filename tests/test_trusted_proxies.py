"""TRUSTED_PROXIES: behind a reverse proxy, limits count shoppers, not the proxy. Synthetic addresses only
(RFC 5737 documentation ranges)."""
import pytest

from app import create_app, trusted_proxies_from_env
from store.translate import RateLimit

PROXY = {"REMOTE_ADDR": "10.0.0.2"}  # the proxy's own address, as the shop sees the connection


def make_app(tmp_path, notifier, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("TRUSTED_PROXIES", raising=False)
    else:
        monkeypatch.setenv("TRUSTED_PROXIES", value)
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "events"), whatsapp_number="",
                     payment_providers={}, alert_notifier=notifier)
    app.config["CHAT_LIMITS"] = (RateLimit(count=100, window=60), RateLimit(count=2, window=60))
    return app


def ask(app, forwarded_for, **headers):
    c = app.test_client()  # a new cookie jar: a new browser session each time
    return c.post("/chat", json={"message": "hello"}, environ_base=PROXY,
                  headers={"X-Forwarded-For": forwarded_for, **headers}).status_code


@pytest.mark.parametrize("value, expected", [
    (None, (0, False)), ("", (0, False)), ("0", (0, False)), ("1", (1, False)), (" 2 ", (2, False)),
    ("-1", (0, True)), ("one", (0, True)), ("1.5", (0, True)), ("6", (0, True)),
])
def test_setting_is_parsed_strictly_and_fails_closed(value, expected):
    count, problem = trusted_proxies_from_env(value)
    assert (count, problem is not None) == expected


def test_off_by_default_shoppers_behind_a_proxy_share_one_limit(tmp_path, notifier, monkeypatch):
    app = make_app(tmp_path, notifier, monkeypatch, None)
    assert [ask(app, f"203.0.113.{i}") for i in range(3)] == [200, 200, 429]


def test_with_one_trusted_proxy_each_shopper_has_their_own_limit(tmp_path, notifier, monkeypatch):
    app = make_app(tmp_path, notifier, monkeypatch, "1")
    assert [ask(app, f"203.0.113.{i}") for i in range(4)] == [200, 200, 200, 200]
    assert [ask(app, "203.0.113.50") for _ in range(3)] == [200, 200, 429]


def test_a_shopper_cannot_escape_the_limit_by_adding_their_own_forwarded_for(tmp_path, notifier, monkeypatch):
    """The proxy appends the address it saw; only that last entry is trusted, not what the client wrote."""
    app = make_app(tmp_path, notifier, monkeypatch, "1")
    codes = [ask(app, f"198.51.100.{i}, 203.0.113.9") for i in range(4)]
    assert codes == [200, 200, 429, 429]


def test_an_invalid_setting_leaves_forwarded_for_untrusted(tmp_path, notifier, monkeypatch):
    app = make_app(tmp_path, notifier, monkeypatch, "lots")
    assert app.config["TRUSTED_PROXIES"] == 0
    assert [ask(app, f"203.0.113.{i}") for i in range(3)] == [200, 200, 429]


def test_https_origin_matches_when_the_proxy_ends_tls(tmp_path, notifier, monkeypatch):
    """The proxy speaks https to the shopper and http to the shop; Origin is checked against what the shopper saw."""
    headers = {"Origin": "https://shop.example", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "shop.example"}
    on = make_app(tmp_path, notifier, monkeypatch, "1")
    assert ask(on, "203.0.113.7", **headers) == 200
    off = make_app(tmp_path / "off", notifier, monkeypatch, None)
    assert ask(off, "203.0.113.7", **headers) == 403
    cookie = on.test_client().get("/", environ_base=PROXY, headers=headers).headers.get("Set-Cookie", "")
    assert "Secure" in cookie  # the session cookie is marked Secure, as the shopper's connection is https


def test_staff_pages_still_refuse_requests_through_a_proxy(tmp_path, notifier, monkeypatch):
    monkeypatch.delenv("OPS_KEY", raising=False)
    app = make_app(tmp_path, notifier, monkeypatch, "1")
    r = app.test_client().get("/ops/alerts", environ_base={"REMOTE_ADDR": "127.0.0.1"},
                              headers={"X-Forwarded-For": "127.0.0.1"})
    assert r.status_code == 404
