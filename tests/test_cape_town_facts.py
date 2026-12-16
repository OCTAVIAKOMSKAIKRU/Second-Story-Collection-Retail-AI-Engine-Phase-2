"""Facts v2 (2026-12-16): based in Cape Town, free Cape Town hand delivery, Woodstock collection retired,
returns within 30 days. All customer data is synthetic."""
import sqlite3


def test_checkout_offers_cape_town_delivery_and_no_longer_woodstock(client):
    client.get("/")
    page = client.get("/checkout").get_data(as_text=True)
    assert 'value="cpt_drop"' in page and "Cape Town hand delivery" in page
    assert 'value="woodstock"' not in page and "Woodstock" not in page


def test_no_page_names_woodstock_any_more(client):
    for path in ("/", "/shop", "/about", "/policies", "/item/SSC-0005", "/profile"):
        assert "Woodstock" not in client.get(path).get_data(as_text=True).replace("Woodstock cafe", ""), path


def test_an_older_woodstock_order_still_displays(client, customer):
    client.get("/")
    oid = client.post("/api/orders", json={"items": ["SSC-0002"], "delivery_id": "cpt_drop", **customer}).get_json()["order_id"]
    with sqlite3.connect(client.application.config["ORDERS"].db_path) as db:
        db.execute("UPDATE orders SET delivery_id = 'woodstock' WHERE order_id = ?", (oid,))
    r = client.get(f"/order/{oid}")
    assert r.status_code == 200 and oid in r.get_data(as_text=True)


def test_the_assistant_gives_the_new_facts(client):
    def ask(q):
        return client.post("/chat", json={"message": q}).get_json()
    assert "within 30 days" in ask("can I return something?")["reply"]
    assert "free" in ask("do you deliver free in Cape Town?")["reply"]
    collect = ask("can I collect in Woodstock?")
    assert "no walk-in store or collection point" in collect["reply"] and collect["handoff"] is False
