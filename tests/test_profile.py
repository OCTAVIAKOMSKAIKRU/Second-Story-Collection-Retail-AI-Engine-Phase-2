"""'Your pieces': this browser's orders and saved pieces. No account; ownership is the session cookie, the
same rule as the order page. All customer data here is synthetic."""


def place(client, customer, items=("SSC-0005",), delivery="paxi"):
    r = client.post("/api/orders", json={"items": list(items), "delivery_id": delivery, **customer})
    assert r.status_code == 200
    return r.get_json()["order_id"]


def test_profile_without_orders_invites_browsing(client):
    page = client.get("/profile")
    assert page.status_code == 200
    assert b"No orders from this browser yet" in page.data and b"data-saved-view" in page.data


def test_profile_lists_own_orders_with_next_step_and_no_contact_details(app, client, customer):
    oid = place(client, customer)
    page = client.get("/profile").data.decode()
    assert oid in page and "Awaiting payment" in page and "R1,010" in page  # R950 + PAXI R60
    assert "Samsung Microwave" in page
    assert customer["email"] not in page and customer["phone"] not in page and customer["name"] not in page

    stranger = app.test_client()  # another browser
    assert oid not in stranger.get("/profile").data.decode()


def test_profile_shows_delivery_status_but_not_staff_notes_or_courier_refs(app, client, customer):
    oid = place(client, customer)
    orders = app.config["ORDERS"]
    pid = orders.add_payment(oid, "demo", f"ref-{oid}", 1010 * 100)
    assert orders.settle(pid, "paid") == "paid"
    orders.dispatch(oid, "Kamo", "whatsapp", "PX99990000", note="synthetic staff note")
    page = client.get("/profile").data.decode()
    assert "On its way" in page
    assert "PX99990000" not in page and "synthetic staff note" not in page and "Kamo" not in page


def test_items_lookup_gives_live_availability_and_drops_unknown_ids(client, customer):
    r = client.post("/api/items", json={"items": ["SSC-0005", "SSC-0001", "NOPE", 7, "SSC-0005"]}).get_json()
    assert [i["id"] for i in r["items"]] == ["SSC-0005", "SSC-0001"]
    assert all(i["availability"] == "available" for i in r["items"])
    place(client, customer)
    after = client.post("/api/items", json={"items": ["SSC-0005"]}).get_json()["items"][0]
    assert after["availability"] == "reserved" and set(after) == {
        "id", "title", "price_zar", "category", "grade", "grade_label", "availability", "your_order"}


def test_items_lookup_marks_pieces_in_your_own_order_but_not_someone_elses(app, client, customer):
    oid = place(client, customer, items=("SSC-0001",))
    assert client.post("/api/items", json={"items": ["SSC-0001"]}).get_json()["items"][0]["your_order"] == oid
    stranger = app.test_client()
    theirs = stranger.post("/api/items", json={"items": ["SSC-0001"]}).get_json()["items"][0]
    assert theirs["your_order"] is None and theirs["availability"] == "reserved"


def test_items_lookup_rejects_bad_input_quietly(client):
    assert client.post("/api/items", json={"items": "SSC-0005"}).get_json()["items"] == []
    assert client.post("/api/items", data="not json").get_json()["items"] == []


def test_save_events_are_accepted_from_the_browser(client):
    ok = client.post("/api/events", json={"event_type": "save_item", "frame": "03_Product", "item_id": "SSC-0001"})
    assert ok.status_code == 200
    assert client.post("/api/events", json={"event_type": "unsave_item", "frame": "09_Profile"}).status_code == 200
    assert client.post("/api/events", json={"event_type": "order_placed", "frame": "09_Profile"}).status_code == 400


def test_nav_and_product_page_offer_saving(client):
    assert b'href="/profile"' in client.get("/").data
    page = client.get("/item/SSC-0001").data
    assert b'data-save-item="SSC-0001"' in page and b'aria-pressed="false"' in page
