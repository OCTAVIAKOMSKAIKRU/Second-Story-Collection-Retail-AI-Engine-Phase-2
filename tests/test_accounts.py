"""Accounts: sign in by email link (store/accounts.py). All addresses are synthetic (example.com)."""
import glob
import json
import os
import re
from datetime import datetime, timedelta, timezone

import pytest

from app import ACCOUNT_COOKIE, SESSION_COOKIE, create_app
from store.accounts import AccountBook, AccountError, PER_EMAIL_HOUR, PER_IP_HOUR
from store.orders import OrderBook
from store.payments import DemoProvider
from store.catalog import load_store

SYNTHETIC_KEY = "synthetic-test-key-not-a-real-secret-0123456789"
ON = {"ACCOUNTS_ENABLED": "1", "ACCOUNTS_DEMO": "1", "PII_HASH_KEY": SYNTHETIC_KEY}
ORIGIN = {"Origin": "http://localhost"}


@pytest.fixture
def acc_app(tmp_path, notifier):
    app = create_app(store_db=str(tmp_path / "store.db"), events_dir=str(tmp_path / "events"), whatsapp_number="",
                     payment_providers={"demo": DemoProvider(env={"PAYMENTS_DEMO": "1"})}, alert_notifier=notifier,
                     accounts_env=ON)
    app.config["TESTING"] = True
    return app


def place(client, email, item="SSC-0001"):
    client.get("/checkout")
    r = client.post("/api/orders", headers=ORIGIN, json={"items": [item], "delivery_id": "cpt_drop", "name": "Synthetic Shopper",
                                                         "email": email, "phone": "0820000001", "consent": True})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["order_id"]


def sid(client):
    c = client.get_cookie(SESSION_COOKIE)
    return c.value if c else None


def outbox_link(client):
    page = client.get("/account/outbox").get_data(as_text=True)
    m = re.search(r'href="(/account/verify#t=[^"]+)"', page)
    return m.group(1).replace("&amp;", "&") if m else None


def sign_in(client, link):
    token = link.split("t=", 1)[1]
    assert "Sign in on this browser?" in client.get(link).get_data(as_text=True)
    return client.post("/account/verify", headers=ORIGIN, data={"token": token})


# ---- off unless every piece is there -------------------------------------------------------------

def test_accounts_are_off_by_default(client):
    assert client.get("/account/sign-in").status_code == 404
    assert client.post("/account/link", data={"email": "a@example.com"}).status_code == 404
    assert "Keep them on any device" not in client.get("/profile").get_data(as_text=True)


@pytest.mark.parametrize("env", [
    {"ACCOUNTS_ENABLED": "1", "ACCOUNTS_DEMO": "1"},                                   # no hash key
    {"ACCOUNTS_ENABLED": "1", "ACCOUNTS_DEMO": "1", "PII_HASH_KEY": "too-short"},      # key too short
    {"ACCOUNTS_ENABLED": "1", "PII_HASH_KEY": SYNTHETIC_KEY},                          # no way to send links
    {"ACCOUNTS_ENABLED": "1", "PII_HASH_KEY": SYNTHETIC_KEY, "ALERT_SMTP_USER": "shop@example.com",
     "ALERT_SMTP_PASSWORD": "synthetic", "PUBLIC_BASE_URL": "http://shop.example.com"},  # links over plain http
    {**ON, "OZOW_ENV": "production"},                                                    # demo next to live money
    {**ON, "PEACH_ENV": "live"},
])
def test_sign_in_stays_off_unless_every_piece_is_safe(tmp_path, notifier, env):
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "e"), whatsapp_number="",
                     payment_providers={}, alert_notifier=notifier, accounts_env=env)
    assert app.config["ACCOUNTS"] is None and app.config["ACCOUNTS_MODE"] == "off"
    assert app.test_client().get("/account/sign-in").status_code == 404


@pytest.mark.parametrize("environ, headers", [
    ({"REMOTE_ADDR": "203.0.113.5"}, {}),                              # a hosted or shared server
    ({"REMOTE_ADDR": "192.168.1.20"}, {}),                             # another computer on the LAN
    ({"REMOTE_ADDR": "127.0.0.1"}, {"X-Forwarded-For": "203.0.113.5"}),  # through a proxy on this computer
])
def test_demo_sign_in_serves_only_this_computer(acc_app, environ, headers):
    """The demo outbox gives the link to whoever asks, so anyone else could sign in as any address and see that
    person's orders. Away from this computer, demo accounts behave as if they were off."""
    victim, other = acc_app.test_client(), acc_app.test_client()
    oid = place(victim, "victim@example.com")
    for path in ("/account/sign-in", "/account/outbox", "/account/verify"):
        assert other.get(path, environ_base=environ, headers=headers).status_code == 404, path
    for path in ("/account/link", "/account/verify", "/account/claim", "/account/sign-out"):
        r = other.post(path, environ_base=environ, headers={**ORIGIN, **headers}, data={"email": "victim@example.com"})
        assert r.status_code == 404, path
    assert "Keep them on any device" not in other.get("/profile", environ_base=environ, headers=headers).get_data(as_text=True)
    assert oid not in other.get("/profile", environ_base=environ, headers=headers).get_data(as_text=True)
    assert outbox_link(other) is None                                   # the refused request queued nothing
    victim.post("/account/link", headers=ORIGIN, data={"email": "victim@example.com"})
    assert outbox_link(victim)                                           # on this computer the demo still works


# ---- the journey ---------------------------------------------------------------------------------

def test_order_then_one_tap_link_then_any_device(acc_app):
    a = acc_app.test_client()
    order_id = place(a, "Shopper.One@Example.com ")
    assert "Keep this order on any device" in a.get(f"/order/{order_id}").get_data(as_text=True)
    r = a.post("/account/link", headers=ORIGIN, data={"order_id": order_id})
    assert "a sign-in link is on its way" in r.get_data(as_text=True)
    link = outbox_link(a)
    assert link

    before = sid(a)
    a.set_cookie(ACCOUNT_COOKIE, "planted-by-someone-else")   # a cookie the browser brought is never adopted
    assert sign_in(a, link).status_code == 302
    acc_cookie = a.get_cookie(ACCOUNT_COOKIE).value
    assert acc_cookie != "planted-by-someone-else" and len(acc_cookie) >= 40  # brand new (no session fixation)
    assert sid(a) == before                                   # the shop session is left alone...
    assert "data-pay" in a.get(f"/order/{order_id}").get_data(as_text=True)  # ...so this browser can still pay
    page = a.get("/profile").get_data(as_text=True)
    assert "Signed in as" in page and "s•••@example.com" in page and order_id in page
    assert "shopper.one@example.com" not in page.lower()      # the full address is never shown
    assert sign_in_post(a, link).status_code == 400           # a link works once

    b = acc_app.test_client()                                 # a second device
    assert order_id not in b.get("/profile").get_data(as_text=True)
    b.get("/account/sign-in")
    b.post("/account/link", headers=ORIGIN, data={"email": "shopper.one@example.com"})
    assert sign_in(b, outbox_link(b)).status_code == 302
    profile_b = b.get("/profile").get_data(as_text=True)
    assert order_id in profile_b
    assert "Complete payment" not in profile_b and "from the browser that placed it" in profile_b
    order_b = b.get(f"/order/{order_id}")
    assert order_b.status_code == 200 and "data-pay" not in order_b.get_data(as_text=True)  # payment stays put


def sign_in_post(client, link):
    return client.post("/account/verify", headers=ORIGIN, data={"token": link.split("t=", 1)[1]})


def test_opening_the_link_page_does_not_use_it(acc_app):
    a = acc_app.test_client()
    a.get("/account/sign-in")
    a.post("/account/link", headers=ORIGIN, data={"email": "scan@example.com"})
    link = outbox_link(a)
    a.get(link)
    a.get(link)                                               # e.g. an email scanner pre-opening it
    assert sign_in_post(a, link).status_code == 302


def test_same_reply_whatever_the_address(acc_app):
    a = acc_app.test_client()
    a.get("/account/sign-in")
    replies = {a.post("/account/link", headers=ORIGIN, data={"email": e}).get_data(as_text=True)
               for e in ("nobody@example.com", "not-an-email", "nobody@example.com", "nobody@example.com",
                         "nobody@example.com")}                # valid, invalid, then over the per-address limit
    assert len(replies) == 1


def test_honeypot_sends_nothing(acc_app):
    a = acc_app.test_client()
    a.get("/account/sign-in")
    r = a.post("/account/link", headers=ORIGIN, data={"email": "bot@example.com", "website": "http://spam.example"})
    assert r.status_code == 200 and outbox_link(a) is None


def test_cross_site_posts_are_refused(acc_app):
    a = acc_app.test_client()
    a.get("/account/sign-in")
    evil = {"Origin": "https://evil.example"}
    assert a.post("/account/link", headers=evil, data={"email": "x@example.com"}).status_code == 403
    a.post("/account/link", headers=ORIGIN, data={"email": "x@example.com"})
    assert a.post("/account/verify", headers=evil, data={"token": outbox_link(a).split("t=")[1]}).status_code == 403


def test_outbox_shows_only_this_browsers_links(acc_app):
    a, b = acc_app.test_client(), acc_app.test_client()
    a.get("/account/sign-in")
    b.get("/account/sign-in")
    a.post("/account/link", headers=ORIGIN, data={"email": "mine@example.com"})
    assert outbox_link(a) and outbox_link(b) is None


def test_sign_out_everywhere(acc_app):
    a, b = acc_app.test_client(), acc_app.test_client()
    for c in (a, b):
        c.get("/account/sign-in")
        c.post("/account/link", headers=ORIGIN, data={"email": "two@example.com"})
        sign_in(c, outbox_link(c))
    assert "Signed in as" in b.get("/profile").get_data(as_text=True)
    a.post("/account/sign-out", headers=ORIGIN, data={"everywhere": "1"})
    assert "Signed in as" not in a.get("/profile").get_data(as_text=True)
    assert "Signed in as" not in b.get("/profile").get_data(as_text=True)


def test_events_never_hold_the_address(acc_app, tmp_path):
    a = acc_app.test_client()
    order_id = place(a, "private.person@example.com")
    a.post("/account/link", headers=ORIGIN, data={"order_id": order_id})
    sign_in(a, outbox_link(a))
    text = "".join(open(f).read() for f in glob.glob(str(tmp_path / "events" / "*.jsonl")))
    assert "account_signed_in" in text and "account_link_requested" in text
    assert "private.person" not in text and "example.com" not in text


# ---- the claim rules (where mistakes would leak data) ---------------------------------------------

class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t


@pytest.fixture
def book(tmp_path):
    orders = OrderBook(str(tmp_path / "store.db"), load_store())
    clock = Clock()
    return orders, AccountBook(orders, SYNTHETIC_KEY.encode(), clock=clock), clock


def order(orders, email, session, item):
    return orders.place([item], "cpt_drop", "Synthetic Shopper", email, "0820000001", True, session)["order_id"]


def test_typing_someone_elses_email_reveals_nothing(book):
    orders, accounts, _ = book
    victim_order = order(orders, "victim@example.com", "v" * 32, "SSC-0001")
    attacker_order = order(orders, "victim@example.com", "a" * 32, "SSC-0002")  # attacker typed the victim's address
    token, _ = accounts.request_link("victim@example.com")            # ...and asked for a link
    # The link goes to the victim's inbox. Even if the victim opens it in their own browser, the attacker's
    # browser gains nothing, and the attacker's order is not silently added to the victim's account.
    victim, _ = accounts.sign_in(token, "v" * 32)
    assert accounts.order_ids(victim) == [victim_order]
    assert accounts.unclaimed_count(victim) == 1          # shown as a count; added only if the victim confirms
    assert accounts.account_for("a" * 32) is None
    assert accounts.owns(victim, attacker_order) is False


def test_link_expires_after_15_minutes(book):
    _, accounts, clock = book
    token, _ = accounts.request_link("late@example.com")
    clock.t += timedelta(minutes=16)
    assert not accounts.link_valid(token)
    with pytest.raises(AccountError):
        accounts.sign_in(token, "s" * 32)


def test_no_account_until_a_link_is_opened(book):
    orders, accounts, _ = book
    accounts.request_link("typed@example.com")
    with orders._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0


def test_rate_limits(book):
    _, accounts, clock = book
    made = [accounts.request_link("flood@example.com", "198.51.100.1") for _ in range(PER_EMAIL_HOUR + 1)]
    assert all(made[:PER_EMAIL_HOUR]) and made[-1] is None                    # per address
    ip = [accounts.request_link(f"u{i}@example.com", "198.51.100.2") for i in range(PER_IP_HOUR + 1)]
    assert all(ip[:PER_IP_HOUR]) and ip[-1] is None                           # per IP address
    clock.t += timedelta(hours=1, minutes=1)
    assert accounts.request_link("flood@example.com", "198.51.100.1")  # the hour passes


def test_only_the_token_hash_is_stored_and_the_address_is_dropped(book):
    orders, accounts, _ = book
    token, _ = accounts.request_link("held@example.com")
    accounts.sign_in(token, "s" * 32)
    with orders._connect() as db:
        row = dict(db.execute("SELECT * FROM sign_in_links").fetchone())
    assert token not in json.dumps(row) and row["email"] is None and row["used_at"]


def test_adding_account_tables_backs_up_a_shop_database_first(tmp_path):
    orders = OrderBook(str(tmp_path / "store.db"), load_store())
    order(orders, "existing@example.com", "s" * 32, "SSC-0003")
    accounts = AccountBook(orders, SYNTHETIC_KEY.encode())
    assert accounts.backup_path and os.path.exists(accounts.backup_path)


def test_link_page_never_leaks_the_token_but_keeps_origin_checks_working(acc_app):
    # Found in the browser run: "Referrer-Policy: no-referrer" makes browsers send "Origin: null" on the
    # confirm POST, which the same-origin check refuses. strict-origin keeps the token URL private and the
    # Origin header real. A forged "null" origin is still refused.
    c = acc_app.test_client()
    place(c, "origin@example.com")
    c.post("/account/link", headers=ORIGIN, data={"email": "origin@example.com"})
    link = outbox_link(c)
    page = c.get(link)
    assert page.headers["Referrer-Policy"] == "strict-origin"
    assert page.headers["Cache-Control"] == "no-store"
    token = link.split("t=", 1)[1]
    assert c.post("/account/verify", headers={"Origin": "null"}, data={"token": token}).status_code == 403
    assert sign_in(c, link).status_code == 302


# ---- sessions end on the server (OWASP ASVS 5.0 V7.3, NIST SP 800-63B-4) ------------------------

def signed_in_cookie(accounts, email="timer@example.com", remember=False):
    token, _ = accounts.request_link(email)
    return accounts.sign_in(token, "s" * 32, remember=remember)[1]


def test_signed_out_after_30_minutes_without_activity(book):
    _, accounts, clock = book
    cookie = signed_in_cookie(accounts)
    clock.t += timedelta(minutes=29)
    assert accounts.account_for(cookie)                       # activity resets the idle timer...
    clock.t += timedelta(minutes=29)
    assert accounts.account_for(cookie)
    clock.t += timedelta(minutes=31)                          # ...31 minutes of nothing ends it
    assert accounts.session_state(cookie) == (None, True)
    clock.t += timedelta(seconds=1)
    assert accounts.session_state(cookie) == (None, False)    # revoked on the server: never usable again


def test_signed_out_after_12_hours_even_when_active(book):
    _, accounts, clock = book
    cookie = signed_in_cookie(accounts)
    for _ in range(36):                                       # active every 20 minutes for 12 hours
        clock.t += timedelta(minutes=20)
        assert accounts.account_for(cookie)
    clock.t += timedelta(minutes=1)
    assert accounts.session_state(cookie) == (None, True)


def test_keep_me_signed_in_lasts_7_days_idle_and_30_days_in_all(book):
    _, accounts, clock = book
    cookie = signed_in_cookie(accounts, remember=True)
    for _ in range(4):                                        # once a week for four weeks
        clock.t += timedelta(days=6, hours=23)
        assert accounts.account_for(cookie)
    clock.t += timedelta(days=2, hours=5)                     # past 30 days in all
    assert accounts.session_state(cookie) == (None, True)
    other = signed_in_cookie(accounts, "idle@example.com", remember=True)
    clock.t += timedelta(days=7, minutes=1)
    assert accounts.session_state(other) == (None, True)


def test_a_fresh_sign_in_lasts_15_minutes_for_sensitive_steps(book):
    _, accounts, clock = book
    cookie = signed_in_cookie(accounts)
    assert accounts.account_for(cookie)["recent"]
    clock.t += timedelta(minutes=16)
    assert accounts.account_for(cookie)["recent"] is False


def test_remember_sets_a_30_day_cookie_otherwise_it_ends_with_the_browser(acc_app):
    for remember, lasting in ((None, False), ("1", True)):
        c = acc_app.test_client()
        c.get("/account/sign-in")
        c.post("/account/link", headers=ORIGIN, data={"email": f"r{remember}@example.com"})
        link = outbox_link(c)
        assert 'name="remember"' in c.get(link).get_data(as_text=True)
        data = {"token": link.split("t=", 1)[1], **({"remember": remember} if remember else {})}
        r = c.post("/account/verify", headers=ORIGIN, data=data)
        cookie = [h for h in r.headers.getlist("Set-Cookie") if h.startswith(ACCOUNT_COOKIE + "=")][0]
        assert ("Max-Age=2592000" in cookie) is lasting
        assert "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_idle_sign_out_tells_the_shopper_and_clears_the_cookie(acc_app):
    c = acc_app.test_client()
    c.get("/account/sign-in")
    c.post("/account/link", headers=ORIGIN, data={"email": "idle.shopper@example.com"})
    sign_in(c, outbox_link(c))
    acc_app.config["ACCOUNTS"].clock = lambda: datetime.now(timezone.utc) + timedelta(minutes=31)
    r = c.get("/profile")
    page = r.get_data(as_text=True)
    assert "Signed in as" not in page and "signed out because this browser was left" in page
    assert any(h.startswith(ACCOUNT_COOKIE + "=;") for h in r.headers.getlist("Set-Cookie"))


def test_adding_orders_from_other_devices_needs_a_fresh_sign_in(acc_app):
    a, b = acc_app.test_client(), acc_app.test_client()
    other = place(b, "fresh@example.com")                     # placed on another device
    a.get("/account/sign-in")
    a.post("/account/link", headers=ORIGIN, data={"email": "fresh@example.com"})
    sign_in(a, outbox_link(a))
    book = acc_app.config["ACCOUNTS"]
    book.clock = lambda: datetime.now(timezone.utc) + timedelta(minutes=20)    # still signed in, not fresh
    page = a.get("/profile").get_data(as_text=True)
    assert "Email me a fresh link" in page and 'action="/account/claim"' not in page
    a.post("/account/claim", headers=ORIGIN)
    assert other not in a.get("/profile").get_data(as_text=True)              # refused without a fresh sign-in
    a.post("/account/link", headers=ORIGIN, data={"again": "1"})             # the link goes to the verified address
    book.clock = lambda: datetime.now(timezone.utc) + timedelta(minutes=21)
    sign_in(a, outbox_link(a))
    a.post("/account/claim", headers=ORIGIN)
    assert other in a.get("/profile").get_data(as_text=True)


def test_older_account_tables_gain_the_remember_column_after_a_backup(tmp_path):
    import sqlite3
    orders = OrderBook(str(tmp_path / "store.db"), load_store())
    AccountBook(orders, SYNTHETIC_KEY.encode())
    with sqlite3.connect(tmp_path / "store.db") as db:                    # as the table was before timeouts
        db.execute("ALTER TABLE account_sessions DROP COLUMN remember")
    again = AccountBook(orders, SYNTHETIC_KEY.encode())
    assert again.backup_path and os.path.exists(again.backup_path)
    with sqlite3.connect(tmp_path / "store.db") as db:
        assert "remember" in {r[1] for r in db.execute("PRAGMA table_info(account_sessions)")}


# ---- the token never reaches a server log -------------------------------------------------------

def test_sign_in_links_keep_the_token_after_the_hash(acc_app):
    # Everything after "#" stays in the browser: servers, proxies and access logs only see /account/verify.
    c = acc_app.test_client()
    c.get("/account/sign-in")
    c.post("/account/link", headers=ORIGIN, data={"email": "fragment@example.com"})
    link = outbox_link(c)
    path, _, fragment = link.partition("#")
    token = fragment.split("t=", 1)[1]
    assert path == "/account/verify" and len(token) >= 40
    page = c.get(path).get_data(as_text=True)                 # exactly what the server receives
    assert "Sign in on this browser?" in page and token not in page
    assert 'data-link-token' in page and 'data-link-missing' in page
    assert sign_in_post(c, link).status_code == 302           # the form posts the token in the body


def test_links_sent_before_the_change_still_work(acc_app):
    c = acc_app.test_client()
    c.get("/account/sign-in")
    c.post("/account/link", headers=ORIGIN, data={"email": "legacy@example.com"})
    token = outbox_link(c).split("t=", 1)[1]
    assert "Sign in on this browser?" in c.get(f"/account/verify?t={token}").get_data(as_text=True)
    assert "can't be used" in c.get("/account/verify?t=not-a-real-token").get_data(as_text=True)
    assert sign_in_post(c, f"/account/verify?t={token}").status_code == 302
