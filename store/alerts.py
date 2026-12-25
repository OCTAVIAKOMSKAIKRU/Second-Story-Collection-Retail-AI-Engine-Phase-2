"""Alerts on security, payment risk and data problems, sent by Gmail to the team.

Every alert is written to data/alerts/alerts.jsonl first, so nothing is lost if email fails, then
emailed if alerts are configured and the same rule hasn't emailed within its cooldown. Alerts carry
rule names, counts and order ids only: never a customer's name, email address or phone number (S6),
and every text field passes store.privacy.scrub before it is stored or sent.

Settings (environment variables; the same names are used as GitHub Actions secrets):
  ALERT_TO              who receives alerts: comma-separated addresses (e.g. Thabang and Kamo)
  ALERT_SMTP_USER       the Gmail (later Google Workspace) address that sends them
  ALERT_SMTP_PASSWORD   a Google app password for that address, never the account password
  ALERT_SMTP_HOST       default smtp.gmail.com
  ALERT_SMTP_PORT       default 587 (STARTTLS); 465 uses SSL
  ALERT_FROM            optional sender address if it differs from ALERT_SMTP_USER (must be allowed by Gmail)
  ALERT_COOLDOWN_MINUTES  default 60: one email per rule per cooldown; the rest are logged only
  ALERTS_DIR            default data/alerts
"""
import json
import os
import re
import smtplib
import socket
import ssl
import threading
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr

from store.privacy import scrub

Rule = namedtuple("Rule", "category severity title action")
URGENT, DIGEST = "urgent", "digest"

# What the shop can alert on. Shown on the staff onboarding page and in every email, so the person
# reading it knows what happened and what to do first.
RULES = {
    "webhook_rejected": Rule(
        "security", URGENT, "A payment notification failed its signature check",
        "Someone may be sending fake payment notifications, or the webhook secret in the shop doesn't match the "
        "provider's dashboard. No order was marked paid by it. Compare the secret in the provider dashboard."),
    "ops_access_denied": Rule(
        "security", URGENT, "Repeated wrong staff keys on the alerts page",
        "Someone tried the staff alerts page with wrong keys and was locked out for 15 minutes. If it wasn't one of "
        "you, change OPS_KEY."),
    "payment_conflict": Rule(
        "payments", URGENT, "A confirmed payment couldn't be applied to its order",
        "The provider says it was paid, but the amount differs or the order wasn't awaiting payment. The order was "
        "not marked paid. Check it in the provider dashboard before you ship or refund."),
    "personal_data_in_log": Rule(
        "data", URGENT, "Personal data reached the event log",
        "An email address or phone number was found in the event log, which must never hold them (POPIA). Find "
        "the line, remove it, and find what wrote it."),
    "ledger_unbalanced": Rule(
        "data", URGENT, "The event log doesn't balance",
        "Lines read don't equal valid + quarantined + duplicates, so the events report can't be trusted. Run "
        "python scripts/events_report.py and look at the files it lists."),
    "orders_missing_from_db": Rule(
        "data", URGENT, "Orders in the event log are missing from the orders database",
        "A shopper may have been told their order was placed when it wasn't stored. Check the order ids against "
        "the orders database before anything else."),
    "unpaid_orders_holding_items": Rule(
        "payments", DIGEST, "Unpaid orders are holding items off sale",
        "These orders have waited 24+ hours for payment and still reserve their items, so nobody else can buy "
        "them. Contact the shopper, or cancel: python scripts/fulfil.py cancel <order> --by <name>."),
    "stale_pending_payments": Rule(
        "payments", DIGEST, "Payments still pending after 48 hours",
        "The shop stops checking a payment after 48 hours. Look each one up in the provider dashboard."),
    "assistant_handoff_high": Rule(
        "data", DIGEST, "The assistant is handing off more than usual",
        "More than 30% of questions went to the team. The top unanswered questions are in "
        "python scripts/events_report.py; a missing store fact is the usual cause."),
    "assistant_low_confidence_high": Rule(
        "data", DIGEST, "The assistant is unsure more often than usual",
        "More than 40% of answers had low confidence. Check the events report for which questions."),
    "unknown_frames": Rule(
        "data", DIGEST, "Events arrived from an unknown page",
        "Something logged events for a page the shop doesn't know. Usually a new page was added without its frame."),
    "events_quarantined": Rule(
        "data", DIGEST, "Event log lines were quarantined",
        "Some lines failed the schema gates. The events report lists the reasons."),
    "orders_not_dispatched": Rule(
        "orders", DIGEST, "Paid orders not sent after 2 days",
        "These orders were paid over 48 hours ago and nothing is recorded as sent or collected. Arrange delivery "
        "with the shopper, then record it: python scripts/fulfil.py dispatch <order> (see fulfil.py todo)."),
    "returns_need_attention": Rule(
        "orders", DIGEST, "Returns waiting on you",
        "Pieces are back with you but not yet restocked or written off, or were expected back over 7 days ago and "
        "haven't arrived. Decide with python scripts/returns.py restock|write-off <id>; chase the ones not back."),
    "ci_failed": Rule(
        "ops", URGENT, "Shop checks failed on GitHub",
        "Tests or the nightly build check failed on main. Open the run link, find the first failing step, and "
        "don't deploy until it's green."),
    "warehouse_checks_failed": Rule(
        "data", URGENT, "The retail warehouse checks found a problem",
        "Don't trust the dashboards until this is explained. FAIL: open the view of that name in ssc_retail_assertions "
        "to see the rows. NOT TESTED: a table it reads is empty. Anything else: docs/data/WAREHOUSE_CHECKS.md."),
}
TEST_RULE = "test"

_ADDRESS = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")
_lock = threading.Lock()


def now_utc():
    return datetime.now(timezone.utc)


def mask(address):
    """th•••@gmail.com: enough to recognise, not enough to copy from a screenshot."""
    local, _, domain = str(address).partition("@")
    return f"{local[:2]}•••@{domain}" if domain else "•••"


class AlertConfig:
    def __init__(self, to=(), user="", password="", host="smtp.gmail.com", port=587, sender="",
                 cooldown_minutes=60, base_url=""):
        self.to = [a for a in to if a]
        self.user, self.password, self.host, self.port = user, password, host, int(port)
        self.sender = sender or user
        self.cooldown = timedelta(minutes=max(0, int(cooldown_minutes)))
        self.base_url = base_url.rstrip("/")

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        try:
            port = int(env.get("ALERT_SMTP_PORT") or 587)
        except ValueError:
            port = 587
        try:
            cooldown = int(env.get("ALERT_COOLDOWN_MINUTES") or 60)
        except ValueError:
            cooldown = 60
        to = [a.strip() for a in re.split(r"[,;]", env.get("ALERT_TO", "")) if a.strip()]
        return cls(to=to, user=(env.get("ALERT_SMTP_USER") or "").strip(), password=env.get("ALERT_SMTP_PASSWORD") or "",
                   host=(env.get("ALERT_SMTP_HOST") or "smtp.gmail.com").strip(), port=port,
                   sender=(env.get("ALERT_FROM") or "").strip(), cooldown_minutes=cooldown,
                   base_url=env.get("PUBLIC_BASE_URL") or "")

    @property
    def valid_to(self):
        return [a for a in self.to if _ADDRESS.match(a)]

    @property
    def invalid_to(self):
        return [a for a in self.to if not _ADDRESS.match(a)]

    @property
    def has_recipients(self):
        return bool(self.valid_to)

    @property
    def has_sender(self):
        return bool(_ADDRESS.match(self.user)) and bool(self.password)

    @property
    def ready(self):
        return self.has_recipients and self.has_sender

    def status(self):
        """For the onboarding page and the validator: what is set, never the password itself."""
        return {"recipients": [mask(a) for a in self.valid_to], "invalid_recipients": len(self.invalid_to),
                "sender": mask(self.user) if self.user else None, "password_set": bool(self.password),
                "host": self.host, "port": self.port, "ready": self.ready}


class SendError(Exception):
    """code is one of: not_configured, login_refused, recipient_refused, cannot_connect, smtp_error."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def smtp_send(config, message):
    """Send one message through Gmail's SMTP server over TLS."""
    context = ssl.create_default_context()
    try:
        if config.port == 465:
            with smtplib.SMTP_SSL(config.host, config.port, timeout=15, context=context) as s:
                s.login(config.user, config.password)
                s.send_message(message)
        else:
            with smtplib.SMTP(config.host, config.port, timeout=15) as s:
                s.starttls(context=context)
                s.login(config.user, config.password)
                s.send_message(message)
    except smtplib.SMTPAuthenticationError:
        raise SendError("login_refused") from None
    except smtplib.SMTPRecipientsRefused:
        raise SendError("recipient_refused") from None
    except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected, socket.timeout, OSError):
        raise SendError("cannot_connect") from None
    except smtplib.SMTPException:
        raise SendError("smtp_error") from None


def _clean(detail):
    out = {}
    for k, v in (detail or {}).items():
        if isinstance(v, (list, tuple)):
            out[str(k)] = [scrub(x) for x in v][:20]
        elif isinstance(v, (int, float, bool)) or v is None:
            out[str(k)] = v
        else:
            out[str(k)] = scrub(v)
    return out


class Notifier:
    """Records alerts and emails them. Sending never raises into the shop."""

    def __init__(self, config, directory, sender=None, synchronous=False):
        self.config = config
        self.directory = directory
        self.send = sender or (lambda message: smtp_send(self.config, message))
        self.synchronous = synchronous
        self.log_path = os.path.join(directory, "alerts.jsonl")
        self.state_path = os.path.join(directory, "state.json")

    # ---- storage --------------------------------------------------------------------------

    def _append(self, record):
        os.makedirs(self.directory, exist_ok=True)
        with _lock, open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")

    def _state(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _claim(self, rule, now):
        """True if this rule may email now; marks it sent. Cooldown is per rule."""
        with _lock:
            state = self._state()
            last = state.get(rule)
            if last and self.config.cooldown and now - datetime.fromisoformat(last) < self.config.cooldown:
                return False
            state[rule] = now.isoformat(timespec="seconds")
            os.makedirs(self.directory, exist_ok=True)
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f)
            os.replace(tmp, self.state_path)
            return True

    def recent(self, limit=20, since=None):
        try:
            with open(self.log_path, encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return []
        out = []
        for raw in reversed(lines):
            try:
                r = json.loads(raw)
            except ValueError:
                continue
            if since and r.get("ts", "") < since.isoformat(timespec="seconds"):
                break
            out.append(r)
            if len(out) >= limit:
                break
        return out

    def last_test(self):
        return next((r for r in self.recent(200) if r.get("rule") == TEST_RULE), None)

    # ---- email ----------------------------------------------------------------------------

    def _message(self, subject, body):
        m = EmailMessage()
        m["Subject"] = f"[Second Story shop] {subject}"
        m["From"] = formataddr(("Second Story alerts", self.config.sender))
        m["To"] = ", ".join(self.config.valid_to)
        m.set_content(body + "\n\n--\nSent by the Second Story Collective shop. Alerts carry rule names, counts and "
                      "order ids only, never customer contact details.\n"
                      + (f"Alert settings: {self.config.base_url}/ops/alerts\n" if self.config.base_url else ""))
        return m

    def _deliver(self, record, subject, body):
        """Send and complete the record; never raises."""
        try:
            if not self.config.ready:
                raise SendError("not_configured")
            self.send(self._message(subject, body))
            record.update(emailed=True, outcome="sent")
        except SendError as e:
            record.update(emailed=False, outcome=e.code)
        except Exception:  # an unexpected sender failure must not break the shop
            record.update(emailed=False, outcome="smtp_error")
        self._append(record)
        return record

    @staticmethod
    def _body(rule_id, summary, detail):
        rule = RULES[rule_id]
        lines = [summary, "", f"What to do: {rule.action}", ""]
        lines += [f"{k}: {', '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in detail.items()]
        lines += ["", f"Rule: {rule_id} ({rule.category}, {rule.severity})"]
        return "\n".join(lines)

    # ---- public ---------------------------------------------------------------------------

    def raise_alert(self, rule_id, summary=None, detail=None, source="app"):
        """Record an alert and, for urgent rules outside their cooldown, email it.

        In the shop (synchronous=False) the email goes out on a background thread so a webhook or
        page never waits on Gmail. Digest rules are recorded only; the daily digest sends them."""
        rule = RULES[rule_id]
        now = now_utc()
        record = {"ts": now.isoformat(timespec="seconds"), "rule": rule_id, "category": rule.category,
                  "severity": rule.severity, "summary": scrub(summary or rule.title), "detail": _clean(detail),
                  "source": source, "emailed": False, "outcome": "recorded"}
        if rule.severity != URGENT:
            self._append(record)
            return record
        if not self.config.ready:
            record["outcome"] = "not_configured"
            self._append(record)
            return record
        if not self._claim(rule_id, now):
            record["outcome"] = "cooldown"
            self._append(record)
            return record
        subject = f"URGENT · {rule.title}"
        body = self._body(rule_id, record["summary"], record["detail"])
        if self.synchronous:
            return self._deliver(record, subject, body)
        threading.Thread(target=self._deliver, args=(record, subject, body), daemon=True).start()
        return record

    def send_digest(self, findings, window_hours=24, source="check"):
        """One email: today's digest findings plus every urgent alert of the last day. Sent even when
        all is clear, so a missing digest is itself a sign something stopped working."""
        now = now_utc()
        since = now - timedelta(hours=window_hours)
        urgent = [r for r in self.recent(500, since=since) if r.get("severity") == URGENT]
        for f in findings:
            self.raise_alert(f["rule"], f.get("summary"), f.get("detail"), source=source)
        lines = [f"Shop alerts for the {window_hours} hours to {now:%d %b %Y %H:%M} UTC.", ""]
        if not findings and not urgent:
            lines.append("All clear: no security, payment or data alerts.")
        if urgent:
            lines.append(f"Urgent alerts ({len(urgent)}):")
            lines += [f"  - {r['ts'][:16].replace('T', ' ')} {r['summary']} [{r['rule']}, email {r['outcome']}]"
                      for r in urgent]
            lines.append("")
        for f in findings:
            rule = RULES[f["rule"]]
            lines.append(f"{rule.title}")
            lines.append(f"  {scrub(f.get('summary') or '')}")
            for k, v in _clean(f.get("detail")).items():
                lines.append(f"  {k}: {', '.join(map(str, v)) if isinstance(v, list) else v}")
            lines.append(f"  What to do: {rule.action}")
            lines.append("")
        count = len(findings) + len(urgent)
        subject = "Daily digest · all clear" if not count else f"Daily digest · {count} to look at"
        record = {"ts": now.isoformat(timespec="seconds"), "rule": "digest", "category": "ops", "severity": DIGEST,
                  "summary": subject, "detail": {"findings": len(findings), "urgent_last_day": len(urgent)},
                  "source": source, "emailed": False, "outcome": "recorded"}
        return self._deliver(record, subject, "\n".join(lines))

    def send_report(self, subject, body, detail=None, source="report"):
        """A scheduled report (e.g. the weekly operations report): logged, then emailed. Never raises."""
        record = {"ts": now_utc().isoformat(timespec="seconds"), "rule": "report", "category": "ops",
                  "severity": DIGEST, "summary": scrub(subject), "detail": _clean(detail), "source": source,
                  "emailed": False, "outcome": "recorded"}
        return self._deliver(record, subject, body)

    def send_test(self, who="the alerts page"):
        now = now_utc()
        record = {"ts": now.isoformat(timespec="seconds"), "rule": TEST_RULE, "category": "ops", "severity": DIGEST,
                  "summary": "Test email", "detail": {"recipients": len(self.config.valid_to)}, "source": scrub(who),
                  "emailed": False, "outcome": "recorded"}
        body = (f"This is a test from {scrub(who)}. If you can read it, shop alerts reach you.\n\n"
                "You'll get an email straight away for urgent problems (security, payments, data integrity, failed "
                "checks on GitHub) and one daily digest, even when all is clear.")
        return self._deliver(record, "Test email · alerts are working", body)


def notifier_from_env(root):
    directory = os.getenv("ALERTS_DIR") or os.path.join(root, "data", "alerts")
    return Notifier(AlertConfig.from_env(), directory)
