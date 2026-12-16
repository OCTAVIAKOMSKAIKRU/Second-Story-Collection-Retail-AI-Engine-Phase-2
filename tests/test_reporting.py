"""The weekly operations report, checked against a hand-built week whose numbers are worked out below.

All orders, payments and shoppers are synthetic. The week is Monday 7 to Sunday 13 December 2026 (SAST),
which is 2026-12-06T22:00Z to 2026-12-13T22:00Z.
"""
import hashlib
import json
import sqlite3
from datetime import date, datetime, timezone

import pytest

from app import create_app
from scripts import ops_report
from store import reporting
from store.alerts import AlertConfig, Notifier
from store.events import SCHEMA_VERSION

NOW = datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc)
START, END = reporting.week_bounds(date(2026, 12, 9))


def _order(orders, customer, items, delivery, created, paid_at=None, provider="demo"):
    retired = delivery not in orders.store.delivery_offered  # an older order with a retired option (woodstock)
    placed = orders.place(items, "cpt_drop" if retired else delivery, customer["name"], customer["email"],
                          customer["phone"], True)
    oid = placed["order_id"]
    with sqlite3.connect(orders.db_path) as db:
        db.execute("UPDATE orders SET created_at = ? WHERE order_id = ?", (created, oid))
        if retired:
            db.execute("UPDATE orders SET delivery_id = ? WHERE order_id = ?", (delivery, oid))
    if paid_at:
        pid = orders.add_payment(oid, provider, f"ref-{oid}", placed["total"] * 100)
        assert orders.settle(pid, "paid") == "paid"
        with sqlite3.connect(orders.db_path) as db:
            db.execute("UPDATE payments SET created_at = ?, updated_at = ? WHERE payment_id = ?", (created, paid_at, pid))
    return oid


def _event(ts, etype, session, **fields):
    e = {"schema": SCHEMA_VERSION, "event_id": hashlib.md5(f"{ts}{etype}{session}".encode()).hexdigest(),
         "ts": ts, "event_type": etype, "session_id": session, "frame": "01_Home", **fields}
    return json.dumps(e)


@pytest.fixture
def week(app, customer):
    """Builds the week. Expected figures:
    A  SSC-0005 R950 + SSC-0010 R260, PAXI R60, paid Tue 8 Dec        -> R1,270
    B  SSC-0003 R220, Courier Guy R120, paid Thu 10 Dec, R100 refunded -> R340
    C  SSC-0001 Cape Town hand delivery, placed Wed 9 Dec, unpaid (reserves the chair); an Ozow attempt failed
    A further R50 refund on B is only requested, and an event just after Sunday midnight is the next week's.
    D  SSC-0002 R280, Woodstock collection R0 (retired option, an older order), paid Wed 2 Dec (the week before)
    """
    orders = app.config["ORDERS"]
    a = _order(orders, customer, ["SSC-0005", "SSC-0010"], "paxi", "2026-12-08T09:00:00Z", "2026-12-08T10:00:00Z")
    b = _order(orders, customer, ["SSC-0003"], "courier_guy", "2026-12-10T11:00:00Z", "2026-12-10T12:00:00Z")
    c = _order(orders, customer, ["SSC-0001"], "cpt_drop", "2026-12-09T08:00:00Z")
    _order(orders, customer, ["SSC-0002"], "woodstock", "2026-12-02T08:00:00Z", "2026-12-02T09:00:00Z")
    failed = orders.add_payment(c, "ozow", "ref-c", 65000)
    orders.settle(failed, "failed")
    with sqlite3.connect(orders.db_path) as db:
        db.execute("UPDATE payments SET created_at = '2026-12-09T08:05:00Z' WHERE payment_id = ?", (failed,))
        pay_b = db.execute("SELECT payment_id FROM payments WHERE order_id = ? AND status = 'paid'", (b,)).fetchone()[0]
        db.execute("INSERT INTO refunds (order_id, payment_id, amount_cents, reason, status, requested_by, requested_at, "
                   "approved_by, approved_at, updated_at) VALUES (?, ?, 10000, 'synthetic: small mark', 'complete', "
                   "'staff-a', '2026-12-11T08:00:00Z', 'staff-b', '2026-12-11T09:00:00Z', '2026-12-11T10:00:00Z')",
                   (b, pay_b))
        # A second refund only requested: not money out yet, so not counted.
        db.execute("INSERT INTO refunds (order_id, payment_id, amount_cents, reason, status, requested_by, requested_at, "
                   "updated_at) VALUES (?, ?, 5000, 'synthetic: not yet approved', 'requested', 'staff-a', "
                   "'2026-12-12T08:00:00Z', '2026-12-12T08:00:00Z')", (b, pay_b))

    events = app.config["TMP"] / "events"
    events.mkdir(exist_ok=True)
    lines = [
        _event("2026-12-08T08:00:00.000Z", "page_view", "s1"), _event("2026-12-08T08:01:00.000Z", "product_view", "s1"),
        _event("2026-12-08T08:02:00.000Z", "add_to_cart", "s1"), _event("2026-12-08T08:03:00.000Z", "checkout_started", "s1"),
        _event("2026-12-08T08:04:00.000Z", "order_placed", "s1", order_id=a),
        _event("2026-12-08T09:00:00.000Z", "page_view", "s2"), _event("2026-12-08T09:01:00.000Z", "product_view", "s2"),
        _event("2026-12-08T09:02:00.000Z", "add_to_cart", "s2"), _event("2026-12-08T09:03:00.000Z", "checkout_started", "s2"),
        _event("2026-12-08T09:04:00.000Z", "chat_question", "s2", query="do you deliver to Polokwane", confidence=0.1,
               handoff=True),
        _event("2026-12-08T10:00:00.000Z", "page_view", "s3"),
    ]
    lines.append(lines[0])                      # a duplicate: counted once, reported as skipped
    lines.append("{not json")                   # a corrupt line: skipped
    (events / "events-2026-12-08.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Sunday 6 Dec 23:30 SAST belongs to the week before, though its UTC file is 6 Dec.
    (events / "events-2026-12-06.jsonl").write_text(_event("2026-12-06T21:30:00.000Z", "page_view", "s0") + "\n",
                                                    encoding="utf-8")
    # Monday 14 Dec 00:30 SAST belongs to the week after, though its UTC file is 13 Dec.
    (events / "events-2026-12-13.jsonl").write_text(_event("2026-12-13T22:30:00.000Z", "page_view", "s9") + "\n",
                                                    encoding="utf-8")
    return {"a": a, "b": b, "c": c, "db": orders.db_path, "events": str(events)}


def build(app, week, now=NOW):
    return reporting.build(app.config["STORE"], week["db"], week["events"], START, END, now=now)


def test_week_runs_monday_to_sunday_in_south_african_time():
    assert START.isoformat() == "2026-12-06T22:00:00+00:00" and END.isoformat() == "2026-12-13T22:00:00+00:00"
    assert reporting.week_bounds(date(2026, 12, 13)) == (START, END)          # Sunday: same week
    assert reporting.week_bounds(date(2026, 12, 14))[0] == END                 # Monday: the next one


def test_money_counts_confirmed_payments_and_completed_refunds(app, week):
    m = build(app, week)["money"]
    assert m == {"orders_paid": 2, "item_sales_zar": 1430, "delivery_fees_zar": 180, "refunds_zar": 100.0,
                 "refund_count": 1, "net_takings_zar": 1510.0, "average_order_zar": 805.0,
                 "orders_placed": 3, "still_awaiting_payment": 1}


def test_week_over_week_change(app, week):
    r = build(app, week)
    assert r["previous_week"]["orders_paid"] == 1 and r["previous_week"]["net_takings_zar"] == 280
    assert r["change"]["net_takings_zar"] == 1230 and r["change"]["orders_paid"] == 1


def test_stock_sell_through_and_days_to_sell(app, week):
    s = build(app, week)["stock"]
    assert (s["sold_in_week"], s["on_offer_at_week_start"], s["sold_all_time"]) == (3, 11, 4)
    assert s["sell_through"] == round(3 / 11, 4)
    assert s["median_days_to_sell_week"] == 26          # 16, 26 and 32 days
    assert (s["on_offer_now"], s["reserved_now"]) == (7, 1)
    assert sum(b["items"] for b in s["age_bands"]) == 7
    assert s["by_grade"]["A"]["sold_in_week"] == 2 and s["by_grade"]["B"]["sold_in_week"] == 1
    assert s["by_category"]["Appliances"] == {"sold_in_week": 2, "item_sales_zar": 1210, "on_offer": 1}


def test_old_stock_is_flagged_for_a_price_review(app, week):
    later = datetime(2027, 1, 20, tzinfo=timezone.utc)
    r = build(app, week, now=later)
    assert r["stock"]["price_review"][0]["id"] == "SSC-0004"   # in since 10 Nov: the oldest still on offer
    assert any("price review" in a for a in r["actions"])


def test_delivery_mix_and_payment_success(app, week):
    r = build(app, week)
    mix = {d["id"]: d["orders"] for d in r["delivery"]}
    assert mix == {"paxi": 1, "postnet": 0, "courier_guy": 1, "cpt_drop": 0}  # retired woodstock: no orders this week
    pay = {p["provider"]: p for p in r["payments"]}
    assert (pay["demo"]["paid"], pay["demo"]["success_rate"]) == (2, 1.0)
    assert (pay["ozow"]["failed"], pay["ozow"]["success_rate"]) == (1, 0.0)


def test_funnel_from_the_event_log(app, week):
    f = build(app, week)["funnel"]
    assert (f["sessions"], f["viewed_a_product"], f["added_to_cart"], f["started_checkout"], f["placed_an_order"]) == \
        (3, 2, 2, 2, 1)
    assert f["conversion"] == round(1 / 3, 4) and f["abandoned_checkouts"] == 1
    assert (f["questions"], f["handoff_share"]) == (1, 1.0)
    assert f["events_skipped"] == 2


def test_actions_name_what_the_numbers_show(app, week):
    actions = " ".join(build(app, week)["actions"])
    assert "reserved by unpaid orders" in actions and "refund(s) completed" in actions
    assert "started checkout without ordering" in actions
    assert "ozow" not in actions  # one failed attempt is too few to call a trend


def test_report_never_writes_to_the_database(app, week, tmp_path):
    before = hashlib.sha256(open(week["db"], "rb").read()).hexdigest()
    build(app, week)
    assert hashlib.sha256(open(week["db"], "rb").read()).hexdigest() == before
    missing = tmp_path / "nothing.db"
    reporting.build(app.config["STORE"], str(missing), str(tmp_path / "none"), START, END, now=NOW)
    assert not missing.exists()  # an absent database is reported as empty, not created


def test_text_version_marks_sample_data_and_leaves_out_shopper_questions(app, week, customer):
    text = reporting.as_text(build(app, week))
    assert "Sample data" in text and "Net takings      R1,510" in text and "+R1,230" in text
    assert "Polokwane" not in text                     # questions stay on the staff page
    for detail in customer.values():
        if isinstance(detail, str):
            assert detail not in text


def test_staff_page_shows_the_week(client, week):
    r = client.get("/ops/report?week=2026-12-09")
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert "The week of <em>2026-12-07</em>" in page and "R1,510" in page and "▲ +R1,230" in page
    assert "do you deliver to Polokwane" in page and "week=2026-11-30" in page


def test_staff_page_is_hidden_from_other_computers(client):
    assert client.get("/ops/report", environ_base={"REMOTE_ADDR": "203.0.113.9"}).status_code == 404
    assert client.get("/ops/report?week=not-a-date").status_code == 404


def test_report_email_goes_through_the_alerts_notifier(tmp_path, outbox):
    n = Notifier(AlertConfig(to=["ops-a@example.com"], user="alerts@example.com", password="x"), str(tmp_path / "a"),
                 sender=outbox.append, synchronous=True)
    assert n.send_report("Weekly report · test", "body")["outcome"] == "sent"
    assert outbox[0]["Subject"] == "[Second Story shop] Weekly report · test"


def test_script_prints_json_and_fails_email_when_not_configured(app, week, capsys):
    args = ["--week", "2026-12-09", "--db", week["db"], "--events-dir", week["events"]]
    assert ops_report.main(args + ["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["week_start"] == "2026-12-07"
    assert ops_report.main(args + ["--email"]) == 1   # no ALERT_* settings in tests


def add_fulfilment_and_returns(week):
    """On top of the week: A (PAXI) sent Wed 9 Dec 08:00Z, delivered Sat 12 Dec 08:00Z (3.0 days, promised 9);
    B (Courier Guy, no day promise) sent Fri 11 Dec 12:00Z, still on its way; D collected Thu 3 Dec (the week
    before). A's SSC-0010 (R260) came back (changed mind) and was restocked Sun 13 Dec 10:00Z."""
    with sqlite3.connect(week["db"]) as db:
        d = db.execute("SELECT order_id FROM orders WHERE order_id NOT IN (?, ?, ?)",
                       (week["a"], week["b"], week["c"])).fetchone()[0]
        rows = [(week["a"], "paxi", "delivered", "whatsapp", 9, "2026-12-09T08:00:00Z", "2026-12-12T08:00:00Z"),
                (week["b"], "courier_guy", "dispatched", "phone", None, "2026-12-11T12:00:00Z", None),
                (d, "woodstock", "delivered", "collection", None, "2026-12-03T09:00:00Z", "2026-12-03T09:00:00Z")]
        for oid, deliv, status, arranged, promised, sent, done in rows:
            db.execute("INSERT INTO fulfilments (order_id, delivery_id, status, address_arranged, promised_days, "
                       "dispatched_at, dispatched_by, delivered_at, updated_at) VALUES (?,?,?,?,?,?, 'staff-a', ?, ?)",
                       (oid, deliv, status, arranged, promised, sent, done, sent))
        db.execute("INSERT INTO returns (order_id, item_id, reason, status, requested_by, requested_at, received_by, "
                   "received_at, decided_by, decided_at, updated_at) VALUES (?, 'SSC-0010', 'changed_mind', 'restocked', "
                   "'staff-a', '2026-12-12T09:00:00Z', 'staff-a', '2026-12-12T15:00:00Z', 'staff-b', "
                   "'2026-12-13T10:00:00Z', '2026-12-13T10:00:00Z')", (week["a"],))
        db.execute("DELETE FROM reservations WHERE item_id = 'SSC-0010'")  # what restocking does


def test_fulfilment_and_returns(app, week):
    add_fulfilment_and_returns(week)
    r = build(app, week)
    fu, rt = r["fulfilment"], r["returns"]
    assert (fu["dispatched_in_week"], fu["collected_in_week"]) == (2, 0)
    assert fu["median_days_to_dispatch"] == 0.95                      # 0.9 days (A) and 1.0 day (B)
    assert (fu["awaiting_dispatch_now"], fu["oldest_waiting_days"], fu["on_the_way_now"]) == (0, None, 1)
    c = {x["id"]: x for x in fu["couriers"]}
    assert (c["paxi"]["sent"], c["paxi"]["delivered"], c["paxi"]["median_days"]) == (1, 1, 3.0)
    assert (c["paxi"]["on_time"], c["paxi"]["with_promise"]) == (1, 1)
    assert (c["courier_guy"]["sent"], c["courier_guy"]["delivered"], c["courier_guy"]["with_promise"]) == (1, 0, 0)
    assert "woodstock" not in c
    assert rt == {"opened_in_week": 1, "return_rate": round(1 / 3, 4), "reasons": {"changed_mind": 1},
                  "restocked_in_week": 1, "restocked_value_zar": 260, "written_off_in_week": 0,
                  "written_off_value_zar": 0, "awaiting_arrival_now": 0, "awaiting_decision_now": 0}
    s = r["stock"]
    assert (s["sold_in_week"], s["on_offer_at_week_start"]) == (3, 11)  # the sale still happened this week
    assert s["on_offer_now"] == 8                                      # but the kettle is back on offer
    assert not any("not sent after 2 days" in a for a in r["actions"])
    text = reporting.as_text(r)
    assert "FULFILMENT AND RETURNS" in text and "on time 1 of 1 (7-9 days)" in text and "restocked 1 (R260" in text


def test_unsent_paid_orders_are_flagged(app, week):
    r = build(app, week)                    # nothing recorded as sent: A, B and D are all waiting
    assert r["fulfilment"]["awaiting_dispatch_now"] == 3
    assert any("3 paid order(s) not sent after 2 days" in a for a in r["actions"])


def test_older_database_without_the_new_tables_still_reports(app, week):
    with sqlite3.connect(week["db"]) as db:
        db.execute("DROP TABLE returns")    # a scratch copy of the week, as a database from before step 3
        db.execute("DROP TABLE fulfilments")
    r = build(app, week)
    assert r["returns"]["opened_in_week"] == 0 and r["fulfilment"]["dispatched_in_week"] == 0


def test_staff_page_shows_fulfilment_and_returns(client, week):
    add_fulfilment_and_returns(week)
    page = client.get("/ops/report?week=2026-12-09").get_data(as_text=True)
    assert "Fulfilment · sent and delivered" in page and "1 of 1" in page and "changed mind 1" in page
