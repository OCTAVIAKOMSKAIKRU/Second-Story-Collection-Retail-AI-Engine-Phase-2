import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
from store.alerts import AlertConfig, Notifier  # noqa: E402


@pytest.fixture(autouse=True)
def no_real_alerts(monkeypatch, tmp_path):
    """Every test, including ones that build their own app: no real ALERT_* setting or alerts folder is used."""
    for name in ("ALERT_TO", "ALERT_SMTP_USER", "ALERT_SMTP_PASSWORD", "ALERT_SMTP_HOST", "ALERT_SMTP_PORT",
                 "ALERT_FROM", "ALERT_COOLDOWN_MINUTES", "OPS_KEY", "BOTLHALE_API_KEY", "BOTLHALE_ORG_ID",
                 "PII_HASH_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALERTS_DIR", str(tmp_path / "alerts-env"))


@pytest.fixture
def outbox():
    """Emails the tests' notifier would have sent. Nothing reaches a real mail server."""
    return []


@pytest.fixture
def notifier(tmp_path, outbox):
    # Synthetic addresses (example.com is reserved for examples); no real ALERT_* setting is read.
    config = AlertConfig(to=["ops-a@example.com", "ops-b@example.com"], user="alerts@example.com",
                         password="test-app-password")
    return Notifier(config, str(tmp_path / "alerts"), sender=outbox.append, synchronous=True)


@pytest.fixture
def app(tmp_path, notifier):
    app = create_app(store_db=str(tmp_path / "store.db"), events_dir=str(tmp_path / "events"), whatsapp_number="",
                     payment_providers={},  # no real provider in tests, whatever the environment holds
                     alert_notifier=notifier)  # and no real email
    app.config["TESTING"] = True
    app.config["TMP"] = tmp_path
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def customer():
    """Synthetic customer: not a real person."""
    return {"name": "Test Shopper", "email": "shopper@example.com", "phone": "0821234567", "consent": True}
