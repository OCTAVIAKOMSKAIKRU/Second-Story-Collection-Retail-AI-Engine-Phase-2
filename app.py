"""Second Story Collective: the shop and its assistant.

Run:  pip install -r requirements.txt && python app.py   (http://127.0.0.1:5000)

Settings (environment variables, all optional):
  STORE_DB          SQLite file for orders           (default data/store.db)
  EVENTS_DIR        folder for the event log           (default data/events)
  BOTLHALE_API_KEY, BOTLHALE_ORG_ID  switch on translation for other SA languages (store/translate.py)
  WHATSAPP_NUMBER   overrides the shop number in data/store_facts.json (contact.whatsapp) for click-to-chat links
  ALLOWED_ORIGINS   comma-separated origins allowed to call /chat cross-site (e.g. a Figma prototype)
  PUBLIC_BASE_URL   the shop's public https address, used for payment return and webhook URLs
  Payment providers: see store/payments.py and docs/payments/PAYMENTS.md (OZOW_*, PEACH_*, PAYMENTS_DEMO).
  Alerts by email:   see store/alerts.py and docs/alerts/ALERTS.md (ALERT_*, ALERTS_DIR).
  OPS_KEY           staff key for /ops/alerts from another computer; unset = that page opens only on this computer
  ACCOUNTS_ENABLED  1 = shoppers can keep their pieces on any device, signing in by email link (store/accounts.py).
                    Needs PII_HASH_KEY, and ACCOUNTS_DEMO=1 (links shown on /account/outbox, nothing emailed)
                    or Gmail sending (ALERT_SMTP_*) with an https PUBLIC_BASE_URL. Off if anything is missing.
  TRUSTED_PROXIES   how many reverse proxies (or load balancers) sit in front of the shop and overwrite
                    X-Forwarded-For/-Proto/-Host; 0 or unset = none, the client's address is the connection's
                    (docs/security/SECURITY_TESTING.md section 11)
  HOST              address to listen on (default 127.0.0.1; the Docker image sets 0.0.0.0 inside the container)

Phase 2 contract kept: POST /chat {message, frame, product} -> {status, reply, context_echo}.
"""
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from datetime import date, timedelta

from flask import Flask, abort, g, jsonify, redirect, render_template, request
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

from store import reporting
from store.accounts import AccountError, DemoOutbox, accounts_from_env
from store.alerts import RULES, notifier_from_env
from store.catalog import ROOT, load_store
from store.events import CLIENT_EVENT_TYPES, FRAMES, WHATSAPP_TOUCHPOINTS, EventLog
from store.knowledge import Assistant
from store.orders import OrderBook, OrderError
from store import refunds as refund_flow
from store.payments import PaymentError, providers_from_env
from store.translate import LANGUAGES, MultilingualAssistant, RateLimit, translator_from_env
from store.whatsapp import wa_link

SESSION_COOKIE = "ss_sid"
ACCOUNT_COOKIE = "ss_acc"  # separate from the shop session: set only by a used sign-in link
OPS_COOKIE = "ss_ops"
OPS_MAX_FAILURES, OPS_LOCKOUT_SECONDS = 5, 15 * 60
FORWARDING_HEADERS = ("X-Forwarded-For", "Forwarded", "X-Real-IP")
# /chat limits (docs/security/SECURITY_TESTING.md section 10). A message is at most 500 characters; 16 KB is
# room for that with any language's characters, and is checked before the body is read.
CHAT_MAX_BYTES = 16 * 1024
CHAT_SESSION_LIMIT = (30, 5 * 60)   # questions per browser session per 5 minutes
CHAT_ADDRESS_LIMIT = (120, 5 * 60)  # per client address: households and offices share one
MAX_TRUSTED_PROXIES = 5


def trusted_proxies_from_env(value):
    """(count, problem). A missing or invalid value means no trusted proxy: forwarding headers stay untrusted."""
    value = (value or "").strip()
    if not value:
        return 0, None
    if not value.isdigit() or int(value) > MAX_TRUSTED_PROXIES:
        return 0, f"TRUSTED_PROXIES must be a whole number from 0 to {MAX_TRUSTED_PROXIES}"
    return int(value), None
TEST_MESSAGES = {  # fixed text per outcome: nothing from the query string is echoed into the page
    "sent": "Test email sent. Check both inboxes, and the spam folder the first time.",
    "not_configured": "Not sent: finish steps 1 and 2 first.",
    "login_refused": "Gmail refused the login. Check ALERT_SMTP_USER and that ALERT_SMTP_PASSWORD is an app password.",
    "recipient_refused": "Gmail refused a recipient address. Check ALERT_TO.",
    "cannot_connect": "Couldn't reach Gmail. Check this computer's internet connection or firewall.",
    "smtp_error": "Gmail returned an error. Try again in a minute.",
}


def create_app(store_db=None, events_dir=None, whatsapp_number=None, payment_providers=None, alert_notifier=None,
               translator=None, accounts_env=None, link_sender=None):
    app = Flask(__name__)
    proxies, proxies_problem = trusted_proxies_from_env(os.getenv("TRUSTED_PROXIES"))
    if proxies_problem:
        app.logger.warning("forwarding headers stay untrusted: %s", proxies_problem)
    if proxies:  # take the client's address, scheme and host from the last `proxies` hops the proxies added
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies, x_proto=proxies, x_host=proxies)
    app.config["TRUSTED_PROXIES"] = proxies
    store = load_store()  # fails loudly if a catalogue gate fails
    if whatsapp_number is None:  # env overrides the number in store facts; "" switches WhatsApp off (tests)
        whatsapp_number = os.getenv("WHATSAPP_NUMBER") or (store.facts.get("contact") or {}).get("whatsapp")
    orders = OrderBook(store_db or os.getenv("STORE_DB") or os.path.join(ROOT, "data", "store.db"), store)
    # The assistant reads live stock and the shopper's own orders from the order book (store/shop_tools.py).
    assistant = Assistant(store, whatsapp_number, availability=orders.availability,
                          orders_for_session=orders.orders_for_session)
    # Off unless BOTLHALE_API_KEY and BOTLHALE_ORG_ID are set; then other SA languages are translated in and out.
    chat_bot = MultilingualAssistant(assistant, translator if translator is not None else translator_from_env(ROOT))
    events = EventLog(events_dir or os.getenv("EVENTS_DIR") or os.path.join(ROOT, "data", "events"))
    providers = payment_providers if payment_providers is not None else providers_from_env()
    alerts = alert_notifier if alert_notifier is not None else notifier_from_env(ROOT)
    accounts, accounts_mode, accounts_off_reason = accounts_from_env(orders, accounts_env)
    if accounts_mode == "off" and (accounts_env or os.environ).get("ACCOUNTS_ENABLED") == "1":
        app.logger.warning("accounts stay off: %s", accounts_off_reason)
    outbox = DemoOutbox()
    app.config.update(STORE=store, ASSISTANT=assistant, ORDERS=orders, EVENTS=events, PAYMENTS=providers,
                      ALERTS=alerts, ACCOUNTS=accounts, ACCOUNTS_MODE=accounts_mode, OUTBOX=outbox, JSON_SORT_KEYS=False,
                      CHAT_LIMITS=(RateLimit(*CHAT_SESSION_LIMIT), RateLimit(*CHAT_ADDRESS_LIMIT)))

    origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    cross_site_ok = {o.rstrip("/") for o in origins}
    if origins:  # Phase 2 allowed every origin; now only those named
        CORS(app, resources={r"/chat": {"origins": origins}})

    # ---- helpers ----------------------------------------------------------------------------

    def session_id():
        return g.get("sid")

    @app.before_request
    def start():
        sid = request.cookies.get(SESSION_COOKIE, "")
        g.new_sid = not (len(sid) == 32 and sid.isalnum())
        g.sid = secrets.token_hex(16) if g.new_sid else sid

    def accounts_here():
        """Accounts for this request. The demo outbox hands a sign-in link to whoever asks, so anyone could sign in
        as any address: demo mode serves only this computer (is_local, as /ops does), never a shared or hosted
        server, a LAN, or a request through a proxy. Elsewhere it behaves as if accounts were off."""
        return accounts is not None and (accounts_mode != "demo" or is_local())

    @app.before_request
    def demo_accounts_local_only():
        if request.path.startswith("/account/") and accounts is not None and not accounts_here():
            abort(404)

    def same_origin():
        origin = request.headers.get("Origin")
        return origin is None or origin.rstrip("/") == request.host_url.rstrip("/")

    def log(event_type, frame, **fields):
        try:
            events.record(event_type, session_id(), frame, **fields)
        except OSError:
            app.logger.warning("event log write failed for %s", event_type)  # never break the shop for a log

    @app.after_request
    def finish(resp):
        # Peach returns the shopper with a cross-site POST, which (SameSite=Lax) arrives without our
        # cookie; minting one there would overwrite the shopper's session. Webhooks have no session.
        if g.get("account_expired"):  # already revoked on the server; tidy the browser's copy too
            resp.delete_cookie(ACCOUNT_COOKIE, httponly=True, samesite="Lax", secure=request.is_secure)
        if g.get("new_sid") and request.endpoint not in ("pay_return", "webhook"):
            resp.set_cookie(SESSION_COOKIE, g.sid, max_age=60 * 60 * 24 * 30,
                            httponly=True, samesite="Lax", secure=request.is_secure)
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                                "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp

    @app.context_processor
    def shared():
        return {"store": store, "availability": orders.availability, "payment_providers": providers,
                "whatsapp": lambda text="": wa_link(assistant.whatsapp, text),  # None when WhatsApp is off
                "multilingual": chat_bot.translator is not None,
                "accounts_on": accounts_here(), "signed_in": current_account(),
                "signed_out_idle": g.get("account_expired", False)}

    def current_account():
        if not accounts_here():
            return None
        if "account" not in g:
            g.account, g.account_expired = accounts.session_state(request.cookies.get(ACCOUNT_COOKIE))
        return g.account

    def my_order_ids(limit=10):
        """This browser's orders, plus the signed-in account's claimed orders, newest first, no repeats."""
        ids = [o["order_id"] for o in orders.orders_for_session(session_id(), limit=limit)]
        acc = current_account()
        if acc:
            ids += [i for i in accounts.order_ids(acc["account_id"], limit) if i not in ids]
        return ids

    def item_view(item):
        return {**item, "grade_info": store.grades[item["grade"]], "availability": orders.availability(item["id"])}

    # ---- pages ------------------------------------------------------------------------------

    @app.get("/")
    def home():
        log("page_view", "01_Home")
        featured = [item_view(i) for i in store.items.values()][:6]
        return render_template("home.html", frame="01_Home", featured=featured)

    @app.get("/shop")
    def shop():
        category = request.args.get("category") or None
        grade = request.args.get("grade") or None
        if category not in (None, *store.categories()) or grade not in (None, *store.grades):
            abort(404)
        items = [item_view(i) for i in store.items.values()
                 if (not category or i["category"] == category) and (not grade or i["grade"] == grade)]
        log("page_view", "02_Shop")
        return render_template("shop.html", frame="02_Shop", items=items, category=category, grade=grade)

    @app.get("/item/<item_id>")
    def item(item_id):
        it = store.items.get(item_id)
        if not it:
            abort(404)
        log("product_view", "03_Product", item_id=item_id, value_zar=it["price_zar"])
        return render_template("item.html", frame="03_Product", item=item_view(it))

    @app.get("/cart")
    def cart():
        log("page_view", "04_Cart")
        return render_template("cart.html", frame="04_Cart")

    @app.get("/checkout")
    def checkout():
        log("page_view", "05_Checkout")
        return render_template("checkout.html", frame="05_Checkout")

    @app.get("/order/<order_id>")
    def order(order_id):
        o = orders.get_public(order_id)
        if not o:
            abort(404)
        placed_here = orders.is_owner(order_id, session_id())
        acc = current_account()
        owner = placed_here or bool(acc and accounts.owns(acc["account_id"], order_id))
        return render_template("order.html", frame="06_Order", order=o, delivery=store.delivery[o["delivery_id"]],
                               can_pay=placed_here and o["status"] == "awaiting_payment",  # payment: placing browser only
                               last_payment=orders.last_payment_status(order_id) if placed_here else None,
                               cancel_error=request.args.get("cancel") == "refused" and placed_here,
                               owner=owner, offer_account=placed_here and accounts_here() and not acc and o["status"] != "cancelled",
                               fulfilment=orders.fulfilment(order_id) if owner else None)  # tracking: buyer only

    @app.post("/order/<order_id>/cancel")
    def order_cancel(order_id):
        """The shopper cancels their own unpaid order, putting its pieces back on sale. Same rule as paying: only
        the browser that placed it. Refused while a payment may still go through (OrderBook.cancel_unpaid)."""
        if not same_origin() or not orders.is_owner(order_id, session_id()):
            abort(404)
        try:
            orders.cancel_unpaid(order_id, "shopper")
        except OrderError:
            return redirect(f"/order/{order_id}?cancel=refused", code=303)
        log("fulfilment_updated", "06_Order", order_id=order_id, outcome="cancelled")
        return redirect(f"/order/{order_id}", code=303)

    @app.get("/profile")
    def profile():
        """'Your pieces': this browser's orders (server, by session cookie, the order page's own ownership
        rule), plus a signed-in account's orders, and saved pieces (ids kept in the browser). No password and
        no contact details shown: a signed-in address appears masked."""
        log("page_view", "09_Profile")
        mine = [orders.get_public(i) for i in my_order_ids()]
        acc = current_account()
        unclaimed = accounts.unclaimed_count(acc["account_id"]) if acc else 0
        # Only the delivery status reaches the page: not staff names, notes or courier references.
        fulfil = {o["order_id"]: (orders.fulfilment(o["order_id"]) or {}).get("status") for o in mine if o}
        # Payment stays with the browser that placed the order, so only those cards offer "Complete payment".
        placed_here = {o["order_id"] for o in orders.orders_for_session(session_id(), limit=10)}
        return render_template("profile.html", frame="09_Profile", my_orders=[o for o in mine if o], fulfil=fulfil,
                               unclaimed=unclaimed, placed_here=placed_here)

    @app.post("/api/items")
    def api_items():
        """Public listing details and live availability for saved pieces. Unknown ids are dropped."""
        data = request.get_json(silent=True) or {}
        ids = data.get("items") if isinstance(data.get("items"), list) else []
        ids = list(dict.fromkeys(i for i in ids if isinstance(i, str) and i in store.items))[:50]
        # Pieces in this browser's own (not cancelled) orders, so they read "in your order", not "reserved".
        yours = {}
        for oid in my_order_ids():
            o = orders.get_public(oid) or {}
            if o.get("status") not in (None, "cancelled"):
                for line in o.get("lines", []):
                    yours.setdefault(line["item_id"], oid)
        out = []
        for i in ids:
            v = item_view(store.items[i])
            out.append({"id": i, "title": v["title"], "price_zar": v["price_zar"], "category": v["category"],
                        "grade": v["grade"], "grade_label": v["grade_info"]["label"], "availability": v["availability"],
                        "your_order": yours.get(i)})
        return jsonify(status="success", items=out)

    # ---- accounts: sign in by email link (store/accounts.py); every route 404s while accounts are off ----

    SENT = "If that address can receive email, a sign-in link is on its way. It works once, for 15 minutes."

    def accounts_page(view, status=200, **kw):
        resp = app.make_response((render_template("account.html", frame="09_Profile", view=view,
                                                  demo=accounts_mode == "demo", **kw), status))
        resp.headers["Cache-Control"] = "no-store"
        # strict-origin: other sites never see the token URL (only the bare origin), and the browser still sends
        # a real Origin header on our own form POSTs. "no-referrer" made browsers send "Origin: null", which the
        # same-origin check rightly refuses, so the confirm step failed in a real browser.
        resp.headers["Referrer-Policy"] = "strict-origin"
        resp.headers["X-Robots-Tag"] = "noindex"
        return resp

    def deliver_link(email, token):
        if accounts_mode == "demo":
            # Relative (no Host header in links). The token sits after "#", which browsers never send to a
            # server, so it can't appear in access logs, proxies or Referer headers.
            outbox.send(session_id(), email, "/account/verify#t=" + token)
        elif link_sender is not None:
            link_sender(email, token)
        else:
            from store.alerts import AlertConfig, SendError, smtp_send
            from email.message import EmailMessage
            from email.utils import formataddr
            cfg = AlertConfig.from_env()
            m = EmailMessage()
            m["Subject"], m["To"] = "Your Second Story sign-in link", email
            m["From"] = formataddr(("Second Story Collective", cfg.sender))
            m.set_content("Open this link to keep your pieces and orders on any device. It works once, for 15 "
                          f"minutes:\n\n{cfg.base_url}/account/verify#t={token}\n\nDidn't ask for it? Ignore this "
                          "email: nothing happens unless the link is opened.")
            try:
                smtp_send(cfg, m)
            except SendError as e:
                app.logger.warning("sign-in link not sent: %s", e.code)  # the shopper still sees the same reply

    @app.get("/account/sign-in")
    def account_sign_in():
        if accounts is None:
            abort(404)
        if current_account():
            return redirect("/profile")
        return accounts_page("sign_in")

    @app.post("/account/link")
    def account_link():
        if accounts is None:
            abort(404)
        if not same_origin():
            return accounts_page("sign_in", 403, error="Request refused.")
        if request.form.get("website"):  # honeypot: people never see this field, form-filling bots do
            return accounts_page("sent", message=SENT)
        order_id = request.form.get("order_id")
        acc = current_account()
        if request.form.get("again") and acc:  # a fresh link for the signed-in account (sensitive steps)
            email = accounts.email_for(acc["account_id"])
        elif order_id:
            email = accounts.order_email(order_id, session_id())
        else:
            email = request.form.get("email")
        made = accounts.request_link(email, request.remote_addr)
        if made:
            deliver_link(made[1], made[0])
            log("account_link_requested", "09_Profile", order_id=order_id if order_id else None)
        return accounts_page("sent", message=SENT)  # same reply whether or not anything was sent

    @app.get("/account/outbox")
    def account_outbox():
        if accounts is None or accounts_mode != "demo":
            abort(404)
        return accounts_page("outbox", links=outbox.for_session(session_id()))

    @app.get("/account/verify")
    def account_verify():
        if accounts is None:
            abort(404)
        # Opening the link only shows a button: email scanners that pre-open links must not use them up.
        # New links carry the token after "#": the server never sees it here, and site.js moves it into the
        # form. Links sent before that change used "?t=" and still work until they expire (15 minutes).
        if "t" not in request.args:
            return accounts_page("confirm", token="")
        token = request.args.get("t", "")
        return accounts_page("confirm" if accounts.link_valid(token) else "expired", token=token)

    @app.post("/account/verify")
    def account_verify_post():
        if accounts is None:
            abort(404)
        if not same_origin():
            return accounts_page("expired", 403)
        try:
            remember = request.form.get("remember") == "1"
            _, cookie = accounts.sign_in(request.form.get("token", ""), session_id(), remember=remember)
        except AccountError as e:
            return accounts_page("expired", 400, error=str(e))
        g.pop("account", None)
        log("account_signed_in", "09_Profile")
        resp = redirect("/profile")
        # A brand-new cookie, never one the request brought (no session fixation). The shop session is left
        # alone, so this browser can still pay for the orders it placed.
        # Not remembered: a browser-session cookie, gone when the browser closes (the server limits apply too).
        resp.set_cookie(ACCOUNT_COOKIE, cookie, max_age=60 * 60 * 24 * 30 if remember else None, httponly=True,
                        samesite="Lax", secure=request.is_secure)
        return resp

    @app.post("/account/sign-out")
    def account_sign_out():
        if accounts is None:
            abort(404)
        resp = redirect("/profile")
        if same_origin() and current_account():
            accounts.sign_out(request.cookies.get(ACCOUNT_COOKIE), everywhere=request.form.get("everywhere") == "1")
            log("account_signed_out", "09_Profile")
            resp.delete_cookie(ACCOUNT_COOKIE, httponly=True, samesite="Lax", secure=request.is_secure)
        return resp

    @app.post("/account/claim")
    def account_claim():
        if accounts is None:
            abort(404)
        acc = current_account()
        if same_origin() and acc and acc["recent"]:  # adding orders needs a sign-in from the last 15 minutes
            accounts.confirm_unclaimed(acc["account_id"])
        return redirect("/profile#orders")

    @app.get("/about")
    def about():
        log("page_view", "07_About")
        return render_template("about.html", frame="07_About")

    @app.get("/policies")
    def policies():
        log("page_view", "08_Policies")
        return render_template("policies.html", frame="08_Policies")

    @app.errorhandler(404)
    def not_found(_):
        if request.path.startswith(("/api/", "/chat")):
            return jsonify(status="error", message="Not found"), 404
        return render_template("404.html", frame="01_Home"), 404

    # ---- API --------------------------------------------------------------------------------

    @app.post("/api/cart/quote")
    def api_quote():
        data = request.get_json(silent=True) or {}
        ids = data.get("items") if isinstance(data.get("items"), list) else []
        return jsonify(orders.quote([i for i in ids if isinstance(i, str)], data.get("delivery_id")))

    @app.post("/api/orders")
    def api_orders():
        if not same_origin():
            return jsonify(status="error", message="Cross-site order refused"), 403
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(status="error", message="Expected JSON"), 400
        ids = data.get("items") if isinstance(data.get("items"), list) else []
        try:
            placed = orders.place(ids, data.get("delivery_id"), data.get("name"), data.get("email"),
                                  data.get("phone"), data.get("consent"), session_id())
        except OrderError as e:
            log("order_rejected", "05_Checkout", reason=e.field)
            return jsonify(status="error", message=str(e), field=e.field, unavailable=e.unavailable), 409 \
                if e.unavailable else 400
        log("order_placed", "05_Checkout", order_id=placed["order_id"], value_zar=placed["total"])
        return jsonify(status="success", order_id=placed["order_id"], total=placed["total"])

    @app.post("/api/events")
    def api_events():
        data = request.get_json(silent=True) or {}
        etype, frame = data.get("event_type"), data.get("frame")
        if etype not in CLIENT_EVENT_TYPES or frame not in FRAMES:
            return jsonify(status="error", message="Event not accepted"), 400
        item_id = data.get("item_id") if data.get("item_id") in store.items else None
        reason = data.get("reason") if etype == "whatsapp_opened" and data.get("reason") in WHATSAPP_TOUCHPOINTS else None
        log(etype, frame, item_id=item_id, **({"reason": reason} if reason else {}))
        return jsonify(status="success")

    # ---- payment ----------------------------------------------------------------------------
    # Return redirects and webhooks are untrusted: they only make us ask the provider's API.

    def public_url(provider, path):
        # Real providers require PUBLIC_BASE_URL, so a URL sent to them never comes from the request's
        # Host header. Only the demo (same-site, relative redirects) falls back to the request.
        base = provider.env.get("PUBLIC_BASE_URL") or request.host_url
        return base.rstrip("/") + path

    def check_payment(payment):
        provider = providers.get(payment["provider"])
        if provider is None:
            return "pending"
        try:
            result = provider.fetch_status(payment)
        except PaymentError as e:
            app.logger.warning("payment status check failed: %s", e)
            return "pending"
        settled = orders.settle(payment["payment_id"], result["outcome"], result.get("detail"),
                                result.get("transaction_id"))
        log("payment_checked", "06_Order", order_id=payment["order_id"], provider=payment["provider"],
            outcome=settled, value_zar=payment["amount_cents"] // 100)
        if settled == "conflict":
            app.logger.error("payment %s for %s confirmed but could not be applied; needs a person",
                             payment["payment_id"], payment["order_id"])
            alerts.raise_alert("payment_conflict", f"Order {payment['order_id']}: {payment['provider']} payment "
                               "confirmed but not applied", {"order_id": payment["order_id"],
                                                             "provider": payment["provider"],
                                                             "amount_zar": payment["amount_cents"] / 100})
        return settled

    @app.post("/api/orders/<order_id>/pay")
    def api_pay(order_id):
        if not same_origin():
            return jsonify(status="error", message="Cross-site request refused"), 403
        data = request.get_json(silent=True) or {}
        provider = providers.get(data.get("provider"))
        if provider is None:
            return jsonify(status="error", message="That payment option isn't available."), 400
        try:
            order = orders.payable(order_id, session_id())
        except OrderError as e:
            return jsonify(status="error", message=str(e)), 404 if e.field == "order" else 400
        # Peach signs notificationUrl deliveries like Dashboard webhooks. Ozow's notifyUrl uses its older
        # hash format, which this shop does not verify, so Ozow is told through its Dashboard webhook only.
        notify = public_url(provider, "/webhooks/peach") if provider.name == "peach" else None
        try:
            created = provider.create(order, public_url(provider, f"/pay/return/{order_id}"), notify)
        except PaymentError as e:
            app.logger.warning("payment create failed: %s", e)
            return jsonify(status="error", message="We couldn't start the payment. Please try again shortly."), 502
        orders.add_payment(order_id, provider.name, created["provider_ref"], order["total"] * 100)
        log("payment_started", "06_Order", order_id=order_id, provider=provider.name, value_zar=order["total"])
        return jsonify(status="success", redirect_url=created["redirect_url"])

    @app.route("/pay/return/<order_id>", methods=["GET", "POST"])
    def pay_return(order_id):
        # Peach returns with a POST; Ozow with a GET. Neither is believed: we ask the API.
        if orders.get_public(order_id) is None:
            abort(404)
        for payment in orders.open_payments(order_id=order_id, limit=5):
            check_payment(payment)
        return redirect(f"/order/{order_id}", code=303)

    @app.post("/webhooks/<provider_name>")
    def webhook(provider_name):
        provider = providers.get(provider_name)
        if provider is None or provider_name == "demo":
            abort(404)
        raw = request.get_data(cache=False)  # verify the exact bytes, before any parsing
        headers = {k.lower(): v for k, v in request.headers.items()}
        if not provider.verify_webhook(headers, raw, public_url(provider, f"/webhooks/{provider_name}")):
            log("webhook_rejected", "06_Order", provider=provider_name)
            app.logger.warning("rejected %s webhook: signature did not verify", provider_name)
            alerts.raise_alert("webhook_rejected", f"A {provider_name} notification failed its signature check",
                               {"provider": provider_name})
            return jsonify(status="error"), 401
        log("webhook_received", "06_Order", provider=provider_name)
        for payment in orders.open_payments(provider=provider_name, limit=20):
            check_payment(payment)
        refund_flow.check(orders, {provider_name: provider}, events)  # e.g. Ozow's refund.complete
        return jsonify(status="ok")

    @app.get("/pay/demo/<ref>")
    def demo_pay_page(ref):
        demo = providers.get("demo")
        if demo is None or ref not in demo.outcomes:
            abort(404)
        return render_template("demo_pay.html", frame="06_Order", ref=ref)

    @app.post("/pay/demo/<ref>")
    def demo_pay(ref):
        demo = providers.get("demo")
        if demo is None or ref not in demo.outcomes or not same_origin():
            abort(404)
        outcome = request.form.get("outcome")
        demo.outcomes[ref] = "paid" if outcome == "paid" else "failed"
        payment = next((p for p in orders.open_payments(provider="demo") if p["provider_ref"] == ref), None)
        if payment is None:
            abort(404)
        return redirect(f"/pay/return/{payment['order_id']}", code=303)

    # ---- staff: alert onboarding ------------------------------------------------------------
    # Open on the computer running the shop, or from elsewhere with OPS_KEY. Secrets are never
    # entered or shown here: the page reads which settings exist and can send a test email.

    failures, failures_lock = {}, threading.Lock()

    def is_local():
        return request.remote_addr in ("127.0.0.1", "::1") and not any(h in request.headers for h in FORWARDING_HEADERS)

    def ops_token(key):
        return hmac.new(key.encode(), b"second-story-ops-v1", hashlib.sha256).hexdigest()

    def ops_allowed():
        if is_local():
            return True
        key = os.getenv("OPS_KEY")
        cookie = request.cookies.get(OPS_COOKIE, "")
        return bool(key and cookie and hmac.compare_digest(cookie, ops_token(key)))

    def locked_out(addr):
        with failures_lock:
            times = [t for t in failures.get(addr, []) if time.time() - t < OPS_LOCKOUT_SECONDS]
            failures[addr] = times
            return len(times) >= OPS_MAX_FAILURES

    def onboarding_steps():
        status = alerts.config.status()
        last_test = alerts.last_test()
        tested = bool(last_test and last_test.get("outcome") == "sent")
        done = [status["recipients"] != [] and not status["invalid_recipients"],
                bool(status["sender"]) and status["password_set"], None, tested]
        done[2] = done[0] and done[1]  # step 3 is a review: done once there is someone to send to, and a sender
        current = next((i for i, d in enumerate(done) if not d), len(done))
        return status, last_test, done, current

    def ops_refused():
        """None if this request may see staff pages; otherwise the response to send instead."""
        if ops_allowed():
            return None
        if not os.getenv("OPS_KEY"):
            abort(404)
        return render_template("ops_login.html", frame="ops", locked=locked_out(request.remote_addr)), 401

    def staff_response(html):
        resp = app.make_response(html)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Robots-Tag"] = "noindex"
        return resp

    @app.get("/ops/alerts")
    def ops_alerts():
        refused = ops_refused()
        if refused:
            return refused
        status, last_test, done, current = onboarding_steps()
        message = TEST_MESSAGES.get(request.args.get("test", ""))
        by_category = {}
        for rule_id, rule in RULES.items():
            by_category.setdefault(rule.category, []).append((rule_id, rule))
        return staff_response(render_template(
            "ops_alerts.html", frame="ops", status=status, last_test=last_test, done=done, current=current,
            message=message, message_ok=request.args.get("test") == "sent", rules=by_category,
            recent=alerts.recent(15), show_paths=is_local(), python=sys.executable, root=ROOT))

    @app.get("/ops/report")
    def ops_report():
        refused = ops_refused()
        if refused:
            return refused
        try:
            day = date.fromisoformat(request.args["week"]) if request.args.get("week") else None
        except ValueError:
            abort(404)
        start, end = reporting.week_bounds(day)
        report = reporting.build(store, orders.db_path, events.directory, start, end)
        week_start = date.fromisoformat(report["week_start"])
        return staff_response(render_template(
            "ops_report.html", frame="ops", r=report, zar=reporting.zar, pct=reporting.pct,
            prev_week=(week_start - timedelta(days=7)).isoformat(),
            next_week=(week_start + timedelta(days=7)).isoformat() if report["complete"] else None))

    @app.post("/ops/login")
    def ops_login():
        key = os.getenv("OPS_KEY")
        if not key or not same_origin():
            abort(404)
        addr = request.remote_addr
        if locked_out(addr):
            return render_template("ops_login.html", frame="ops", locked=True), 429
        if not hmac.compare_digest(request.form.get("key", "").encode(), key.encode()):
            with failures_lock:
                failures.setdefault(addr, []).append(time.time())
            if locked_out(addr):
                alerts.raise_alert("ops_access_denied", f"{OPS_MAX_FAILURES} wrong staff keys in 15 minutes; locked out",
                                   {"attempts": OPS_MAX_FAILURES})
            return render_template("ops_login.html", frame="ops", wrong=True, locked=locked_out(addr)), 401
        resp = redirect("/ops/alerts", code=303)
        resp.set_cookie(OPS_COOKIE, ops_token(key), max_age=12 * 60 * 60, httponly=True, samesite="Strict",
                        secure=request.is_secure, path="/ops")
        return resp

    @app.post("/ops/alerts/test")
    def ops_alerts_test():
        if not ops_allowed() or not same_origin():
            abort(404)
        result = alerts.send_test(who="the staff alerts page")  # synchronous: the person waits for the answer
        return redirect(f"/ops/alerts?test={result['outcome']}#step-4", code=303)

    def chat_too_large():
        return jsonify(status="error", message="That message is too long."), 413

    @app.post("/chat")
    def chat():
        # Checked in this order, before the body is read or anything is logged.
        origin = (request.headers.get("Origin") or "").rstrip("/")
        if not same_origin() and origin not in cross_site_ok:
            return jsonify(status="error", message="This request isn't allowed from another site."), 403
        if (request.content_length or 0) > CHAT_MAX_BYTES:
            return chat_too_large()
        # Per session and per address: a client that drops cookies gets a new session on every call.
        # remote_addr is the connection's address, or with TRUSTED_PROXIES set, the address the proxy saw.
        by_session, by_address = app.config["CHAT_LIMITS"]
        keys = ((by_session, "sid:" + session_id()), (by_address, "ip:" + str(request.remote_addr)))
        allowed = [limiter.allow(key) for limiter, key in keys]
        if not all(allowed):
            wait = max(limiter.retry_after(key) for limiter, key in keys)
            resp = jsonify(status="rate_limited",
                           message="You're asking faster than we can answer. Please wait a minute and try again.")
            resp.headers["Retry-After"] = str(wait)
            return resp, 429
        # Read at most one byte past the limit: a chunked body has no Content-Length to check up front.
        raw = b""
        while len(raw) <= CHAT_MAX_BYTES:
            chunk = request.stream.read(CHAT_MAX_BYTES + 1 - len(raw))
            if not chunk:
                break
            raw += chunk
        if len(raw) > CHAT_MAX_BYTES:
            return chat_too_large()
        try:
            data = json.loads(raw) if request.is_json else None
        except (ValueError, RecursionError):  # RecursionError: deeply nested brackets
            data = None
        if not isinstance(data, dict) or not str(data.get("message") or "").strip():
            return jsonify(status="error", message="No message"), 400
        frame = data.get("frame") if data.get("frame") in FRAMES else "01_Home"
        product_id = data.get("product_id") if data.get("product_id") in store.items else None
        product_meta = data.get("product") if isinstance(data.get("product"), dict) else None
        message = str(data["message"])[:500]
        result = chat_bot.answer(message, frame, product_id, product_meta, session=session_id())
        log("chat_question", frame, item_id=product_id, query=message, confidence=result["confidence"],
            handoff=result["handoff"], sources=result["sources"], kb_version=result["kb_version"],
            lang=result["lang"], outcome=result["translation"])
        return jsonify(status="success", reply=result["reply"], context_echo=frame, sources=result["sources"],
                       handoff=result["handoff"], items=result["items"], confidence=result["confidence"],
                       whatsapp=result["whatsapp"], lang=result["lang"], lang_label=LANGUAGES.get(result["lang"]),
                       reply_en=result.get("reply_en"))

    return app


if __name__ == "__main__":
    create_app().run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")), debug=False)
