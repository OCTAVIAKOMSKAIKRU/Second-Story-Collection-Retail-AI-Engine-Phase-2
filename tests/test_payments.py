"""Payments: signatures against the providers' published examples, and the order flow with a fake
provider API. Nothing here calls Ozow or Peach Payments. All credentials below are made up."""
import base64
import hashlib
import hmac
import json
import time

import pytest

from app import create_app
from store.payments import DemoProvider, OzowProvider, PaymentError, PeachProvider

OZOW_ENV = {"OZOW_CLIENT_ID": "test-client", "OZOW_CLIENT_SECRET": "test-secret-not-real",
            "OZOW_SITE_CODE": "TST-TST-001", "PUBLIC_BASE_URL": "https://shop.example",
            "OZOW_WEBHOOK_SECRET": "whsec_" + base64.b64encode(b"k" * 24).decode()}
PEACH_ENV = {"PEACH_CLIENT_ID": "c", "PEACH_CLIENT_SECRET": "peach-secret-not-real", "PEACH_MERCHANT_ID": "m",
             "PEACH_ENTITY_ID": "8ac7a4ca68c22c4d0168c2caab2e0025", "PUBLIC_BASE_URL": "https://shop.example",
             "PEACH_WEBHOOK_SECRET": "peach-webhook-secret"}


# ---- signatures ------------------------------------------------------------------------------

OZOW_VECTOR = {  # published on Ozow Hub, "Verify a webhook signature" (originally Svix's example)
    "secret": "whsec_plJ3nmyCDGBKInavdOK15jsl",
    "body": b'{"event_type":"ping","data":{"success":true}}',
    "headers": {"svix-id": "msg_loFOjxBNrRLzqYUf", "svix-timestamp": "1731705121",
                "svix-signature": "v1,rAvfW3dJ/X/qxhsaXPOyyCGmRKsaKWcsNccKXlIktD0="},
}


def ozow_at(ts):
    return OzowProvider(env={"OZOW_WEBHOOK_SECRET": OZOW_VECTOR["secret"]}, clock=lambda: ts)


def test_ozow_signature_matches_published_vector():
    assert ozow_at(1731705121).verify_webhook(OZOW_VECTOR["headers"], OZOW_VECTOR["body"])


def test_ozow_signature_rejects_tampering_replay_and_missing_headers():
    h, body = OZOW_VECTOR["headers"], OZOW_VECTOR["body"]
    p = ozow_at(1731705121)
    assert not p.verify_webhook(h, body.replace(b"true", b"tru3"))                        # one byte of the body
    assert not p.verify_webhook({**h, "svix-signature": h["svix-signature"][:-2] + "A="}, body)  # the signature
    assert not ozow_at(1731705121 + 3600).verify_webhook(h, body)                         # replayed an hour later
    for missing in h:
        assert not p.verify_webhook({k: v for k, v in h.items() if k != missing}, body)
    assert not OzowProvider(env={}, clock=lambda: 1731705121).verify_webhook(h, body)    # no secret configured


def test_ozow_signature_accepts_any_v1_during_rotation():
    h = dict(OZOW_VECTOR["headers"])
    h["svix-signature"] = "v1,b2xkc2lnbmF0dXJl v2,ignored " + h["svix-signature"]
    assert ozow_at(1731705121).verify_webhook(h, OZOW_VECTOR["body"])


def peach_sign(secret, ts, wid, url, body):
    return hmac.new(secret.encode(), f"{ts}.{wid}.{url}.".encode() + body, hashlib.sha256).hexdigest()


def test_peach_webhook_signature():
    p = PeachProvider(env=PEACH_ENV)
    url, body = "https://shop.example/webhooks/peach", b"amount=180.00&checkoutId=abc&result.code=000.100.110"
    h = {"x-webhook-timestamp": "1765700000", "x-webhook-id": "wh_1",
         "x-webhook-signature": peach_sign(PEACH_ENV["PEACH_WEBHOOK_SECRET"], "1765700000", "wh_1", url, body)}
    assert p.verify_webhook(h, body, url)
    assert not p.verify_webhook(h, body + b"&x=1", url)
    assert not p.verify_webhook(h, body, "https://elsewhere.example/webhooks/peach")  # URL is part of the message
    assert not p.verify_webhook({**h, "x-webhook-id": "wh_2"}, body, url)


@pytest.mark.parametrize("code,expected", [
    ("000.000.000", True), ("000.100.110", True), ("000.400.110", True),
    ("000.200.100", False), ("100.396.101", False), ("800.100.100", False), ("", False)])
def test_peach_success_codes(code, expected):
    assert bool(PeachProvider.SUCCESS.match(code)) is expected


# ---- a fake provider API ---------------------------------------------------------------------

class FakeOzow:
    """Answers like the One API examples on Ozow Hub. `txn` is what the transactions call returns."""
    def __init__(self):
        self.calls, self.txn, self.payment_id = [], [], "497f6eca-6276-4993-bfeb-53cbbbba6f08"

    def __call__(self, method, url, headers=None, body=None, timeout=20):
        self.calls.append((method, url, headers, body))
        if url.endswith("/token"):
            return 200, json.dumps({"access_token": "tok", "token_type": "Bearer", "expires_in": "14400"})
        if url.endswith("/payments") and method == "POST":
            return 200, json.dumps({"id": self.payment_id, "status": "Created",
                                    "redirectUrl": f"https://pay.ozow.com/{self.payment_id}/secure"})
        if "/transactions" in url:
            return 200, json.dumps({"results": self.txn, "meta": {"totalItems": len(self.txn)}})
        return 404, "{}"


def txn(order_id, total, status="Successful"):
    return {"id": "t1", "amount": {"currency": "ZAR", "value": total}, "merchantReference": order_id,
            "status": status, "reason": None}


@pytest.fixture
def ozow_shop(tmp_path):
    fake = FakeOzow()
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "ev"), whatsapp_number="",
                     payment_providers={"ozow": OzowProvider(env=OZOW_ENV, transport=fake)})
    app.config["TESTING"] = True
    app.config["TMP"] = tmp_path
    return app, app.test_client(), fake


def place(client, customer, items=("SSC-0001",), delivery="cpt_drop"):
    r = client.post("/api/orders", json={"items": list(items), "delivery_id": delivery, **customer})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def status_of(app, order_id):
    return app.config["ORDERS"].get_public(order_id)["status"]


def test_ozow_happy_path_and_idempotency(ozow_shop, customer):
    app, client, fake = ozow_shop
    o = place(client, customer)
    r = client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"})
    assert r.status_code == 200 and r.get_json()["redirect_url"].startswith("https://pay.ozow.com/")
    create = json.loads(next(c for c in fake.calls if c[1].endswith("/payments"))[3])
    assert create["merchantReference"] == o["order_id"] and create["amount"] == {"currency": "ZAR", "value": o["total"]}
    assert create["beneficiaryReference"].isalnum()
    assert "notifyUrl" not in create  # Ozow's notifyUrl hash format isn't verified here; webhooks are
    # Built from PUBLIC_BASE_URL, not from the request (the test client's host is localhost).
    assert create["returnUrl"] == f"https://shop.example/pay/return/{o['order_id']}"

    # The shopper comes back before the bank has finished: still awaiting payment.
    fake.txn = [txn(o["order_id"], o["total"], "Incomplete")]
    client.get(f"/pay/return/{o['order_id']}")
    assert status_of(app, o["order_id"]) == "awaiting_payment"

    fake.txn = [txn(o["order_id"], o["total"])]
    assert client.get(f"/pay/return/{o['order_id']}").status_code == 303
    assert status_of(app, o["order_id"]) == "paid"
    client.get(f"/pay/return/{o['order_id']}")  # again: nothing changes, nothing breaks
    assert status_of(app, o["order_id"]) == "paid"
    assert "Status: paid" in client.get(f"/order/{o['order_id']}").get_data(as_text=True)


def test_redirect_alone_never_marks_paid(ozow_shop, customer):
    app, client, fake = ozow_shop
    o = place(client, customer)
    client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"})
    fake.txn = []  # the API knows of no transaction, whatever the browser claims
    client.post(f"/pay/return/{o['order_id']}", data={"status": "Complete", "result.code": "000.000.000"})
    assert status_of(app, o["order_id"]) == "awaiting_payment"


@pytest.mark.parametrize("bad", [
    {"amount": {"currency": "ZAR", "value": 1}},          # too little
    {"merchantReference": "SS-SOMEONEELSE"},            # another order's payment
    {"amount": {"currency": "USD", "value": None}},       # wrong currency
])
def test_mismatched_success_is_not_credited(ozow_shop, customer, bad):
    app, client, fake = ozow_shop
    o = place(client, customer)
    client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"})
    t = {**txn(o["order_id"], o["total"]), **bad}
    if t["amount"]["value"] is None:
        t["amount"]["value"] = o["total"]
    fake.txn = [t]
    client.get(f"/pay/return/{o['order_id']}")
    assert status_of(app, o["order_id"]) == "awaiting_payment"


def test_only_the_ordering_browser_can_start_payment(ozow_shop, customer):
    app, client, _ = ozow_shop
    o = place(client, customer)
    stranger = app.test_client()
    assert stranger.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"}).status_code == 404
    assert "data-pay" not in stranger.get(f"/order/{o['order_id']}").get_data(as_text=True)
    assert client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "card-sharks"}).status_code == 400
    assert client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"},
                       headers={"Origin": "https://evil.example"}).status_code == 403


def test_paid_order_cannot_be_paid_again(ozow_shop, customer):
    app, client, fake = ozow_shop
    o = place(client, customer)
    client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"})
    fake.txn = [txn(o["order_id"], o["total"])]
    client.get(f"/pay/return/{o['order_id']}")
    assert client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"}).status_code == 400


def sign_ozow(body, ts=None):
    ts = str(int(ts or time.time()))
    key = base64.b64decode(OZOW_ENV["OZOW_WEBHOOK_SECRET"][6:])
    sig = base64.b64encode(hmac.new(key, f"msg_1.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    return {"svix-id": "msg_1", "svix-timestamp": ts, "svix-signature": "v1," + sig}


def test_webhook_needs_a_valid_signature_then_asks_the_api(ozow_shop, customer):
    app, client, fake = ozow_shop
    o = place(client, customer)
    client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"})
    fake.txn = [txn(o["order_id"], o["total"])]
    body = json.dumps({"type": "transaction.complete", "data": {"id": "t1", "status": "Successful"}}).encode()

    assert client.post("/webhooks/ozow", data=body, headers={"Content-Type": "application/json"}).status_code == 401
    assert status_of(app, o["order_id"]) == "awaiting_payment"
    stale = sign_ozow(body, time.time() - 3600)
    assert client.post("/webhooks/ozow", data=body, headers=stale).status_code == 401

    assert client.post("/webhooks/ozow", data=body, headers=sign_ozow(body)).status_code == 200
    assert status_of(app, o["order_id"]) == "paid"
    # Delivered twice (Ozow may resend; webhook and notifyUrl both fire): still one paid payment.
    assert client.post("/webhooks/ozow", data=body, headers=sign_ozow(body)).status_code == 200
    logged = [json.loads(line) for f in (app.config["TMP"] / "ev").glob("*.jsonl") for line in f.open()]
    kinds = [e["event_type"] for e in logged]
    assert kinds.count("webhook_rejected") == 2 and kinds.count("webhook_received") == 2
    paid_checks = [e for e in logged if e["event_type"] == "payment_checked" and e["outcome"] == "paid"]
    assert len(paid_checks) == 1  # the second delivery found nothing pending to check
    assert client.post("/webhooks/nobody", data=body).status_code == 404


def test_signed_webhook_with_a_lie_in_it_changes_nothing(ozow_shop, customer):
    app, client, fake = ozow_shop
    o = place(client, customer)
    client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"})
    fake.txn = [txn(o["order_id"], o["total"], "Incomplete")]  # the API's truth
    body = json.dumps({"type": "transaction.complete", "data": {"id": "t1", "status": "Successful"}}).encode()
    assert client.post("/webhooks/ozow", data=body, headers=sign_ozow(body)).status_code == 200
    assert status_of(app, o["order_id"]) == "awaiting_payment"


def test_provider_errors_do_not_leak_secrets(customer, tmp_path):
    def broken(method, url, headers=None, body=None, timeout=20):
        return 500, "internal"
    p = OzowProvider(env=OZOW_ENV, transport=broken)
    with pytest.raises(PaymentError) as e:
        p.create({"order_id": "SS-ABC", "total": 100, "attempt": 1}, "https://shop.example/r")
    assert OZOW_ENV["OZOW_CLIENT_SECRET"] not in str(e.value)

    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "ev"), whatsapp_number="",
                     payment_providers={"ozow": p})
    client = app.test_client()
    o = place(client, customer)
    r = client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"})
    assert r.status_code == 502 and "secret" not in r.get_data(as_text=True).lower()
    assert status_of(app, o["order_id"]) == "awaiting_payment"


def test_peach_create_and_status(customer, tmp_path):
    seen = {}

    def fake(method, url, headers=None, body=None, timeout=20):
        if url.endswith("/api/oauth/token"):
            return 200, json.dumps({"access_token": "tok", "expires_in": "3600"})
        if url.endswith("/v2/checkout"):
            seen["create"] = (json.loads(body), headers)
            return 200, json.dumps({"checkoutId": "chk1",
                                    "redirectUrl": "https://testsecure.peachpayments.com/checkout?checkoutId=chk1"})
        if url.endswith("/v2/checkout/chk1/status"):
            return 200, json.dumps(seen["status"])
        return 404, "{}"

    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "ev"), whatsapp_number="",
                     payment_providers={"peach": PeachProvider(env=PEACH_ENV, transport=fake)})
    client = app.test_client()
    o = place(client, customer, delivery="courier_guy")
    r = client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "peach"})
    assert r.status_code == 200 and r.get_json()["redirect_url"].startswith("https://testsecure.peachpayments.com/")
    payload, headers = seen["create"]
    assert payload["amount"] == f"{o['total']:.2f}" and payload["merchantTransactionId"] == o["order_id"]
    assert 8 <= len(payload["merchantTransactionId"]) <= 16 and headers["Referer"] == "https://shop.example"
    assert payload["paymentType"] == "DB" and payload["currency"] == "ZAR"
    assert payload["notificationUrl"] == "https://shop.example/webhooks/peach"

    seen["status"] = {"result.code": "000.200.100", "amount": f"{o['total']:.2f}", "currency": "ZAR",
                      "merchantTransactionId": o["order_id"]}
    client.post(f"/pay/return/{o['order_id']}")  # Peach returns the shopper with a POST
    assert status_of(app, o["order_id"]) == "awaiting_payment"
    seen["status"]["result.code"] = "000.100.110"
    client.post(f"/pay/return/{o['order_id']}")
    assert status_of(app, o["order_id"]) == "paid"


def test_demo_flow_end_to_end(customer, tmp_path):
    demo = DemoProvider(env={"PAYMENTS_DEMO": "1"})
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "ev"), whatsapp_number="",
                     payment_providers={"demo": demo})
    client = app.test_client()
    o = place(client, customer)
    page = client.get(f"/order/{o['order_id']}").get_data(as_text=True)
    assert 'data-provider="demo"' in page
    url = client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "demo"}).get_json()["redirect_url"]
    assert "not a real payment page" in client.get(url).get_data(as_text=True)
    client.post(url, data={"outcome": "failed"})
    assert status_of(app, o["order_id"]) == "awaiting_payment"
    url = client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "demo"}).get_json()["redirect_url"]
    r = client.post(url, data={"outcome": "paid"}, follow_redirects=True)
    assert "Status: paid" in r.get_data(as_text=True)


def test_cancelled_payment_is_shown_and_the_shopper_can_cancel_the_order(customer, tmp_path):
    """A cancelled payment used to land back on an unchanged page, and only staff could release the piece."""
    demo = DemoProvider(env={"PAYMENTS_DEMO": "1"})
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "ev"), whatsapp_number="",
                     payment_providers={"demo": demo})
    client, stranger = app.test_client(), app.test_client()
    oid = place(client, customer)["order_id"]
    assert "data-payment-failed" not in client.get(f"/order/{oid}").get_data(as_text=True)
    url = client.post(f"/api/orders/{oid}/pay", json={"provider": "demo"}).get_json()["redirect_url"]
    page = client.post(url, data={"outcome": "failed"}, follow_redirects=True).get_data(as_text=True)
    assert "Your payment didn't go through" in page and "Cancel this order" in page
    assert stranger.post(f"/order/{oid}/cancel").status_code == 404           # only the browser that placed it
    assert "Cancel this order" not in stranger.get(f"/order/{oid}").get_data(as_text=True)
    assert client.post(f"/order/{oid}/cancel", headers={"Origin": "https://evil.example"}).status_code == 404
    page = client.post(f"/order/{oid}/cancel", follow_redirects=True).get_data(as_text=True)
    assert "Order cancelled" in page and "held for you" not in page and "Cancel this order" not in page
    assert status_of(app, oid) == "cancelled" and app.config["ORDERS"].availability("SSC-0001") == "available"


def test_shopper_cancel_waits_while_a_payment_may_go_through(customer, tmp_path):
    demo = DemoProvider(env={"PAYMENTS_DEMO": "1"})
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "ev"), whatsapp_number="",
                     payment_providers={"demo": demo})
    client = app.test_client()
    oid = place(client, customer)["order_id"]
    client.post(f"/api/orders/{oid}/pay", json={"provider": "demo"})           # started, not finished
    page = client.post(f"/order/{oid}/cancel", follow_redirects=True).get_data(as_text=True)
    assert "can't be cancelled right now" in page and status_of(app, oid) == "awaiting_payment"


def test_demo_is_off_unless_asked_for():
    assert not DemoProvider(env={}).configured()
    assert not DemoProvider(env={"PAYMENTS_DEMO": "true"}).configured()


def test_settle_is_idempotent_and_one_success_per_order(ozow_shop, customer):
    app, client, _ = ozow_shop
    book = app.config["ORDERS"]
    o = place(client, customer)
    a = book.add_payment(o["order_id"], "ozow", "ref-a", o["total"] * 100)
    b = book.add_payment(o["order_id"], "ozow", "ref-b", o["total"] * 100)
    assert book.settle(a, "paid") == "paid"
    assert book.settle(a, "paid") == "already_paid"
    assert book.settle(b, "paid") == "conflict"  # a second success: flagged for a person, not double-counted
    assert status_of(app, o["order_id"]) == "paid"


def test_stale_pending_payments_are_not_rechecked(ozow_shop, customer):
    app, client, _ = ozow_shop
    book = app.config["ORDERS"]
    o = place(client, customer)
    pid = book.add_payment(o["order_id"], "ozow", "old-ref", o["total"] * 100)
    import sqlite3
    with sqlite3.connect(book.db_path) as db:
        db.execute("UPDATE payments SET created_at = '2020-01-01T00:00:00Z' WHERE payment_id = ?", (pid,))
    assert book.open_payments(provider="ozow") == []


def test_ozow_needs_a_public_url():
    assert not OzowProvider(env={k: v for k, v in OZOW_ENV.items() if k != "PUBLIC_BASE_URL"}).configured()


def test_cross_site_return_keeps_the_shoppers_session(ozow_shop, customer):
    app, client, fake = ozow_shop
    o = place(client, customer)
    fresh = app.test_client()  # like Peach's cross-site POST: no session cookie arrives
    r = fresh.post(f"/pay/return/{o['order_id']}")
    assert r.status_code == 303 and "ss_sid" not in r.headers.get("Set-Cookie", "")
    assert client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"}).status_code == 200
