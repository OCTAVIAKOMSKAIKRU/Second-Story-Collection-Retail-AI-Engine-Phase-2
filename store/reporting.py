"""The weekly operations report: sales, stock, delivery, payments and the shopper funnel for one week.

Every number comes from data the shop already keeps, and the report never writes to it:
  - the catalogue (data/catalog.json): intake date, grade, category, list price;
  - the orders database, opened READ-ONLY: orders, items, payments, refunds, fulfilments, returns;
  - the event log (data/events): visits, cart, checkout and the assistant's questions.

Definitions (standard S10: one meaning per metric, written down):
  week              Monday 00:00 to the next Monday 00:00, South African time (SAST, UTC+2)
  sale              an order whose payment the provider confirmed in the week (payment.updated_at
                    when it became 'paid'); placing an order is not a sale
  item sales        the sold items' prices; delivery fees are counted separately
  refunds           refunds marked complete in the week (money out); requested ones aren't counted
  net takings       item sales + delivery fees - refunds
  sell-through      items sold in the week / items on offer at the start of the week
  days to sell      intake date to payment confirmation, in whole days
  on offer          in the catalogue as available, and not sold or reserved
  conversion        sessions with an order / sessions, from the event log
  days to dispatch  payment confirmation to dispatch, for orders sent in the week (collections excluded)
  delivery time     dispatch to delivered, for orders delivered in the week; "on time" means within the
                    upper end of the option's ETA at dispatch ("7-9 days" -> 9). Options without a day
                    count (door to door, collection) have no promise and aren't counted as on time or late
  return rate       returns opened in the week / items sold in the week (a weekly ratio, not a cohort)
  restocked         a returned piece put back on sale; it counts as on offer again from that moment
Nothing here contains a customer's name, email or phone number.
"""
import glob
import json
import os
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from statistics import median

from store.events import SCHEMA_VERSION

SAST = timezone(timedelta(hours=2), "SAST")
AGE_BANDS = ((0, 30, "0–30 days"), (31, 60, "31–60 days"), (61, 90, "61–90 days"), (91, None, "Over 90 days"))
MARKDOWN_AFTER_DAYS = 60       # unsold this long: worth a price review
PAYMENT_SUCCESS_FLOOR = 0.80   # below this, the report flags payment success
HANDOFF_CEILING = 0.30         # same limit as the events report's monitor
MIN_QUESTIONS = 20             # a share needs this many questions to mean anything


def week_bounds(day=None):
    """(start, end) in UTC for the SAST week holding `day` (a date); default: the last complete week."""
    if day is None:
        day = datetime.now(SAST).date() - timedelta(days=7)
    monday = day - timedelta(days=day.weekday())
    start = datetime.combine(monday, time(0), SAST)
    return start.astimezone(timezone.utc), (start + timedelta(days=7)).astimezone(timezone.utc)


def _ts(text):
    """Parse the shop's stored timestamps ('...Z' or '+00:00') to aware UTC datetimes."""
    return datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(timezone.utc)


def _connect_read_only(db_path):
    return sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)


def _read_db(db_path):
    empty = {"orders": [], "items": [], "payments": [], "refunds": [], "reservations": set(),
             "fulfilments": [], "returns": []}
    if not db_path or not os.path.exists(db_path):
        return empty
    with closing(_connect_read_only(db_path)) as db:
        db.row_factory = sqlite3.Row
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        out = dict(empty)
        out["orders"] = [dict(r) for r in db.execute(
            "SELECT order_id, created_at, status, delivery_id, delivery_fee, subtotal, total FROM orders")]
        out["items"] = [dict(r) for r in db.execute("SELECT order_id, item_id, price_zar FROM order_items")]
        out["payments"] = [dict(r) for r in db.execute(
            "SELECT payment_id, order_id, provider, amount_cents, status, created_at, updated_at FROM payments")]
        if "refunds" in tables:
            out["refunds"] = [dict(r) for r in db.execute(
                "SELECT refund_id, order_id, amount_cents, status, updated_at FROM refunds")]
        out["reservations"] = {r[0] for r in db.execute("SELECT item_id FROM reservations")}
        if "fulfilments" in tables:  # tables added in step 3; an older database simply has none yet
            out["fulfilments"] = [dict(r) for r in db.execute(
                "SELECT order_id, delivery_id, status, address_arranged, promised_days, dispatched_at, delivered_at "
                "FROM fulfilments")]
        if "returns" in tables:
            out["returns"] = [dict(r) for r in db.execute(
                "SELECT return_id, order_id, item_id, reason, status, requested_at, received_at, decided_at "
                "FROM returns")]
    return out


def _read_events(events_dir, start, end):
    """Valid, de-duplicated events in [start, end). Bad lines are counted, not used (the events
    report is where they are investigated)."""
    seen, events, skipped = set(), [], 0
    first, last = start.date() - timedelta(days=1), end.date() + timedelta(days=1)
    for path in sorted(glob.glob(os.path.join(events_dir or "", "events-*.jsonl"))):
        try:
            day = date.fromisoformat(os.path.basename(path)[7:17])
        except ValueError:
            continue
        if not first <= day <= last:
            continue
        with open(path, encoding="utf-8") as f:
            for raw in f:
                if not raw.strip():
                    continue
                try:
                    e = json.loads(raw)
                    ts = _ts(e["ts"])
                except (ValueError, KeyError, TypeError):
                    skipped += 1
                    continue
                if e.get("schema") != SCHEMA_VERSION or e.get("event_id") in seen:
                    skipped += 1
                    continue
                seen.add(e["event_id"])
                if start <= ts < end:
                    events.append(e)
    return events, skipped


def _sales(db, start, end):
    """Orders whose payment was confirmed in [start, end), with when."""
    paid_at = {}
    for p in db["payments"]:
        if p["status"] == "paid":
            paid_at[p["order_id"]] = _ts(p["updated_at"])
    return {oid: t for oid, t in paid_at.items() if start <= t < end}, paid_at


def _share(n, d):
    return round(n / d, 4) if d else None


def _money(db, start, end):
    in_week, _ = _sales(db, start, end)
    orders = {o["order_id"]: o for o in db["orders"]}
    sold = [orders[oid] for oid in in_week if oid in orders]
    item_sales = sum(o["subtotal"] for o in sold)
    fees = sum(o["delivery_fee"] for o in sold)
    refunds = [r for r in db["refunds"] if r["status"] == "complete" and start <= _ts(r["updated_at"]) < end]
    refunded = round(sum(r["amount_cents"] for r in refunds) / 100, 2)
    placed = [o for o in db["orders"] if start <= _ts(o["created_at"]) < end]
    return {
        "orders_paid": len(sold), "item_sales_zar": item_sales, "delivery_fees_zar": fees,
        "refunds_zar": refunded, "refund_count": len(refunds),
        "net_takings_zar": round(item_sales + fees - refunded, 2),
        "average_order_zar": round((item_sales + fees) / len(sold), 2) if sold else None,
        "orders_placed": len(placed),
        "still_awaiting_payment": sum(1 for o in placed if o["status"] == "awaiting_payment"),
    }, sold


def build(store, db_path, events_dir, start, end, now=None):
    """The report for [start, end) as a plain dict (JSON-safe), with a previous-week comparison."""
    now = now or datetime.now(timezone.utc)
    db = _read_db(db_path)
    money, sold_orders = _money(db, start, end)
    prev_money, _ = _money(db, start - timedelta(days=7), start)

    # ---- stock --------------------------------------------------------------------------------
    _, paid_at = _sales(db, datetime.min.replace(tzinfo=timezone.utc), datetime.max.replace(tzinfo=timezone.utc))
    item_sold_at = {}
    for line in db["items"]:
        if line["order_id"] in paid_at:  # a restocked piece can sell again: keep its latest sale
            t = paid_at[line["order_id"]]
            item_sold_at[line["item_id"]] = max(t, item_sold_at.get(line["item_id"], t))
    sold_in_week = {i: t for i, t in item_sold_at.items() if start <= t < end}
    restocked_at = {}
    for r in db["returns"]:
        if r["status"] == "restocked" and r["decided_at"]:
            t = _ts(r["decided_at"])
            restocked_at[r["item_id"]] = max(t, restocked_at.get(r["item_id"], t))

    def sold_and_kept(item_id, at):
        """Sold before `at` and not put back on sale since that sale."""
        sold = item_sold_at.get(item_id)
        if sold is None or sold >= at:
            return False
        back = restocked_at.get(item_id)
        return not (back and sold < back <= at)

    def intake(item):
        return datetime.combine(date.fromisoformat(item["intake_date"]), time(0), SAST).astimezone(timezone.utc)

    on_offer_at_start = [i for i in store.items.values()
                         if intake(i) < start and i["status"] == "available"
                         and not sold_and_kept(i["id"], start)]
    unsold_now = [i for i in store.items.values() if i["status"] == "available" and not sold_and_kept(i["id"], now)]
    on_offer_now = [i for i in unsold_now if i["id"] not in db["reservations"]]
    reserved_now = [i for i in unsold_now if i["id"] in db["reservations"]]

    def days_between(item, t):
        return max(0, (t - intake(item)).days)

    days_to_sell_week = [days_between(store.items[i], t) for i, t in sold_in_week.items() if i in store.items]
    days_to_sell_all = [days_between(store.items[i], t) for i, t in item_sold_at.items() if i in store.items]
    ages = {i["id"]: days_between(i, now) for i in on_offer_now}  # current stock, aged as of today
    bands = []
    for low, high, label in AGE_BANDS:
        ids = [k for k, a in ages.items() if a >= low and (high is None or a <= high)]
        bands.append({"band": label, "items": len(ids), "list_value_zar": sum(store.items[k]["price_zar"] for k in ids)})
    review = sorted(({"id": k, "title": store.items[k]["title"], "grade": store.items[k]["grade"],
                      "price_zar": store.items[k]["price_zar"], "days": a}
                     for k, a in ages.items() if a > MARKDOWN_AFTER_DAYS), key=lambda r: -r["days"])

    by_grade = {}
    for grade in sorted(store.grades):
        sold_all = [days_between(store.items[i], t) for i, t in item_sold_at.items()
                    if i in store.items and store.items[i]["grade"] == grade]
        by_grade[grade] = {
            "label": store.grades[grade]["label"],
            "sold_in_week": sum(1 for i in sold_in_week if store.items.get(i, {}).get("grade") == grade),
            "on_offer": sum(1 for i in on_offer_now if i["grade"] == grade),
            "median_days_to_sell": median(sold_all) if sold_all else None,
        }
    by_category = {}
    lines_in_week = [line for line in db["items"] if line["order_id"] in {o["order_id"] for o in sold_orders}]
    for cat in store.categories():
        lines = [line for line in lines_in_week if store.items.get(line["item_id"], {}).get("category") == cat]
        by_category[cat] = {"sold_in_week": len(lines), "item_sales_zar": sum(line["price_zar"] for line in lines),
                            "on_offer": sum(1 for i in on_offer_now if i["category"] == cat)}

    stock = {
        "catalogue_items": len(store.items), "on_offer_now": len(on_offer_now), "reserved_now": len(reserved_now),
        "sold_all_time": len(item_sold_at), "on_offer_at_week_start": len(on_offer_at_start),
        "sold_in_week": len(sold_in_week), "sell_through": _share(len(sold_in_week), len(on_offer_at_start)),
        "median_days_to_sell_week": median(days_to_sell_week) if days_to_sell_week else None,
        "median_days_to_sell_all_time": median(days_to_sell_all) if days_to_sell_all else None,
        "on_offer_value_zar": sum(i["price_zar"] for i in on_offer_now),
        "age_bands": bands, "price_review": review, "by_grade": by_grade, "by_category": by_category,
    }

    # ---- delivery and payments ----------------------------------------------------------------
    delivery = []
    mix = Counter(o["delivery_id"] for o in sold_orders)
    for d_id, d in store.delivery.items():
        if d_id not in store.delivery_offered and not mix.get(d_id):
            continue  # a retired option shows only in weeks that still have its orders
        delivery.append({"id": d_id, "label": d["label"], "orders": mix.get(d_id, 0),
                         "fees_zar": sum(o["delivery_fee"] for o in sold_orders if o["delivery_id"] == d_id),
                         "share": _share(mix.get(d_id, 0), len(sold_orders))})
    attempts = defaultdict(Counter)
    for p in db["payments"]:
        if start <= _ts(p["created_at"]) < end:
            attempts[p["provider"]][p["status"]] += 1
    payments = [{"provider": prov, "started": sum(c.values()), "paid": c["paid"], "failed": c["failed"],
                 "pending": c["pending"], "success_rate": _share(c["paid"], c["paid"] + c["failed"])}
                for prov, c in sorted(attempts.items())]

    # ---- fulfilment and returns ---------------------------------------------------------------
    def in_week(text):
        return bool(text) and start <= _ts(text) < end

    def days(a, b):
        return round((_ts(b) - _ts(a)).total_seconds() / 86400, 1)

    shipped = [f for f in db["fulfilments"] if f["address_arranged"] != "collection" and in_week(f["dispatched_at"])]
    to_dispatch = [days(paid_at[f["order_id"]].isoformat(), f["dispatched_at"]) for f in shipped
                   if f["order_id"] in paid_at]
    couriers = []
    for d_id, d in store.delivery.items():
        if d_id == "woodstock":
            continue
        done = [f for f in db["fulfilments"] if f["delivery_id"] == d_id and f["status"] == "delivered"
                and in_week(f["delivered_at"])]
        took = [days(f["dispatched_at"], f["delivered_at"]) for f in done]
        promised = [(t, f["promised_days"]) for t, f in zip(took, done) if f["promised_days"]]
        couriers.append({"id": d_id, "label": d["label"], "eta": d.get("eta"),
                         "sent": sum(1 for f in shipped if f["delivery_id"] == d_id),
                         "delivered": len(done), "median_days": median(took) if took else None,
                         "on_time": sum(1 for t, p in promised if t <= p), "with_promise": len(promised),
                         "failed": sum(1 for f in db["fulfilments"] if f["delivery_id"] == d_id
                                       and f["status"] == "failed")})
    refunded_in_full = defaultdict(int)
    for r in db["refunds"]:
        if r["status"] == "complete":
            refunded_in_full[r["order_id"]] += r["amount_cents"]
    paid_cents = {p["order_id"]: p["amount_cents"] for p in db["payments"] if p["status"] == "paid"}
    sent_ids = {f["order_id"] for f in db["fulfilments"]}
    waiting = sorted(((oid, t) for oid, t in paid_at.items() if t <= now and oid not in sent_ids
                      and refunded_in_full[oid] < paid_cents.get(oid, 0)), key=lambda x: x[1])
    fulfilment = {
        "dispatched_in_week": len(shipped),
        "collected_in_week": sum(1 for f in db["fulfilments"] if f["address_arranged"] == "collection"
                                 and in_week(f["delivered_at"])),
        "median_days_to_dispatch": median(to_dispatch) if to_dispatch else None,
        "couriers": couriers,
        "awaiting_dispatch_now": len(waiting),
        "oldest_waiting_days": round((now - waiting[0][1]).total_seconds() / 86400, 1) if waiting else None,
        "on_the_way_now": sum(1 for f in db["fulfilments"] if f["status"] == "dispatched"),
    }

    price = {i: store.items[i]["price_zar"] for i in store.items}
    opened = [r for r in db["returns"] if in_week(r["requested_at"]) and r["status"] != "rejected"]
    decided = [r for r in db["returns"] if in_week(r["decided_at"]) and r["status"] in ("restocked", "written_off")]
    restocked = [r for r in decided if r["status"] == "restocked"]
    written_off = [r for r in decided if r["status"] == "written_off"]
    returns = {
        "opened_in_week": len(opened), "return_rate": _share(len(opened), len(sold_in_week)),
        "reasons": dict(Counter(r["reason"] for r in opened).most_common()),
        "restocked_in_week": len(restocked), "restocked_value_zar": sum(price.get(r["item_id"], 0) for r in restocked),
        "written_off_in_week": len(written_off),
        "written_off_value_zar": sum(price.get(r["item_id"], 0) for r in written_off),
        "awaiting_arrival_now": sum(1 for r in db["returns"] if r["status"] == "requested"),
        "awaiting_decision_now": sum(1 for r in db["returns"] if r["status"] == "received"),
    }

    # ---- shoppers -----------------------------------------------------------------------------
    events, skipped = _read_events(events_dir, start, end)
    sessions = defaultdict(set)
    for e in events:
        if e.get("session_id"):
            sessions[e["session_id"]].add(e["event_type"])
    questions = [e for e in events if e["event_type"] == "chat_question"]
    handoffs = [q for q in questions if q.get("handoff")]
    n_sessions = len(sessions)
    ordered = sum(1 for t in sessions.values() if "order_placed" in t)
    funnel = {
        "sessions": n_sessions,
        "viewed_a_product": sum(1 for t in sessions.values() if "product_view" in t),
        "added_to_cart": sum(1 for t in sessions.values() if "add_to_cart" in t),
        "started_checkout": sum(1 for t in sessions.values() if "checkout_started" in t),
        "placed_an_order": ordered,
        "conversion": _share(ordered, n_sessions),
        "abandoned_checkouts": sum(1 for t in sessions.values() if "checkout_started" in t and "order_placed" not in t),
        "questions": len(questions), "handoff_share": _share(len(handoffs), len(questions)),
        "top_unanswered": [{"query": q, "count": c} for q, c in
                           Counter(h.get("query", "") for h in handoffs if h.get("query")).most_common(5)],
        "events_skipped": skipped,
    }

    # ---- what to act on: a few plain sentences, only for what the numbers show ----------------
    actions = []
    if review:
        actions.append(f"{len(review)} item(s) have been on offer over {MARKDOWN_AFTER_DAYS} days "
                       f"(oldest: {review[0]['title']}, {review[0]['days']} days). Consider a price review.")
    if reserved_now:
        actions.append(f"{len(reserved_now)} item(s) are reserved by unpaid orders and can't be bought by anyone else.")
    for p in payments:
        if p["success_rate"] is not None and p["paid"] + p["failed"] >= 5 and p["success_rate"] < PAYMENT_SUCCESS_FLOOR:
            actions.append(f"{p['provider']} payments succeeded {p['success_rate']:.0%} of the time "
                           f"({p['paid']} of {p['paid'] + p['failed']}).")
    if len(questions) >= MIN_QUESTIONS and (funnel["handoff_share"] or 0) > HANDOFF_CEILING:
        actions.append(f"The assistant handed off {funnel['handoff_share']:.0%} of {len(questions)} questions: "
                       "the top unanswered ones may need a store fact.")
    late = [oid for oid, t in waiting if (now - t) > timedelta(days=2)]
    if late:
        actions.append(f"{len(late)} paid order(s) not sent after 2 days (oldest {fulfilment['oldest_waiting_days']} "
                       "days): python scripts/fulfil.py todo.")
    if returns["awaiting_decision_now"]:
        actions.append(f"{returns['awaiting_decision_now']} returned piece(s) are back with you and need a decision: "
                       "restock or write off (python scripts/returns.py list --open).")
    for c in couriers:
        if c["with_promise"] >= 3 and c["on_time"] / c["with_promise"] < 0.8:
            actions.append(f"{c['label']} delivered {c['on_time']} of {c['with_promise']} on time ({c['eta']}).")
    if funnel["abandoned_checkouts"]:
        actions.append(f"{funnel['abandoned_checkouts']} session(s) started checkout without ordering.")
    if money["refund_count"]:
        actions.append(f"{money['refund_count']} refund(s) completed (R{money['refunds_zar']:,.2f}): check the reasons "
                       "with python scripts/refund.py list.")

    def change(now_value, before):
        if now_value is None or before is None:
            return None
        return round(now_value - before, 2)

    return {
        "report": "weekly-ops-v1", "synthetic_catalogue": store.synthetic,
        "week_start": start.astimezone(SAST).date().isoformat(),
        "week_end": (end.astimezone(SAST) - timedelta(days=1)).date().isoformat(),
        "complete": end <= now, "generated_at": now.isoformat(timespec="seconds"),
        "money": money, "previous_week": prev_money,
        "change": {k: change(money[k], prev_money[k]) for k in
                   ("net_takings_zar", "orders_paid", "item_sales_zar", "average_order_zar")},
        "stock": stock, "delivery": delivery, "payments": payments, "funnel": funnel, "actions": actions,
        "fulfilment": fulfilment, "returns": returns,
    }


def zar(value):
    return "–" if value is None else (f"R{value:,.0f}" if float(value).is_integer() else f"R{value:,.2f}")


def pct(value):
    return "–" if value is None else f"{value:.0%}"


def as_text(r):
    """Plain-text version for email and the terminal. Shopper questions are left out of email."""
    m, s, f = r["money"], r["stock"], r["funnel"]

    def delta(key, fmt):
        d = r["change"][key]
        return "" if d is None or d == 0 else f" ({'+' if d > 0 else '−'}{fmt(abs(d))} on the week before)"

    lines = [f"Second Story Collective · week of {r['week_start']} to {r['week_end']} (SAST)"]
    if not r["complete"]:
        lines.append("This week isn't over yet: numbers are so far.")
    if r["synthetic_catalogue"]:
        lines.append("Sample data: the catalogue is synthetic, so these numbers describe the demo, not real trade.")
    lines += ["", "SALES",
              f"  Net takings      {zar(m['net_takings_zar'])}{delta('net_takings_zar', zar)}",
              f"  Item sales       {zar(m['item_sales_zar'])}  ·  delivery fees {zar(m['delivery_fees_zar'])}"
              f"  ·  refunds {zar(m['refunds_zar'])} ({m['refund_count']})",
              f"  Paid orders      {m['orders_paid']}{delta('orders_paid', lambda v: f'{v:g}')}"
              f"  ·  average {zar(m['average_order_zar'])}",
              f"  Orders placed    {m['orders_placed']}  ·  still awaiting payment {m['still_awaiting_payment']}",
              "", "STOCK",
              f"  Sold this week   {s['sold_in_week']} of {s['on_offer_at_week_start']} on offer at the start "
              f"(sell-through {pct(s['sell_through'])})",
              f"  Days to sell     median {s['median_days_to_sell_week'] if s['median_days_to_sell_week'] is not None else '–'} this week, "
              f"{s['median_days_to_sell_all_time'] if s['median_days_to_sell_all_time'] is not None else '–'} all time",
              f"  On offer now     {s['on_offer_now']} items, {zar(s['on_offer_value_zar'])} at list price"
              f"  ·  reserved {s['reserved_now']}",
              "  By age           " + "  ·  ".join(f"{b['band']}: {b['items']}" for b in s["age_bands"]),
              "  By grade         " + "  ·  ".join(
                  f"{g} ({v['label']}): sold {v['sold_in_week']}, on offer {v['on_offer']}, median "
                  f"{v['median_days_to_sell'] if v['median_days_to_sell'] is not None else '–'} days"
                  for g, v in s["by_grade"].items()),
              "  By category      " + "  ·  ".join(
                  f"{c}: sold {v['sold_in_week']} ({zar(v['item_sales_zar'])}), on offer {v['on_offer']}"
                  for c, v in s["by_category"].items()),
              "", "DELIVERY (paid orders)"]
    lines += [f"  {d['label']:<22} {d['orders']} ({pct(d['share'])})  fees {zar(d['fees_zar'])}" for d in r["delivery"]]
    fu, rt = r["fulfilment"], r["returns"]

    def num(v):
        return "–" if v is None else f"{v:g}"
    lines += ["", "FULFILMENT AND RETURNS",
              f"  Sent this week   {fu['dispatched_in_week']}  ·  collected {fu['collected_in_week']}"
              f"  ·  median {num(fu['median_days_to_dispatch'])} days from payment to dispatch",
              f"  Waiting now      {fu['awaiting_dispatch_now']} paid, not sent"
              + (f" (oldest {num(fu['oldest_waiting_days'])} days)" if fu["awaiting_dispatch_now"] else "")
              + f"  ·  on the way {fu['on_the_way_now']}"]
    lines += [f"  {c['label']:<22} sent {c['sent']}, delivered {c['delivered']}, median {num(c['median_days'])} days"
              + (f", on time {c['on_time']} of {c['with_promise']} ({c['eta']})" if c["with_promise"] else "")
              + (f", failed {c['failed']}" if c["failed"] else "") for c in fu["couriers"]]
    lines += [f"  Returns          {rt['opened_in_week']} opened (rate {pct(rt['return_rate'])})"
              + (": " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in rt["reasons"].items()) if rt["reasons"] else ""),
              f"  Decided          restocked {rt['restocked_in_week']} ({zar(rt['restocked_value_zar'])})"
              f"  ·  written off {rt['written_off_in_week']} ({zar(rt['written_off_value_zar'])})"
              f"  ·  open: {rt['awaiting_arrival_now']} not back yet, {rt['awaiting_decision_now']} to decide"]
    lines += ["", "PAYMENTS (attempts started this week)"]
    lines += [f"  {p['provider']:<8} started {p['started']}, paid {p['paid']}, failed {p['failed']}, pending {p['pending']}"
              f"  ·  success {pct(p['success_rate'])}" for p in r["payments"]] or ["  None"]
    lines += ["", "SHOPPERS",
              f"  Sessions {f['sessions']} → viewed a product {f['viewed_a_product']} → cart {f['added_to_cart']}"
              f" → checkout {f['started_checkout']} → ordered {f['placed_an_order']}  (conversion {pct(f['conversion'])})",
              f"  Assistant: {f['questions']} questions, handed off {pct(f['handoff_share'])}"
              f"  ·  {len(f['top_unanswered'])} distinct unanswered (see the staff page)",
              "", "WHAT TO ACT ON"]
    lines += [f"  - {a}" for a in r["actions"]] or ["  Nothing stands out this week."]
    return "\n".join(lines)
