"""Online payment: Ozow (Pay by bank) and Peach Payments (card), behind one small interface.

The rule that shapes this module: **nothing a browser or a webhook says marks an order paid.**
An order becomes paid only when *we* ask the provider's API for the payment's status, over TLS
with our own credentials, and the answer is a final success whose amount, currency and reference
match the order. A redirect back to the shop or a webhook only *triggers* that check. So a forged
redirect or a replayed webhook can at most cause one extra status call; it cannot credit an order.
Webhook signatures are still verified (defence in depth, and to alert on probing).

Sources, read on 2026-12-14 (see docs/payments/PAYMENTS.md for what each claim rests on):
  Ozow One API      hub.ozow.com: quick start, Hosted Checkout, Verify a webhook signature, statuses
  Peach Checkout V2 developer.peachpayments.com: Hosted Checkout V2, POST /v2/checkout,
                    GET /v2/checkout/{id}/status, Checkout webhooks, response codes

Credentials come from environment variables only and are never logged. Each provider is off
unless every variable it needs is set. Sandbox/staging is the default environment for both.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

PAID, PENDING, FAILED = "paid", "pending", "failed"


class PaymentError(RuntimeError):
    """A provider call failed. The message is safe to log: no secrets, no customer details."""


# ---- HTTP ------------------------------------------------------------------------------------

def urllib_transport(method, url, headers=None, body=None, timeout=20):
    """Minimal HTTPS client on the standard library. Returns (status, text). TLS is verified."""
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError) as e:
        raise PaymentError(f"network error calling {urllib.parse.urlsplit(url).netloc}: {e.__class__.__name__}")


def _json(status, text, what):
    if status >= 400:
        raise PaymentError(f"{what} answered HTTP {status}")
    try:
        return json.loads(text)
    except ValueError:
        raise PaymentError(f"{what} did not answer JSON")


def _cents(value):
    """'180.00', 180, 180.0 -> 18000. None if it isn't a number."""
    try:
        return int(round(float(str(value)) * 100))
    except (TypeError, ValueError):
        return None


class Provider:
    name = ""
    label = ""
    required_env = ()

    def __init__(self, env=None, transport=None, clock=time.time):
        self.env = env if env is not None else os.environ
        self.transport = transport or urllib_transport
        self.clock = clock
        self._tokens = {}  # scope -> (token, expires_at)

    def configured(self):
        return all(self.env.get(k) for k in self.required_env)

    def missing(self):
        return [k for k in self.required_env if not self.env.get(k)]

    def _bearer(self, scope="payments"):
        token, expires = self._tokens.get(scope, (None, 0))
        if not token or self.clock() > expires - 60:
            token, lifetime = self._fetch_token(scope)
            self._tokens[scope] = (token, self.clock() + lifetime)
        return token

    # Refund outcomes, provider-neutral.
    REFUND_DONE, REFUND_PENDING, REFUND_FAILED = "complete", "pending", "failed"


# ---- Ozow One API ----------------------------------------------------------------------------

class OzowProvider(Provider):
    """Ozow One API, Hosted Checkout (redirect). OAuth 2.0 client credentials.

    OZOW_CLIENT_ID, OZOW_CLIENT_SECRET  One API client (Dashboard > One API > Clients), scope 'payments'
    OZOW_SITE_CODE                      site code, XXX-XXX-XXX (not a secret)
    OZOW_WEBHOOK_SECRET                 optional; 'whsec_...' from Get Webhook Secret
    OZOW_ENV                            'staging' (default) or 'production'
    PUBLIC_BASE_URL (shared)            the shop's public https address; Ozow rejects localhost URLs
    """
    name = "ozow"
    label = "Pay by bank (Ozow)"
    required_env = ("OZOW_CLIENT_ID", "OZOW_CLIENT_SECRET", "OZOW_SITE_CODE", "PUBLIC_BASE_URL")
    BASES = {"staging": "https://stagingone.ozow.com/v1", "production": "https://one.ozow.com/v1"}
    WEBHOOK_TOLERANCE = 300  # seconds, per Ozow's verification guide

    @property
    def base(self):
        return self.BASES.get(self.env.get("OZOW_ENV", "staging"), self.BASES["staging"])

    def _fetch_token(self, scope="payments"):
        # One token per scope, so a client without the 'refunds' scope still takes payments.
        body = urllib.parse.urlencode({"client_id": self.env["OZOW_CLIENT_ID"],
                                       "client_secret": self.env["OZOW_CLIENT_SECRET"],
                                       "scope": scope, "grant_type": "client_credentials"}).encode()
        data = _json(*self.transport("POST", f"{self.base}/token",
                                     {"Content-Type": "application/x-www-form-urlencoded"}, body), "Ozow token")
        if not data.get("access_token"):
            raise PaymentError("Ozow token response had no access_token")
        return data["access_token"], int(data.get("expires_in") or 3600)  # docs: read expires_in, don't hard-code

    def create(self, order, return_url, notify_url=None):
        now = datetime.now(timezone.utc)
        payload = {
            "siteCode": self.env["OZOW_SITE_CODE"],
            "amount": {"currency": "ZAR", "value": order["total"]},
            "merchantReference": order["order_id"],
            # Shown on the shop's bank statement; Ozow allows letters and numbers only.
            "beneficiaryReference": re.sub(r"[^A-Za-z0-9]", "", order["order_id"]),
            "expireAt": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "returnUrl": return_url,
        }
        if notify_url:
            payload["notifyUrl"] = notify_url
        data = _json(*self.transport("POST", f"{self.base}/payments", {
            "Authorization": f"Bearer {self._bearer()}", "Content-Type": "application/json",
            "Idempotency-Key": f"{order['order_id']}-{order['attempt']}"}, json.dumps(payload).encode()),
            "Ozow create payment")
        if not data.get("id") or not str(data.get("redirectUrl", "")).startswith("https://"):
            raise PaymentError("Ozow create payment: no id or https redirectUrl in the response")
        return {"provider_ref": data["id"], "redirect_url": data["redirectUrl"]}

    def fetch_status(self, payment):
        """Ask Ozow for the payment's transactions. Paid only on a Successful transaction that matches."""
        created = payment["created_at"][:10]
        tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d")
        query = urllib.parse.urlencode({"fromDate": created, "toDate": tomorrow})
        ref = urllib.parse.quote(payment["provider_ref"], safe="")
        data = _json(*self.transport("GET", f"{self.base}/payments/{ref}/transactions?{query}",
                                     {"Authorization": f"Bearer {self._bearer()}"}), "Ozow transactions")
        results = data.get("results") or []  # an unknown id answers 200 with an empty list
        statuses = []
        for t in results:
            status = str(t.get("status", "")).lower()  # docs: compare without case
            statuses.append(status)
            amount = t.get("amount") or {}
            if (status == "successful" and t.get("merchantReference") == payment["order_id"]
                    and amount.get("currency") == "ZAR" and _cents(amount.get("value")) == payment["amount_cents"]):
                return {"outcome": PAID, "detail": "Successful", "transaction_id": t.get("id")}
        if any(s == "successful" for s in statuses):
            return {"outcome": FAILED, "detail": "mismatch: successful transaction did not match the order"}
        if not results or any(s in ("incomplete", "pending") for s in statuses):
            return {"outcome": PENDING, "detail": ",".join(statuses) or "no transaction yet"}
        return {"outcome": FAILED, "detail": ",".join(statuses)}

    # Refunds: POST /v1/transactions/{id}/refunds (scope 'refunds'); GET /v1/refunds/{id}.
    # Ozow pays refunds from the merchant's float, which must be funded first.
    # The response names the bank account paid to (paidTo): it is read for nothing and stored nowhere.
    OZOW_REFUND_STATES = {"complete": "complete", "pending": "pending", "submitted": "pending",
                          "failed": "failed", "cancelled": "failed", "returned": "failed"}

    def refund(self, payment, refund):
        if not payment.get("transaction_id"):
            raise PaymentError("Ozow refund: the payment has no transaction id")
        body = {"amount": {"currency": "ZAR", "value": refund["amount_cents"] / 100},
                "reason": refund["reason"][:100], "realTimePayment": False}
        tx = urllib.parse.quote(payment["transaction_id"], safe="")
        data = _json(*self.transport("POST", f"{self.base}/transactions/{tx}/refunds", {
            "Authorization": f"Bearer {self._bearer('refunds')}", "Content-Type": "application/json",
            "Idempotency-Key": f"refund-{refund['refund_id']}"}, json.dumps(body).encode()), "Ozow refund")
        return self._ozow_refund_result(data)

    def refund_status(self, refund):
        ref = urllib.parse.quote(refund["provider_ref"], safe="")
        data = _json(*self.transport("GET", f"{self.base}/refunds/{ref}",
                                     {"Authorization": f"Bearer {self._bearer('refunds')}"}), "Ozow refund status")
        return self._ozow_refund_result(data)

    def _ozow_refund_result(self, data):
        status = str(data.get("status", "")).lower()
        if not data.get("id"):
            raise PaymentError("Ozow refund: no refund id in the response")
        return {"provider_ref": data["id"], "status": self.OZOW_REFUND_STATES.get(status, "pending"),
                "detail": status or "unknown"}

    def verify_webhook(self, headers, raw_body, url=None):
        """Svix signature, the five steps from Ozow's 'Verify a webhook signature'. True/False."""
        secret = self.env.get("OZOW_WEBHOOK_SECRET", "")
        msg_id, ts, sigs = (headers.get("svix-id"), headers.get("svix-timestamp"), headers.get("svix-signature"))
        if not (secret and msg_id and ts and sigs):
            return False
        try:
            sent = int(ts)
            key = base64.b64decode(secret[len("whsec_"):] if secret.startswith("whsec_") else secret)
        except (ValueError, TypeError):
            return False
        if abs(self.clock() - sent) > self.WEBHOOK_TOLERANCE:
            return False
        signed = msg_id.encode() + b"." + ts.encode() + b"." + raw_body
        expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest())
        for candidate in sigs.split(" "):
            version, _, value = candidate.partition(",")
            if version == "v1" and hmac.compare_digest(value.encode(), expected):
                return True
        return False


# ---- Peach Payments Checkout V2 --------------------------------------------------------------

class PeachProvider(Provider):
    """Peach Payments Hosted Checkout V2 (redirect). Bearer token from the auth service.

    PEACH_CLIENT_ID, PEACH_CLIENT_SECRET, PEACH_MERCHANT_ID   Dashboard API credentials
    PEACH_ENTITY_ID                                           channel / entity id for Checkout
    PEACH_WEBHOOK_SECRET                                      optional; webhook signing secret
    PEACH_SECRET_TOKEN                                        needed for refunds only; Checkout secret token
    PEACH_ENV                                                 'sandbox' (default) or 'live'
    PUBLIC_BASE_URL (shared)                                  must be an allowlisted domain: Peach checks Referer
    """
    name = "peach"
    label = "Card (Peach Payments)"
    required_env = ("PEACH_CLIENT_ID", "PEACH_CLIENT_SECRET", "PEACH_MERCHANT_ID", "PEACH_ENTITY_ID", "PUBLIC_BASE_URL")
    HOSTS = {"sandbox": ("https://sandbox-dashboard.peachpayments.com", "https://testsecure.peachpayments.com"),
             "live": ("https://dashboard.peachpayments.com", "https://secure.peachpayments.com")}
    # Peach response codes page: "Successful" and "Pending" groups.
    SUCCESS = re.compile(r"^(000\.000\.|000\.100\.1|000\.[36]|000\.400\.[1][12]0)")
    PENDING_CODES = re.compile(r"^(000\.200)")

    @property
    def hosts(self):
        return self.HOSTS.get(self.env.get("PEACH_ENV", "sandbox"), self.HOSTS["sandbox"])

    def _fetch_token(self, scope="payments"):
        body = json.dumps({"clientId": self.env["PEACH_CLIENT_ID"], "clientSecret": self.env["PEACH_CLIENT_SECRET"],
                           "merchantId": self.env["PEACH_MERCHANT_ID"]}).encode()
        data = _json(*self.transport("POST", f"{self.hosts[0]}/api/oauth/token",
                                     {"Content-Type": "application/json"}, body), "Peach token")
        if not data.get("access_token"):
            raise PaymentError("Peach token response had no access_token")
        return data["access_token"], int(data.get("expires_in") or 3600)

    def create(self, order, return_url, notify_url=None):
        payload = {
            "authentication.entityId": self.env["PEACH_ENTITY_ID"],
            "merchantTransactionId": order["order_id"],  # 8-16 characters; ours are 15
            "amount": f"{order['total']:.2f}",
            "currency": "ZAR",
            "paymentType": "DB",
            "nonce": secrets.token_hex(16),
            "shopperResultUrl": return_url,
        }
        if notify_url:
            payload["notificationUrl"] = notify_url
        data = _json(*self.transport("POST", f"{self.hosts[1]}/v2/checkout", {
            "Authorization": f"Bearer {self._bearer()}", "Content-Type": "application/json",
            "Referer": self.env["PUBLIC_BASE_URL"]}, json.dumps(payload).encode()), "Peach create checkout")
        if not data.get("checkoutId") or not str(data.get("redirectUrl", "")).startswith("https://"):
            raise PaymentError("Peach create checkout: no checkoutId or https redirectUrl in the response")
        return {"provider_ref": data["checkoutId"], "redirect_url": data["redirectUrl"]}

    def fetch_status(self, payment):
        ref = urllib.parse.quote(payment["provider_ref"], safe="")
        status, text = self.transport("GET", f"{self.hosts[1]}/v2/checkout/{ref}/status",
                                      {"Authorization": f"Bearer {self._bearer()}"})
        if status == 404:
            return {"outcome": PENDING, "detail": "checkout not found yet"}
        data = _json(status, text, "Peach checkout status")
        code = str(data.get("result.code") or "")
        if self.SUCCESS.match(code):
            if (data.get("merchantTransactionId") == payment["order_id"] and data.get("currency") == "ZAR"
                    and _cents(data.get("amount")) == payment["amount_cents"]):
                return {"outcome": PAID, "detail": code, "transaction_id": data.get("id")}
            return {"outcome": FAILED, "detail": f"mismatch: {code} did not match the order"}
        if self.PENDING_CODES.match(code) or not code:
            return {"outcome": PENDING, "detail": code or "no result yet"}
        return {"outcome": FAILED, "detail": code}

    # Refunds: Checkout refund endpoint, signed with the Checkout secret token (PEACH_SECRET_TOKEN):
    # all parameters sorted by name, name+value concatenated, HMAC-SHA256 hex. The answer is final.
    REFUND_HOSTS = {"sandbox": "https://testapi.peachpayments.com", "live": "https://api.peachpayments.com"}

    @staticmethod
    def signed_string(params):
        return "".join(f"{k}{params[k]}" for k in sorted(params))

    def refund(self, payment, refund):
        secret = self.env.get("PEACH_SECRET_TOKEN")
        if not secret:
            raise PaymentError("Peach refund: PEACH_SECRET_TOKEN is not set")
        if not payment.get("transaction_id"):
            raise PaymentError("Peach refund: the payment has no transaction id")
        params = {"authentication.entityId": self.env["PEACH_ENTITY_ID"], "amount": f"{refund['amount_cents'] / 100:.2f}",
                  "currency": "ZAR", "paymentType": "RF", "id": payment["transaction_id"]}
        params["signature"] = hmac.new(secret.encode(), self.signed_string(params).encode(), hashlib.sha256).hexdigest()
        host = self.REFUND_HOSTS.get(self.env.get("PEACH_ENV", "sandbox"), self.REFUND_HOSTS["sandbox"])
        data = _json(*self.transport("POST", f"{host}/v1/checkout/refund",
                                     {"Content-Type": "application/x-www-form-urlencoded"},
                                     urllib.parse.urlencode(params).encode()), "Peach refund")
        code = str((data.get("result") or {}).get("code") or "")
        ok = bool(self.SUCCESS.match(code)) and _cents(data.get("amount")) == refund["amount_cents"]
        return {"provider_ref": data.get("id") or "", "status": "complete" if ok else "failed", "detail": code}

    def refund_status(self, refund):
        return {"provider_ref": refund["provider_ref"], "status": refund["status"], "detail": refund.get("detail")}

    def verify_webhook(self, headers, raw_body, url=None):
        """Peach webhook signing: hex HMAC-SHA256 of '{timestamp}.{webhook-id}.{url}.{raw body}'.

        The url must be the webhook URL configured on the Peach Dashboard, so it is built from
        PUBLIC_BASE_URL, not read from the request (which a proxy may rewrite)."""
        secret = self.env.get("PEACH_WEBHOOK_SECRET", "")
        ts, wid, sig = (headers.get("x-webhook-timestamp"), headers.get("x-webhook-id"),
                        headers.get("x-webhook-signature"))
        if not (secret and ts and wid and sig and url):
            return False
        message = f"{ts}.{wid}.{url}.".encode() + raw_body
        expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig.strip().lower(), expected)


# ---- Demo provider ---------------------------------------------------------------------------

class DemoProvider(Provider):
    """A local stand-in so the whole flow can be shown without a merchant account.

    Only on when PAYMENTS_DEMO=1. The 'payment page' is a page of this shop that says, in plain
    words, that no money moves. Its outcome is stored here and read back by fetch_status, so the
    order goes through exactly the same confirmation path as a real provider.
    """
    name = "demo"
    label = "Demo payment (no money moves)"
    required_env = ("PAYMENTS_DEMO",)

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.outcomes = {}

    def configured(self):
        return self.env.get("PAYMENTS_DEMO") == "1"

    def create(self, order, return_url, notify_url=None):
        ref = "demo_" + secrets.token_hex(8)
        self.outcomes[ref] = PENDING
        return {"provider_ref": ref, "redirect_url": f"/pay/demo/{ref}"}

    def fetch_status(self, payment):
        return {"outcome": self.outcomes.get(payment["provider_ref"], PENDING), "detail": "demo"}

    def refund(self, payment, refund):
        return {"provider_ref": "demo_rf_" + secrets.token_hex(6), "status": "complete", "detail": "demo: no money moved"}

    def refund_status(self, refund):
        return {"provider_ref": refund["provider_ref"], "status": refund["status"], "detail": refund.get("detail")}

    def verify_webhook(self, headers, raw_body, url=None):
        return False


def providers_from_env(env=None, transport=None):
    """All providers whose settings are complete, in the order shown to shoppers."""
    found = {}
    for cls in (OzowProvider, PeachProvider, DemoProvider):
        p = cls(env=env, transport=transport)
        if p.configured():
            found[p.name] = p
    return found
