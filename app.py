"""Second Story Collective: the shop and its assistant.

Run:  pip install -r requirements.txt && python app.py   (http://127.0.0.1:5000)

Settings (environment variables, all optional):
  STORE_DB          SQLite file for orders           (default data/store.db)
  EVENTS_DIR        folder for the event log           (default data/events)
  WHATSAPP_NUMBER   team number for assistant handoffs (digits, e.g. 27821234567); unset = no link
  ALLOWED_ORIGINS   comma-separated origins allowed to call /chat cross-site (e.g. a Figma prototype)

Phase 2 contract kept: POST /chat {message, frame, product} -> {status, reply, context_echo}.
"""
import os
import secrets

from flask import Flask, abort, g, jsonify, render_template, request
from flask_cors import CORS

from store.catalog import ROOT, load_store
from store.events import CLIENT_EVENT_TYPES, FRAMES, EventLog
from store.knowledge import Assistant
from store.orders import OrderBook, OrderError

SESSION_COOKIE = "ss_sid"


def create_app(store_db=None, events_dir=None, whatsapp_number=None):
    app = Flask(__name__)
    store = load_store()  # fails loudly if a catalogue gate fails
    assistant = Assistant(store, whatsapp_number if whatsapp_number is not None else os.getenv("WHATSAPP_NUMBER"))
    orders = OrderBook(store_db or os.getenv("STORE_DB") or os.path.join(ROOT, "data", "store.db"), store)
    events = EventLog(events_dir or os.getenv("EVENTS_DIR") or os.path.join(ROOT, "data", "events"))
    app.config.update(STORE=store, ASSISTANT=assistant, ORDERS=orders, EVENTS=events, JSON_SORT_KEYS=False)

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
        if g.get("new_sid"):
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
        return {"store": store, "availability": orders.availability}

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
        return render_template("order.html", frame="06_Order", order=o, delivery=store.delivery[o["delivery_id"]])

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
