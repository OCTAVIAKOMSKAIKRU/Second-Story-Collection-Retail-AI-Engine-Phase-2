"""Second Story Collective: the shop and its assistant.

Run:  pip install -r requirements.txt && python app.py   (http://127.0.0.1:5000)

Settings (environment variables, all optional):
  STORE_DB          SQLite file for orders           (default data/store.db)
  EVENTS_DIR        folder for the event log           (default data/events)
  WHATSAPP_NUMBER   team number for assistant handoffs (digits, e.g. 27821234567); unset = no link
  ALLOWED_ORIGINS   comma-separated origins allowed to call /chat cross-site (e.g. a Figma prototype)
  PUBLIC_BASE_URL   the shop's public https address, used for payment return and webhook URLs
  Payment providers: see store/payments.py and docs/payments/PAYMENTS.md (OZOW_*, PEACH_*, PAYMENTS_DEMO).

Phase 2 contract kept: POST /chat {message, frame, product} -> {status, reply, context_echo}.
"""
import os
import secrets

from flask import Flask, abort, g, jsonify, redirect, render_template, request
from flask_cors import CORS

from store.catalog import ROOT, load_store
from store.events import CLIENT_EVENT_TYPES, FRAMES, EventLog
from store.knowledge import Assistant
from store.orders import OrderBook, OrderError
from store import refunds as refund_flow
from store.payments import PaymentError, providers_from_env

SESSION_COOKIE = "ss_sid"


def create_app(store_db=None, events_dir=None, whatsapp_number=None, payment_providers=None):
    app = Flask(__name__)
    store = load_store()  # fails loudly if a catalogue gate fails
    assistant = Assistant(store, whatsapp_number if whatsapp_number is not None else os.getenv("WHATSAPP_NUMBER"))
    orders = OrderBook(store_db or os.getenv("STORE_DB") or os.path.join(ROOT, "data", "store.db"), store)
    events = EventLog(events_dir or os.getenv("EVENTS_DIR") or os.path.join(ROOT, "data", "events"))
    providers = payment_providers if payment_providers is not None else providers_from_env()
    app.config.update(STORE=store, ASSISTANT=assistant, ORDERS=orders, EVENTS=events, PAYMENTS=providers,
                      JSON_SORT_KEYS=False)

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
        return {"store": store, "availability": orders.availability, "payment_providers": providers}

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
                               can_pay=owner and o["status"] == "awaiting_payment")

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
        log(etype, frame, item_id=item_id)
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
            app.logger.warning("rejected %s webhook: signature did not verify", provider_name)  # alert on this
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

    @app.post("/chat")
    def chat():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not str(data.get("message") or "").strip():
            return jsonify(status="error", message="No message"), 400
        frame = data.get("frame") if data.get("frame") in FRAMES else "01_Home"
        product_id = data.get("product_id") if data.get("product_id") in store.items else None
        product_meta = data.get("product") if isinstance(data.get("product"), dict) else None
        message = str(data["message"])[:500]
        result = assistant.answer(message, frame, product_id, product_meta)
        log("chat_question", frame, item_id=product_id, query=message, confidence=result["confidence"],
            handoff=result["handoff"], sources=result["sources"], kb_version=result["kb_version"])
        return jsonify(status="success", reply=result["reply"], context_echo=frame, sources=result["sources"],
                       handoff=result["handoff"], items=result["items"], confidence=result["confidence"])

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=False)
