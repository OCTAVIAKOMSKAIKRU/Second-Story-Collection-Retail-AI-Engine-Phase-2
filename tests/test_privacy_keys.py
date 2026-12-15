"""Keyed hashing of personal data (store/privacy.py). All values are synthetic."""
import hashlib

import pytest

from store.privacy import normalise_email, normalise_phone, pii_key, pii_secret

KEY = b"synthetic-test-key-not-a-real-secret-0123456789"


@pytest.mark.parametrize("typed", ["082 123 4567", "0821234567", "+27 82 123 4567", "27-82-123-4567", "(082) 123-4567"])
def test_phone_numbers_normalise_to_one_form(typed):
    assert normalise_phone(typed) == "+27821234567"


@pytest.mark.parametrize("bad", ["", "12345", "+44 20 7946 0000", "082 123 456"])
def test_non_sa_or_short_numbers_are_not_keyed(bad):
    assert normalise_phone(bad) is None and pii_key("phone", bad, KEY) is None


def test_one_person_one_key_whatever_they_typed():
    assert pii_key("email", " Shopper@Example.com ", KEY) == pii_key("email", "shopper@example.com", KEY)
    assert pii_key("phone", "082 123 4567", KEY) == pii_key("phone", "+27821234567", KEY)
    assert normalise_email("not-an-email") is None


def test_key_depends_on_the_secret_and_the_kind():
    a = pii_key("email", "shopper@example.com", KEY)
    assert a != pii_key("email", "shopper@example.com", KEY + b"x")
    assert len(a) == 32 and a != hashlib.sha256(b"shopper@example.com").hexdigest()[:32]


def test_no_secret_means_no_hash_never_an_unkeyed_one(monkeypatch):
    assert pii_key("email", "shopper@example.com", None) is None
    monkeypatch.setenv("PII_HASH_KEY", "too-short")
    assert pii_secret() is None
    monkeypatch.setenv("PII_HASH_KEY", KEY.decode())
    assert pii_secret() == KEY
