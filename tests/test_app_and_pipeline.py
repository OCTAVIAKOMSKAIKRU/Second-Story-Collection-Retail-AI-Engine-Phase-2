"""Pages, API, the Phase 2 /chat contract, the event log and its report, end to end in-process."""
import json

import pytest

from scripts import events_report


@pytest.mark.parametrize("path", ["/", "/shop", "/shop?category=Home&grade=A", "/item/SSC-0001", "/cart",
                                  "/checkout", "/about", "/policies"])
def test_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert b"Second Story" in r.data


def test_unknown_pages_404(client):
    assert client.get("/item/NOPE").status_code == 404
    assert client.get("/shop?category=Cars").status_code == 404
    assert client.get("/order/SS-000000000000").status_code == 404


def test_security_headers_and_session_cookie(client):
    r = client.get("/")
    assert "script-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    cookie = r.headers["Set-Cookie"]
    assert "ss_sid=" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_phase2_chat_contract(client):
    r = client.post("/chat", json={"message": "How long is shipping?", "frame": "05_Checkout"})
    body = r.get_json()
    assert r.status_code == 200 and body["status"] == "success" and body["context_echo"] == "05_Checkout"
    assert "PAXI" in body["reply"] and body["sources"] == ["fact:delivery"]
    assert client.post("/chat", json={}).status_code == 400
    assert client.post("/chat", data="not json").status_code == 400


def test_chat_errors_do_not_leak_internals(client):
    r = client.post("/chat", json={"message": 123})
    assert r.status_code == 200  # coerced to text, answered or handed off; no stack trace


def test_full_purchase_and_double_sale_over_http(client, customer):
    q = client.post("/api/cart/quote", json={"items": ["SSC-0007"], "delivery_id": "postnet"}).get_json()
    assert q["total"] == 480 + 100
    ok = client.post("/api/orders", json={"items": ["SSC-0007"], "delivery_id": "postnet", **customer})
    assert ok.status_code == 200
    order_id = ok.get_json()["order_id"]
    page = client.get(f"/order/{order_id}")
    assert page.status_code == 200 and b"awaiting payment" in page.data and b"shopper@example.com" not in page.data
    assert b"Reserved" in client.get("/shop").data
    again = client.post("/api/orders", json={"items": ["SSC-0007"], "delivery_id": "postnet", **customer})
    assert again.status_code == 409 and again.get_json()["unavailable"] == ["SSC-0007"]


def test_client_price_is_ignored(client, customer):
    r = client.post("/api/orders", json={"items": ["SSC-0004"], "delivery_id": "woodstock", "total": 1,
                                         "price_zar": 1, **customer})
    assert r.get_json()["total"] == 540


def test_cross_site_order_refused(client, customer):
    r = client.post("/api/orders", json={"items": ["SSC-0002"], "delivery_id": "paxi", **customer},
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_client_events_are_allowlisted(client):
    assert client.post("/api/events", json={"event_type": "add_to_cart", "frame": "03_Product", "item_id": "SSC-0001"}).status_code == 200
    assert client.post("/api/events", json={"event_type": "order_placed", "frame": "05_Checkout"}).status_code == 400


def read_events(app):
    out = []
    for p in sorted((app.config["TMP"] / "events").glob("*.jsonl")):
        out += [json.loads(l) for l in p.read_text().splitlines()]
    return out


def test_event_log_holds_no_personal_data(app, client, customer):
    client.get("/item/SSC-0005")
    client.post("/chat", json={"message": "my number is 082 123 4567, email me at a@b.co", "frame": "03_Product",
                               "product_id": "SSC-0005"})
    client.post("/api/orders", json={"items": ["SSC-0005"], "delivery_id": "paxi", **customer})
    events = read_events(app)
    raw = json.dumps(events)
    assert "082 123 4567" not in raw and "a@b.co" not in raw
    assert customer["email"] not in raw and customer["name"] not in raw
    assert {e["event_type"] for e in events} >= {"product_view", "chat_question", "order_placed"}
    sessions = {e["session_id"] for e in events}
    assert len(sessions) == 1 and None not in sessions, "one browser session, present from the first event"


def test_report_balances_reconciles_and_links_questions_to_orders(app, client, customer):
    client.get("/item/SSC-0012")
    client.post("/chat", json={"message": "Is it scratched?", "frame": "03_Product", "product_id": "SSC-0012"})
    client.post("/chat", json={"message": "Do you sell car tires?"})
    client.post("/api/events", json={"event_type": "add_to_cart", "frame": "03_Product", "item_id": "SSC-0012"})
    client.post("/api/orders", json={"items": ["SSC-0012"], "delivery_id": "woodstock", **customer})

    events_dir = app.config["TMP"] / "events"
    log_file = sorted(events_dir.glob("*.jsonl"))[0]
    lines = log_file.read_text().splitlines()
    log_file.write_text("\n".join(lines + [lines[0], "{broken", json.dumps({"schema": "events-v1", "event_id": "x",
                        "ts": "2026-12-14T00:00:00Z", "event_type": "page_view", "frame": "01_Home", "query": "me@x.com"})]) + "\n")

    rec = events_report.run([str(log_file)], str(app.config["TMP"] / "store.db"))
    assert rec["balanced"] is True
    assert rec["lines_read"] == rec["valid"] + rec["quarantined"] + rec["duplicates"]
    assert rec["duplicates"] == 1 and rec["quarantine_reasons"] == {"not_json": 1, "personal_data_in_log": 1}
    assert rec["outcome"] == "failed" and "personal data found in the event log" in rec["gate_failures"]
    assert rec["funnel"]["ordered"] == 1 and rec["funnel"]["order_rate_if_asked"] == 1.0
    assert rec["reconciliation"]["in_log_not_db"] == [] and rec["reconciliation"]["orders_in_db"] == 1
    assert rec["monitors"]["handoff_share"] == 0.5
    assert rec["top_unanswered"][0]["query"] == "Do you sell car tires?"


def test_report_is_deterministic(app, client):
    client.post("/chat", json={"message": "PAXI"})
    path = [str(p) for p in sorted((app.config["TMP"] / "events").glob("*.jsonl"))]
    a, b = events_report.run(path, "nope.db"), events_report.run(path, "nope.db")
    for key in ("lines_read", "valid", "monitors", "funnel", "events_by_type"):
        assert a[key] == b[key]
