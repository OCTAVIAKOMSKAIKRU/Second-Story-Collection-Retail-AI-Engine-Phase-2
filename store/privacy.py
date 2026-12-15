"""Standard S6: free text is assumed to hold personal data until scrubbed.

Used before anything a shopper typed reaches a log. Order details (name, email, phone) are
stored only in the orders database, which is needed to fulfil the order, and never in logs.

Keyed hashing (pii_key): where analytics needs to recognise the same customer twice (repeat buyers),
it gets an HMAC-SHA-256 of the normalised email or phone, never the value. A plain SHA-256 would not
do: there are only about a billion SA mobile numbers, so an unkeyed hash of one can be reversed by
hashing them all. The key (PII_HASH_KEY) is a secret kept outside the code and the dataset; without
it the hashes can't be recomputed or matched. Without the key, no customer hash is produced at all.
"""
import hashlib
import hmac
import os
import re

_PATTERNS = [
    ("[email]", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    # Card-like and SA ID numbers (13 digits) before phone numbers, so long runs aren't half-matched.
    ("[number]", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("[phone]", re.compile(r"(?:\+27|\b0)[ -]?\d{2}[ -]?\d{3}[ -]?\d{4}\b")),
]
MAX_LOGGED_CHARS = 200


def redact(text):
    """Text with emails, phone numbers and long digit runs replaced, whitespace tidied, not trimmed.

    Used before a shopper's words leave the shop (e.g. to a translation service), as well as for logs.
    """
    out = str(text or "")
    for token, pattern in _PATTERNS:
        out = pattern.sub(token, out)
    return " ".join(out.split())


PII_KEY_ENV = "PII_HASH_KEY"
MIN_KEY_CHARS = 32


def normalise_email(email):
    email = str(email or "").strip().lower()
    return email if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) else None


def normalise_phone(phone):
    """South African numbers in one form, +27XXXXXXXXX, whatever spacing or prefix was typed."""
    digits = re.sub(r"\D", "", str(phone or ""))
    if len(digits) == 10 and digits.startswith("0"):
        digits = "27" + digits[1:]
    return "+" + digits if len(digits) == 11 and digits.startswith("27") else None


def pii_secret():
    """The hashing key from the environment, or None. A short key is treated as no key."""
    key = os.getenv(PII_KEY_ENV, "")
    return key.encode() if len(key) >= MIN_KEY_CHARS else None


def pii_key(kind, value, secret):
    """HMAC-SHA-256 of a normalised email or phone, 32 hex characters. None if there is no key or no
    valid value: never an unkeyed hash."""
    norm = {"email": normalise_email, "phone": normalise_phone}[kind](value)
    if not secret or not norm:
        return None
    return hmac.new(secret, f"{kind}:{norm}".encode(), hashlib.sha256).hexdigest()[:32]


def scrub(text):
    """Return text with emails, phone numbers and long digit runs replaced, trimmed for logging."""
    return redact(text)[:MAX_LOGGED_CHARS]
