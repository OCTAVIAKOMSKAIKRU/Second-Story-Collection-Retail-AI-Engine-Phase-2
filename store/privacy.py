"""Standard S6: free text is assumed to hold personal data until scrubbed.

Used before anything a shopper typed reaches a log. Order details (name, email, phone) are
stored only in the orders database, which is needed to fulfil the order, and never in logs.
"""
import re

_PATTERNS = [
    ("[email]", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    # Card-like and SA ID numbers (13 digits) before phone numbers, so long runs aren't half-matched.
    ("[number]", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("[phone]", re.compile(r"(?:\+27|\b0)[ -]?\d{2}[ -]?\d{3}[ -]?\d{4}\b")),
]
MAX_LOGGED_CHARS = 200


def scrub(text):
    """Return text with emails, phone numbers and long digit runs replaced, trimmed for logging."""
    out = str(text or "")
    for token, pattern in _PATTERNS:
        out = pattern.sub(token, out)
    out = " ".join(out.split())
    return out[:MAX_LOGGED_CHARS]
