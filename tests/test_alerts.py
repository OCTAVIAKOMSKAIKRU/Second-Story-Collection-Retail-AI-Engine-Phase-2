"""Email alerts: what is sent, what is only logged, what never leaves the shop, and who may see the page.

Nothing here reaches a mail server: the notifier's sender is a list (the `outbox` fixture).
All addresses are synthetic (example.com)."""
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app import create_app
from scripts import alerts_check
from store.alerts import RULES, AlertConfig, Notifier, SendError, mask
from store.events import SCHEMA_VERSION

REMOTE = {"REMOTE_ADDR": "203.0.113.9"}  # TEST-NET-3: a documentation address


def read_log(notifier):
    with open(notifier.log_path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


# ---- configuration ----------------------------------------------------------------------------

def test_config_from_env_and_status_never_shows_the_password():
    cfg = AlertConfig.from_env({"ALERT_TO": "a@example.com; b@example.com, not-an-address",
                                "ALERT_SMTP_USER": "alerts@example.com", "ALERT_SMTP_PASSWORD": "abcd efgh ijkl mnop"})
    assert cfg.valid_to == ["a@example.com", "b@example.com"] and cfg.invalid_to == ["not-an-address"]
    assert (cfg.host, cfg.port, cfg.ready) == ("smtp.gmail.com", 587, True)
    status = cfg.status()
    assert "abcd" not in json.dumps(status) and status["password_set"] is True
    assert status["recipients"] == ["a•••@example.com", "b•••@example.com"]


def test_not_ready_without_an_app_password():
    assert AlertConfig.from_env({"ALERT_TO": "a@example.com", "ALERT_SMTP_USER": "s@example.com"}).ready is False
    assert AlertConfig.from_env({}).status()["sender"] is None
    assert mask("thabang@example.com") == "th•••@example.com"


def test_every_rule_says_what_to_do():
    for rule in RULES.values():
        assert rule.severity in ("urgent", "digest") and rule.action.strip()


# ---- notifier ---------------------------------------------------------------------------------

def test_urgent_alert_emails_once_then_cooldown(notifier, outbox):
    first = notifier.raise_alert("webhook_rejected", detail={"provider": "ozow"})
    second = notifier.raise_alert("webhook_rejected", detail={"provider": "ozow"})
    assert (first["outcome"], second["outcome"]) == ("sent", "cooldown")
    assert len(outbox) == 1
    msg = outbox[0]
    assert msg["Subject"].startswith("[Second Story shop] URGENT") and msg["To"] == "ops-a@example.com, ops-b@example.com"
    assert "What to do:" in msg.get_content()
    assert [r["outcome"] for r in read_log(notifier)] == ["sent", "cooldown"]  # both kept on disk


def test_digest_rules_are_logged_not_emailed(notifier, outbox):
    r = notifier.raise_alert("stale_pending_payments", "2 payments", {"order_ids": ["SS-1"]})
    assert r["outcome"] == "recorded" and outbox == []


def test_not_configured_logs_and_sends_nothing(tmp_path):
    sent = []
    n = Notifier(AlertConfig(), str(tmp_path / "a"), sender=sent.append, synchronous=True)
    assert n.raise_alert("payment_conflict")["outcome"] == "not_configured"
    assert n.send_test()["outcome"] == "not_configured"
    assert sent == []


@pytest.mark.parametrize("error, outcome", [(SendError("login_refused"), "login_refused"),
                                            (RuntimeError("boom"), "smtp_error")])
def test_send_failures_never_raise(tmp_path, error, outcome):
    def failing(_):
        raise error
    cfg = AlertConfig(to=["a@example.com"], user="s@example.com", password="x")
    n = Notifier(cfg, str(tmp_path / "a"), sender=failing, synchronous=True)
    assert n.raise_alert("ci_failed")["outcome"] == outcome
    assert n.send_test()["outcome"] == outcome


def test_personal_data_is_scrubbed_before_logging_or_sending(notifier, outbox):
    notifier.raise_alert("payment_conflict", "shopper jane@example.org called 082 123 4567",
                         {"note": "jane@example.org"})
    body = outbox[0].get_content()
    logged = json.dumps(read_log(notifier))
    for text in (body, logged):
        assert "jane@example.org" not in text and "082 123 4567" not in text
        assert "[email]" in text


def test_digest_is_sent_even_when_all_clear(notifier, outbox):
    r = notifier.send_digest([])
    assert r["outcome"] == "sent" and "all clear" in outbox[0]["Subject"]
    assert "All clear" in outbox[0].get_content()


def test_digest_lists_findings_and_the_days_urgent_alerts(notifier, outbox):
    notifier.raise_alert("webhook_rejected", detail={"provider": "peach"})
    notifier.send_digest([{"rule": "unpaid_orders_holding_items", "summary": "1 unpaid order holds 2 items",
                           "detail": {"order_ids": ["SS-ABC"]}}])
    digest = outbox[-1]
    assert "2 to look at" in digest["Subject"]
    body = digest.get_content()
    assert "SS-ABC" in body and "webhook_rejected" in body and "What to do:" in body


# ---- the shop raises urgent alerts -----------------------------------------------------------

class FakeProvider:
    """A provider whose webhook signature never verifies and whose API says 'paid'."""
    name = "fakepay"
    env = {}

    def verify_webhook(self, headers, raw, url):
        return False

    def fetch_status(self, payment):
        return {"outcome": "paid", "detail": "fake", "transaction_id": "t1"}


def make_app(tmp_path, notifier):
    app = create_app(store_db=str(tmp_path / "s.db"), events_dir=str(tmp_path / "ev"), whatsapp_number="",
                     payment_providers={"fakepay": FakeProvider()}, alert_notifier=notifier)
    app.config["TESTING"] = True
    return app


def test_rejected_webhook_emails_an_urgent_alert(tmp_path, notifier, outbox):
    r = make_app(tmp_path, notifier).test_client().post("/webhooks/fakepay", data=b"{}")
    assert r.status_code == 401
    assert len(outbox) == 1 and "signature" in outbox[0]["Subject"]


def test_payment_conflict_emails_an_urgent_alert(tmp_path, notifier, outbox, customer):
    app = make_app(tmp_path, notifier)
    orders = app.config["ORDERS"]
    placed = orders.place(["SSC-0005"], "paxi", customer["name"], customer["email"], customer["phone"], True)
    orders.add_payment(placed["order_id"], "fakepay", "ref-1", 1)  # 1 cent: doesn't match the order total
    app.test_client().get(f"/pay/return/{placed['order_id']}")
    assert len(outbox) == 1 and "couldn't be applied" in outbox[0]["Subject"]
    body = outbox[0].get_content()
    assert placed["order_id"] in body
    assert customer["email"] not in body and customer["phone"] not in body and customer["name"] not in body


# ---- staff onboarding page --------------------------------------------------------------------

def test_onboarding_page_opens_locally_with_four_steps(client):
    r = client.get("/ops/alerts")
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    for step in ("Step 1 · Recipients", "Step 2 · Connect Gmail", "Step 3 · What you", "Step 4 · Send a test"):
        assert step in page
    assert "test-app-password" not in page and "op•••@example.com" in page
    assert "Ask about a piece" not in page  # no shop assistant on staff pages


def test_onboarding_shows_progress_until_a_test_arrives(client, outbox):
    assert "Step 4 of 4" in client.get("/ops/alerts").get_data(as_text=True)
    r = client.post("/ops/alerts/test")
    assert r.status_code == 303 and "test=sent" in r.headers["Location"]
    assert len(outbox) == 1 and "Test email" in outbox[0]["Subject"]
    page = client.get("/ops/alerts?test=sent").get_data(as_text=True)
    assert "4 of 4 done" in page and "Test email sent" in page


def test_unconfigured_onboarding_starts_at_step_1(tmp_path):
    n = Notifier(AlertConfig(), str(tmp_path / "a"), sender=[].append, synchronous=True)
    page = make_app(tmp_path, n).test_client().get("/ops/alerts").get_data(as_text=True)
    assert "Step 1 of 4" in page and "Finish steps 1 and 2 first" in page


def test_query_text_is_never_echoed(client):
    page = client.get("/ops/alerts?test=<script>x</script>").get_data(as_text=True)
    assert "<script>x" not in page


def test_page_is_hidden_from_other_computers_without_a_staff_key(client):
    assert client.get("/ops/alerts", environ_base=REMOTE).status_code == 404
    # A proxy on the same machine forwards public visitors from 127.0.0.1: they are not "local".
    assert client.get("/ops/alerts", headers={"X-Forwarded-For": "198.51.100.7"}).status_code == 404


def test_staff_key_signs_in_and_wrong_keys_lock_out(client, outbox, monkeypatch):
    monkeypatch.setenv("OPS_KEY", "correct-horse-battery")
    assert client.get("/ops/alerts", environ_base=REMOTE).status_code == 401
    r = client.post("/ops/login", data={"key": "correct-horse-battery"}, environ_base=REMOTE)
    assert r.status_code == 303 and "HttpOnly" in r.headers["Set-Cookie"] and "SameSite=Strict" in r.headers["Set-Cookie"]
    assert client.get("/ops/alerts", environ_base=REMOTE).status_code == 200

    other = {"REMOTE_ADDR": "198.51.100.20"}
    for _ in range(5):
        client.post("/ops/login", data={"key": "guess"}, environ_base=other)
    assert client.post("/ops/login", data={"key": "correct-horse-battery"}, environ_base=other).status_code == 429
    assert any("staff keys" in m["Subject"] for m in outbox)


def test_test_email_refuses_cross_site_posts(client, outbox):
    r = client.post("/ops/alerts/test", headers={"Origin": "https://evil.example"})
    assert r.status_code == 404 and outbox == []


# ---- scheduled checks -------------------------------------------------------------------------

def _event(**fields):
    e = {"schema": SCHEMA_VERSION, "event_id": os.urandom(8).hex(), "ts": datetime.now(timezone.utc).isoformat(),
         "event_type": "page_view", "frame": "01_Home", "session_id": "s" * 32}
    e.update(fields)
    return json.dumps(e)


def test_checks_find_old_unpaid_orders_and_personal_data(tmp_path, customer):
    app = make_app(tmp_path, Notifier(AlertConfig(), str(tmp_path / "a")))
    orders = app.config["ORDERS"]
    placed = orders.place(["SSC-0001"], "paxi", customer["name"], customer["email"], customer["phone"], True)
    old = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat(timespec="seconds").replace("+00:00", "Z")
    with sqlite3.connect(orders.db_path) as db:
        db.execute("UPDATE orders SET created_at = ? WHERE order_id = ?", (old, placed["order_id"]))

    events_dir = tmp_path / "ev"
    events_dir.mkdir(exist_ok=True)
    today = datetime.now(timezone.utc).date()
    (events_dir / f"events-{today}.jsonl").write_text(
        _event() + "\n" + _event(event_type="chat_question", query="mail me at jane@example.org", confidence=0.9,
                                 handoff=False) + "\n", encoding="utf-8")

    found = {f["rule"]: f for f in alerts_check.findings(orders.db_path, str(events_dir))}
    assert found["unpaid_orders_holding_items"]["detail"]["order_ids"] == [placed["order_id"]]
    assert "personal_data_in_log" in found
    assert "assistant_handoff_high" not in found  # too few questions to judge a share


def test_checks_are_all_clear_on_a_fresh_shop(tmp_path):
    assert alerts_check.findings(str(tmp_path / "none.db"), str(tmp_path / "no-events")) == []


def test_check_script_test_mode_fails_when_not_configured(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("ALERTS_DIR", str(tmp_path / "alerts"))
    assert alerts_check.main(["--test"]) == 1
    assert "NOT configured" in capsys.readouterr().out
    assert alerts_check.main(["--ci-failed", "https://github.com/o/r/actions/runs/1"]) == 0  # warns, doesn't fail
