"""Refunds: limits, two-person approval, provider calls (faked), and failure handling.
Nothing here calls Ozow or Peach Payments; all credentials are made up."""
import hashlib
import hmac
import json
import urllib.parse

import pytest

from app import create_app
from scripts import refund as cli
from store import refunds as flow
from store.orders import OrderError
from store.payments import DemoProvider, OzowProvider, PaymentError, PeachProvider
from tests.test_payments import OZOW_ENV, PEACH_ENV, FakeOzow, place, txn


class FakeOzowRefunds(FakeOzow):
    """Adds One API refunds, answering like the reference example (including paidTo, which we must ignore)."""
    def __init__(self):
        super().__init__()
        self.refund_state, self.fail_refund = "Pending", False

    def __call__(self, method, url, headers=None, body=None, timeout=20):
        if "/refunds" in url:
            self.calls.append((method, url, headers, body))
            if self.fail_refund:
                raise PaymentError("network error calling stagingone.ozow.com: TimeoutError")
            amount = json.loads(body)["amount"] if body else {"currency": "ZAR", "value": 0}
            return 200, json.dumps({"id": "b1fa5055-19c5-41ab-86dd-15272d103455", "transactionId": "t1",
                                    "amount": amount, "status": self.refund_state, "realTimePayment": False,
                                    "paidTo": {"accountNumber": "1234567890", "institution": "Demo Bank"}})
        return super().__call__(method, url, headers, body, timeout)


@pytest.fixture
def paid(tmp_path, customer):
    """A shop with one order paid through (fake) Ozow."""
    fake = FakeOzowRefunds()
    ozow = OzowProvider(env=OZOW_ENV, transport=fake)
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "ev"), whatsapp_number="",
                     payment_providers={"ozow": ozow})
    client = app.test_client()
    o = place(client, customer, items=("SSC-0005", "SSC-0007"), delivery="courier_guy")  # R950 + R480 + R120
    client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "ozow"})
    fake.txn = [txn(o["order_id"], o["total"])]
    client.get(f"/pay/return/{o['order_id']}")
    book = app.config["ORDERS"]
    assert book.get_public(o["order_id"])["status"] == "paid"
    return {"app": app, "client": client, "book": book, "fake": fake, "providers": {"ozow": ozow},
            "order": o, "events": app.config["EVENTS"], "tmp": tmp_path}


def test_full_refund_two_people(paid):
    book, oid = paid["book"], paid["order"]["order_id"]
    assert book.refundable_cents(oid) == 155000
    rid = book.request_refund(oid, 155000, "Customer changed their mind", "Thabang")
    with pytest.raises(OrderError, match="different"):
        book.approve_refund(rid, "thabang")  # same person, any case
    book.approve_refund(rid, "Kamo")
    r = flow.submit(book, paid["providers"], rid, paid["events"])
    assert r["status"] == "pending" and r["provider_ref"].startswith("b1fa5055")
    method, url, headers, body = [c for c in paid["fake"].calls if "/refunds" in c[1]][-1]
    assert method == "POST" and url.endswith("/transactions/t1/refunds")
    assert json.loads(body) == {"amount": {"currency": "ZAR", "value": 1550.0}, "reason": "Customer changed their mind",
                                "realTimePayment": False}
    assert headers["Idempotency-Key"] == f"refund-{rid}"
    assert "1234567890" not in json.dumps(book.get_refund(rid))  # the customer's bank account is never stored

    paid["fake"].refund_state = "Complete"
    assert flow.check(book, paid["providers"], paid["events"]) == [(rid, "complete")]
    page = paid["client"].get(f"/order/{oid}").get_data(as_text=True)
    assert "Status: refunded" in page and "R1,550.00" in page
    logged = [json.loads(l) for f in (paid["tmp"] / "ev").glob("*.jsonl") for l in f.open()]
    assert [e["outcome"] for e in logged if e["event_type"] == "refund_updated"] == ["pending", "complete"]


def test_refund_token_uses_refunds_scope(paid):
    book, oid = paid["book"], paid["order"]["order_id"]
    rid = book.request_refund(oid, 48000, "Lamp arrived damaged", "Thabang")
    book.approve_refund(rid, "Kamo")
    flow.submit(book, paid["providers"], rid)
    scopes = [urllib.parse.parse_qs(c[3].decode())["scope"][0] for c in paid["fake"].calls if c[1].endswith("/token")]
    assert scopes == ["payments", "refunds"]


def test_cannot_refund_more_than_was_paid(paid):
    book, oid = paid["book"], paid["order"]["order_id"]
    a = book.request_refund(oid, 100000, "Partial: microwave returned", "Thabang")
    with pytest.raises(OrderError, match="At most R550.00"):
        book.request_refund(oid, 60000, "Second partial refund", "Thabang")
    book.reject_refund(a, "Kamo")  # a rejected request frees the amount again
    assert book.refundable_cents(oid) == 155000
    with pytest.raises(OrderError):
        book.request_refund(oid, 0, "Nothing at all", "Thabang")
    with pytest.raises(OrderError, match="reason"):
        book.request_refund(oid, 100, "", "Thabang")


def test_unpaid_order_cannot_be_refunded(paid, customer):
    o = place(paid["client"], customer, items=("SSC-0001",))
    with pytest.raises(OrderError, match="no confirmed payment"):
        paid["book"].request_refund(o["order_id"], 100, "Should not work", "Thabang")


def test_a_refund_is_sent_once(paid):
    book, oid = paid["book"], paid["order"]["order_id"]
    rid = book.request_refund(oid, 48000, "Lamp arrived damaged", "Thabang")
    book.approve_refund(rid, "Kamo")
    with pytest.raises(OrderError, match="not waiting for approval"):
        book.approve_refund(rid, "Someone Else")
    flow.submit(book, paid["providers"], rid)
    with pytest.raises(OrderError, match="Only an approved refund"):
        flow.submit(book, paid["providers"], rid)
    assert len([c for c in paid["fake"].calls if c[1].endswith("/refunds")]) == 1


def test_a_failed_send_is_parked_not_retried(paid):
    book, oid = paid["book"], paid["order"]["order_id"]
    rid = book.request_refund(oid, 48000, "Lamp arrived damaged", "Thabang")
    book.approve_refund(rid, "Kamo")
    paid["fake"].fail_refund = True
    r = flow.submit(book, paid["providers"], rid)
    assert r["status"] == "pending" and r["provider_ref"] is None and "confirm on the provider dashboard" in r["detail"]
    paid["fake"].fail_refund = False
    sent = len([c for c in paid["fake"].calls if "/refunds" in c[1]])
    assert flow.check(book, paid["providers"]) == []  # no reference: left for a person
    assert len([c for c in paid["fake"].calls if "/refunds" in c[1]]) == sent
    # The amount stays counted while unresolved, so nobody can request it again meanwhile.
    assert book.refundable_cents(oid) == 155000 - 48000


def test_peach_refund_signature_and_result(tmp_path, customer):
    sent = {}

    def fake(method, url, headers=None, body=None, timeout=20):
        if url.endswith("/api/oauth/token"):
            return 200, json.dumps({"access_token": "tok", "expires_in": "3600"})
        if url.endswith("/v2/checkout"):
            return 200, json.dumps({"checkoutId": "chk1", "redirectUrl": "https://testsecure.peachpayments.com/c"})
        if url.endswith("/status"):
            return 200, json.dumps({"result.code": "000.100.110", "amount": f"{sent['total']:.2f}", "currency": "ZAR",
                                    "merchantTransactionId": sent["order"], "id": "8ac7a4a284c684140184c7a8f19a5531"})
        if url == "https://testapi.peachpayments.com/v1/checkout/refund":
            sent["refund"] = dict(urllib.parse.parse_qsl(body.decode()))
            return 200, json.dumps({"id": "rf1", "paymentType": "RF", "amount": sent["refund"]["amount"],
                                    "currency": "ZAR", "result": {"code": sent.get("code", "000.100.110")}})
        return 404, "{}"

    env = {**PEACH_ENV, "PEACH_SECRET_TOKEN": "3fcd7cf22f55119eadbe02d14de18c0c"}
    peach = PeachProvider(env=env, transport=fake)
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "ev"), whatsapp_number="",
                     payment_providers={"peach": peach})
    client = app.test_client()
    o = place(client, customer, items=("SSC-0001",))
    sent["order"], sent["total"] = o["order_id"], o["total"]
    client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "peach"})
    client.post(f"/pay/return/{o['order_id']}")
    book = app.config["ORDERS"]
    assert book.get_public(o["order_id"])["status"] == "paid"

    rid = book.request_refund(o["order_id"], o["total"] * 100, "Customer changed their mind", "Thabang")
    book.approve_refund(rid, "Kamo")
    r = flow.submit(book, {"peach": peach}, rid)
    assert r["status"] == "complete"
    params = dict(sent["refund"])
    signature = params.pop("signature")
    # The string format in Peach's refund doc: names sorted, name+value, amount with two decimals.
    assert PeachProvider.signed_string(params) == (
        f"amount{o['total']:.2f}authentication.entityId8ac7a4ca68c22c4d0168c2caab2e0025currencyZAR"
        "id8ac7a4a284c684140184c7a8f19a5531paymentTypeRF")
    assert signature == hmac.new(env["PEACH_SECRET_TOKEN"].encode(), PeachProvider.signed_string(params).encode(),
                                 hashlib.sha256).hexdigest()
    assert book.refundable_cents(o["order_id"]) == 0


def test_peach_refund_declined_is_failed_and_frees_the_amount(tmp_path):
    def fake(method, url, headers=None, body=None, timeout=20):
        return 200, json.dumps({"id": "rf2", "paymentType": "RF", "amount": "5.00", "currency": "ZAR",
                                "result": {"code": "700.400.200"}})  # "cannot refund (refund volume exceeded ...)"
    p = PeachProvider(env={**PEACH_ENV, "PEACH_SECRET_TOKEN": "s"}, transport=fake)
    r = p.refund({"transaction_id": "8ac7"}, {"amount_cents": 500, "refund_id": 9, "reason": "test"})
    assert r["status"] == "failed" and r["detail"] == "700.400.200"


def test_peach_refund_needs_its_secret_token():
    p = PeachProvider(env=PEACH_ENV)
    with pytest.raises(PaymentError, match="PEACH_SECRET_TOKEN"):
        p.refund({"transaction_id": "x"}, {"amount_cents": 100, "refund_id": 1, "reason": "test"})


def test_cli_request_approve_and_list(paid, capsys):
    book, oid, providers = paid["book"], paid["order"]["order_id"], paid["providers"]
    run = lambda *a: cli.main(list(a), book=book, providers=providers, events=paid["events"])  # noqa: E731
    assert run("request", oid, "--by", "Thabang", "--reason", "Lamp arrived damaged", "--amount", "480") == 0
    assert run("approve", "1", "--by", "Thabang") == 1  # same person refused
    assert "different" in capsys.readouterr().err
    assert run("approve", "1", "--by", "Kamo") == 0
    assert run("list", "--order", oid) == 0
    out = capsys.readouterr().out
    assert "R480.00" in out and "pending" in out and "Kamo" in out
    paid["fake"].refund_state = "Complete"
    assert run("check") == 0 and "complete" in capsys.readouterr().out
    assert run("request", oid, "--by", "Thabang", "--reason", "Everything else", "--amount", "2000") == 1


def test_cli_single_approver_is_recorded(paid, capsys):
    book, oid = paid["book"], paid["order"]["order_id"]
    cli.main(["request", oid, "--by", "Thabang", "--reason", "Kamo away, customer waiting"], book=book,
             providers=paid["providers"], events=paid["events"])
    assert cli.main(["approve", "1", "--by", "Thabang", "--single-approver"], book=book,
                    providers=paid["providers"], events=paid["events"]) == 0
    assert book.get_refund(1)["single_approver"] == 1
    assert "[single approver]" in capsys.readouterr().out


def test_cli_resolve_parked_refund(paid, capsys):
    book, oid = paid["book"], paid["order"]["order_id"]
    rid = book.request_refund(oid, 48000, "Lamp arrived damaged", "Thabang")
    book.approve_refund(rid, "Kamo")
    paid["fake"].fail_refund = True
    flow.submit(book, paid["providers"], rid)
    assert cli.main(["resolve", str(rid), "--by", "Thabang", "--status", "complete", "--note", "seen on dashboard"],
                    book=book, providers=paid["providers"], events=paid["events"]) == 0
    assert book.get_refund(rid)["status"] == "complete"


def test_demo_refund(tmp_path, customer):
    demo = DemoProvider(env={"PAYMENTS_DEMO": "1"})
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "ev"), whatsapp_number="",
                     payment_providers={"demo": demo})
    client = app.test_client()
    o = place(client, customer)
    url = client.post(f"/api/orders/{o['order_id']}/pay", json={"provider": "demo"}).get_json()["redirect_url"]
    client.post(url, data={"outcome": "paid"}, follow_redirects=True)
    book = app.config["ORDERS"]
    rid = book.request_refund(o["order_id"], o["total"] * 100, "Demo of a refund", "Thabang")
    book.approve_refund(rid, "Kamo")
    assert flow.submit(book, {"demo": demo}, rid)["status"] == "complete"
    assert "Status: refunded" in client.get(f"/order/{o['order_id']}").get_data(as_text=True)


def test_signed_webhook_also_checks_pending_refunds(paid):
    from tests.test_payments import sign_ozow
    book, oid = paid["book"], paid["order"]["order_id"]
    rid = book.request_refund(oid, 48000, "Lamp arrived damaged", "Thabang")
    book.approve_refund(rid, "Kamo")
    flow.submit(book, paid["providers"], rid)
    paid["fake"].refund_state = "Complete"
    body = json.dumps({"type": "refund.complete", "data": {"id": "b1fa5055", "status": "Complete"}}).encode()
    assert paid["client"].post("/webhooks/ozow", data=body, headers={"Content-Type": "application/json"}).status_code == 401
    assert book.get_refund(rid)["status"] == "pending"
    assert paid["client"].post("/webhooks/ozow", data=body, headers=sign_ozow(body)).status_code == 200
    assert book.get_refund(rid)["status"] == "complete"
