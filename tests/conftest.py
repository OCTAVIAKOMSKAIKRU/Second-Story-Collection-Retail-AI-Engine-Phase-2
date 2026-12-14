import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402


@pytest.fixture
def app(tmp_path):
    app = create_app(store_db=str(tmp_path / "store.db"), events_dir=str(tmp_path / "events"), whatsapp_number="",
                     payment_providers={})  # no real provider in tests, whatever the environment holds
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
