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

# Every quantifier is bounded, so a long hostile input costs linear time. Lookarounds instead of \b, so
# a number glued to letters ("ID:9001015009087x") is still caught. Synthetic examples only in tests.
_PATTERNS = [
    ("[email]", re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}\.[\w.-]{1,190}")),
    # Card-like and SA ID numbers (13 to 19 digits, spaces or hyphens allowed) before phone numbers.
    ("[number]", re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")),
    # SA phone numbers: 0, 27, +27 or +27 (0); then 2, 3 and 4 digits, with spaces, dots, slashes, hyphens
    # or brackets. Then a 0 and nine digits each after one space ("0 8 2 1 2 3 4 5 6 7").
    ("[phone]", re.compile(r"(?<![\w+])(?:\+?27[ ./-]?(?:\(0\)[ ./-]?)?|\(?0)\(?\d{2}\)?[ ./-]?\d{3}[ ./-]?\d{4}(?!\d)")),
    ("[phone]", re.compile(r"(?<![\w+])0(?: \d){9}(?![\d])")),
    # Bank accounts named as such, even short ones: "acc 1234567", "account no: 12 3456 7890".
    ("[number]", re.compile(r"(?i)\b(?:acc(?:ount)?|acct|a/c)(?:[ .]{0,2}(?:no|number|nr))?[\s:.#-]{0,4}\d(?:[ -]?\d){5,19}(?!\d)")),
    # Any other run of 9 or more digits. Prices, dates, sizes and item or order numbers stay shorter.
    ("[number]", re.compile(r"(?<!\d)\d{9,40}(?!\d)")),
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
