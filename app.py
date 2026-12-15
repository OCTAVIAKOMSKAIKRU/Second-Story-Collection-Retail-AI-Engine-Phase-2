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
  HOST              address to listen on (default 127.0.0.1; the Docker image sets 0.0.0.0 inside the container)

Phase 2 contract kept: POST /chat {message, frame, product} -> {status, reply, context_echo}.
"""
import hashlib
import hmac
import os
import secrets
import sys
import threading
import time
from datetime import date, timedelta

from flask import Flask, abort, g, jsonify, redirect, render_template, request
from flask_cors import CORS

from store import reporting
from store.alerts import RULES, notifier_from_env
from store.catalog import ROOT, load_store
from store.events import CLIENT_EVENT_TYPES, FRAMES, WHATSAPP_TOUCHPOINTS, EventLog
from store.knowledge import Assistant
from store.orders import OrderBook, OrderError
from store import refunds as refund_flow
from store.payments import PaymentError, providers_from_env
from store.translate import LANGUAGES, MultilingualAssistant, translator_from_env
from store.whatsapp import wa_link

SESSION_COOKIE = "ss_sid"
OPS_COOKIE = "ss_ops"
OPS_MAX_FAILURES, OPS_LOCKOUT_SECONDS = 5, 15 * 60
FORWARDING_HEADERS = ("X-Forwarded-For", "Forwarded", "X-Real-IP")
TEST_MESSAGES = {  # fixed text per outcome: nothing from the query string is echoed into the page
    "sent": "Test email sent. Check both inboxes, and the spam folder the first time.",
    "not_configured": "Not sent: finish steps 1 and 2 first.",
    "login_refused": "Gmail refused the login. Check ALERT_SMTP_USER and that ALERT_SMTP_PASSWORD is an app password.",
    "recipient_refused": "Gmail refused a recipient address. Check ALERT_TO.",
    "cannot_connect": "Couldn't reach Gmail. Check this computer's internet connection or firewall.",
    "smtp_error": "Gmail returned an error. Try again in a minute.",
}


def create_app(store_db=None, events_dir=None, whatsapp_number=None, payment_providers=None, alert_notifier=None,
               translator=None):
    app = Flask(__name__)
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
    app.config.update(STORE=store, ASSISTANT=assistant, ORDERS=orders, EVENTS=events, PAYMENTS=providers,
                      ALERTS=alerts, JSON_SORT_KEYS=False)

    origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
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
                "multilingual": chat_bot.translator is not None}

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
        owner = orders.is_owner(order_id, session_id())
        return render_template("order.html", frame="06_Order", order=o, delivery=store.delivery[o["delivery_id"]],
                               can_pay=owner and o["status"] == "awaiting_payment",
                               owner=owner,
                               fulfilment=orders.fulfilment(order_id) if owner else None)  # tracking: buyer only

    @app.get("/profile")
    def profile():
        """'Your pieces': this browser's orders (server, by session cookie, the order page's own ownership
        rule) and saved pieces (ids kept in the browser). No account, no password, no contact details shown."""
        log("page_view", "09_Profile")
        mine = [orders.get_public(o["order_id"]) for o in orders.orders_for_session(session_id(), limit=10)]
        # Only the delivery status reaches the page: not staff names, notes or courier references.
        fulfil = {o["order_id"]: (orders.fulfilment(o["order_id"]) or {}).get("status") for o in mine if o}
        return render_template("profile.html", frame="09_Profile", my_orders=[o for o in mine if o], fulfil=fulfil)

    @app.post("/api/items")
    def api_items():
        """Public listing details and live availability for saved pieces. Unknown ids are dropped."""
        data = request.get_json(silent=True) or {}
        ids = data.get("items") if isinstance(data.get("items"), list) else []
        ids = list(dict.fromkeys(i for i in ids if isinstance(i, str) and i in store.items))[:50]
        # Pieces in this browser's own (not cancelled) orders, so they read "in your order", not "reserved".
        yours = {}
        for o in orders.orders_for_session(session_id(), limit=10):
            if o["status"] != "cancelled":
                for line in (orders.get_public(o["order_id"]) or {}).get("lines", []):
                    yours.setdefault(line["item_id"], o["order_id"])
        out = []
        for i in ids:
            v = item_view(store.items[i])
            out.append({"id": i, "title": v["title"], "price_zar": v["price_zar"], "category": v["category"],
                        "grade": v["grade"], "grade_label": v["grade_info"]["label"], "availability": v["availability"],
                        "your_order": yours.get(i)})
        return jsonify(status="success", items=out)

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

    @app.post("/chat")
    def chat():
        data = request.get_json(silent=True)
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
