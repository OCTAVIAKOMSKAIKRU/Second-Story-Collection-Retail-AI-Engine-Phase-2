"""WhatsApp click-to-chat links (https://wa.me/<number>?text=...).

No WhatsApp API is called: a link opens the shopper's own WhatsApp with a message already
typed, and they choose whether to send it. So nothing here costs money, needs Meta approval,
or sends anyone's details anywhere by itself.
"""
import re
from urllib.parse import quote


def wa_digits(number):
    """International digits for wa.me, or None if the number isn't a usable SA mobile/landline.

    Accepts "064 839 7937", "+27 64 839 7937", "27648397937". A local number starting with 0
    becomes 27...; anything else is refused rather than guessed, so a typo switches the
    links off instead of sending shoppers to a stranger.
    """
    d = re.sub(r"\D", "", str(number or ""))
    if len(d) == 10 and d.startswith("0"):
        d = "27" + d[1:]
    return d if len(d) == 11 and d.startswith("27") and d[2] != "0" else None


def wa_link(digits, text=""):
    if not digits:
        return None
    return f"https://wa.me/{digits}" + (f"?text={quote(text, safe='')}" if text else "")
