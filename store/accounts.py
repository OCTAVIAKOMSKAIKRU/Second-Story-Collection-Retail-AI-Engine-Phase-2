"""Shop accounts: sign in with a one-time email link, never a password (docs/accounts/ACCOUNTS_DESIGN.md).

Off unless ACCOUNTS_ENABLED=1, and refused unless PII_HASH_KEY is set (every lookup uses the keyed hash
of the email, never the address) and there is a way to deliver links (the local demo outbox, or Gmail).

The rules that matter most:
- An account exists only once a link was opened: typing an address creates nothing.
- A link is 32 random bytes. Only its SHA-256 is stored; it works once, for 15 minutes.
- Asking for a link always gets the same reply, so nobody can test which addresses have accounts.
- Abuse limits: 3 links per address an hour, 10 per IP address an hour, 200 for the whole shop an hour
  (stops someone using the shop to flood a stranger's inbox).
- Signing in issues a NEW account cookie, separate from the shop's session cookie (ss_sid), and only its
  SHA-256 is stored. It is never taken from the request, so nobody can plant one (stops session fixation).
  The shop session is left alone, so the browser that placed an order can still pay for it.
- Sessions end on the server (OWASP ASVS 5.0 V7.3, NIST SP 800-63B-4): 30 minutes without activity or 12 hours
  in all, unless the shopper ticks "Keep me signed in on this device": then 7 days idle and 30 days in all
  (NIST's ceiling for this level). Confirming orders from other browsers needs a sign-in from the last 15 minutes.
  Reasons: docs/security/SECURITY_TESTING.md section 8.
- Orders join an account only if their email matches the VERIFIED address AND either they were placed
  in the browser that opened the link (or another browser linked to the account), or the shopper confirms
  them after signing in. The browser that merely ASKED for a link gains nothing: typing someone else's
  email never shows you their orders, because the link goes to their inbox, not yours.

Tables are added, never changed: the existing orders table is untouched (claims live in account_orders).
Opening an existing shop database that lacks them makes a backup copy first, as store/orders.py does.
"""
import hashlib
import os
import secrets
import uuid
from collections import deque
from contextlib import closing
from datetime import datetime, timedelta, timezone

from store.privacy import normalise_email, pii_key

LINK_MINUTES = 15
IDLE = timedelta(minutes=30)                 # OWASP: 15-30 minutes idle for low-risk applications
ABSOLUTE = timedelta(hours=12)               # a shopping visit, with room to come back the same day
REMEMBER_IDLE = timedelta(days=7)            # "Keep me signed in on this device" (opt-in, own device)
REMEMBER_ABSOLUTE = timedelta(days=30)       # NIST SP 800-63B-4: no more than 30 days at AAL1
RECENT = timedelta(minutes=15)               # sensitive steps need a fresh sign-in (ASVS 5.0 V7.5)
PER_EMAIL_HOUR, PER_IP_HOUR, GLOBAL_HOUR = 3, 10, 200
CONSENT_WORDING = "account-v1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    account_id        TEXT PRIMARY KEY,                -- UUID v4; never in a URL or an email
    email             TEXT NOT NULL,                   -- normalised; kept only to send sign-in links
    email_key         TEXT NOT NULL UNIQUE,            -- HMAC-SHA-256 (store/privacy.pii_key): every lookup uses this
    email_verified_at TEXT NOT NULL,                   -- an account exists only once a link was opened
    status            TEXT NOT NULL CHECK (status IN ('active','closed')),
    created_at        TEXT NOT NULL,
    closed_at         TEXT
);
CREATE TABLE IF NOT EXISTS account_sessions (         -- many browsers, one account
    token_hash      TEXT PRIMARY KEY,                  -- SHA-256 of the account cookie; the cookie is never stored
    account_id      TEXT NOT NULL REFERENCES accounts(account_id),
    browser_session TEXT NOT NULL,                     -- the shop session (ss_sid) it signed in from: claims use it
    linked_at    TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    revoked_at   TEXT,
    remember     INTEGER NOT NULL DEFAULT 0            -- 1 = "Keep me signed in on this device"
);
CREATE TABLE IF NOT EXISTS sign_in_links (            -- one-time links; the token itself is never stored
    token_hash        TEXT PRIMARY KEY,
    email_key         TEXT NOT NULL,
    email             TEXT,                            -- held only until the link is used or expires
    created_at        TEXT NOT NULL,
    expires_at        TEXT NOT NULL,
    used_at           TEXT
);
CREATE INDEX IF NOT EXISTS sign_in_links_by_email ON sign_in_links(email_key, created_at);
CREATE TABLE IF NOT EXISTS account_orders (           -- claims; the orders table itself is never altered
    order_id   TEXT PRIMARY KEY REFERENCES orders(order_id),
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    claimed_at TEXT NOT NULL,
    how        TEXT NOT NULL CHECK (how IN ('session','confirmed'))
);
CREATE TABLE IF NOT EXISTS consents (
    consent_id   TEXT PRIMARY KEY,
    account_id   TEXT NOT NULL REFERENCES accounts(account_id),
    purpose      TEXT NOT NULL CHECK (purpose IN ('account','new_arrivals')),
    wording_ver  TEXT NOT NULL,
    given_at     TEXT NOT NULL,
    withdrawn_at TEXT
);
"""
TABLES = ("accounts", "account_sessions", "sign_in_links", "account_orders", "consents")


def _now():
    return datetime.now(timezone.utc)


def _iso(t):
    return t.isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def mask_email(email):
    local, _, domain = str(email).partition("@")
    return f"{local[:1]}•••@{domain}" if domain else "•••"


class AccountError(ValueError):
    pass


class AccountBook:
    def __init__(self, orders, secret, clock=_now):
        if not secret:
            raise AccountError("Accounts need PII_HASH_KEY (32+ characters): lookups use the keyed email hash.")
        self.orders, self.secret, self.clock = orders, secret, clock
        self._ip_hits = {}  # in memory only: IP addresses are personal data and are never written down
        with closing(orders._connect()) as db:
            have = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            missing = sorted(set(TABLES) - have)
            if missing and "orders" in have and db.execute("SELECT 1 FROM orders LIMIT 1").fetchone():
                self.backup_path = orders._backup(db, missing)
            db.executescript(SCHEMA)
            cols = {r[1] for r in db.execute("PRAGMA table_info(account_sessions)")}
            if "remember" not in cols:  # tables made before session timeouts: add the column, never change rows
                if not getattr(self, "backup_path", None):
                    self.backup_path = orders._backup(db, ["account_sessions-remember"])
                db.execute("ALTER TABLE account_sessions ADD COLUMN remember INTEGER NOT NULL DEFAULT 0")

    # ---- links -------------------------------------------------------------------------------

    def _ip_ok(self, ip, now):
        hits = self._ip_hits.setdefault(ip or "?", deque())
        while hits and hits[0] < now - timedelta(hours=1):
            hits.popleft()
        if len(hits) >= PER_IP_HOUR:
            return False
        hits.append(now)
        return True

    def request_link(self, email, ip=None):
        """A new (token, normalised email), or None when the address is invalid or a limit is reached.
        The caller replies the same way in every case."""
        email = normalise_email(email)
        if not email:
            return None
        now, key = self.clock(), pii_key("email", email, self.secret)
        hour_ago = _iso(now - timedelta(hours=1))
        with closing(self.orders._connect()) as db:
            db.execute("UPDATE sign_in_links SET email = NULL WHERE email IS NOT NULL AND (used_at IS NOT NULL "
                       "OR expires_at < ?)", (_iso(now),))  # an address is held no longer than its link
            if db.execute("SELECT COUNT(*) FROM sign_in_links WHERE email_key = ? AND created_at >= ?",
                          (key, hour_ago)).fetchone()[0] >= PER_EMAIL_HOUR:
                return None
            if db.execute("SELECT COUNT(*) FROM sign_in_links WHERE created_at >= ?",
                          (hour_ago,)).fetchone()[0] >= GLOBAL_HOUR:
                return None
            if not self._ip_ok(ip, now):
                return None
            token = secrets.token_urlsafe(32)
            db.execute("INSERT INTO sign_in_links VALUES (?,?,?,?,?,NULL)",
                       (_hash(token), key, email, _iso(now), _iso(now + timedelta(minutes=LINK_MINUTES))))
        return token, email

    def link_valid(self, token):
        """True if the token is unused and unexpired; checks without using it (for the confirm page)."""
        with closing(self.orders._connect()) as db:
            r = db.execute("SELECT expires_at, used_at FROM sign_in_links WHERE token_hash = ?",
                           (_hash(str(token or "")),)).fetchone()
        return bool(r and not r["used_at"] and r["expires_at"] >= _iso(self.clock()))

    def sign_in(self, token, browser_session, remember=False):
        """Use a link: create or reuse the account and give the browser that OPENED it a new account cookie.
        Orders that browser (and any other browser signed in to the account) placed with the verified address
        are claimed. Nothing is claimed from the browser that only asked for the link.
        Returns (account_id, account_cookie). Raises AccountError if the link is no good."""
        cookie = secrets.token_urlsafe(32)
        now = _iso(self.clock())
        with closing(self.orders._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                link = db.execute("SELECT * FROM sign_in_links WHERE token_hash = ?", (_hash(str(token or "")),)).fetchone()
                if not link or link["used_at"] or link["expires_at"] < now or not link["email"]:
                    raise AccountError("That sign-in link has expired or was already used. Ask for a new one.")
                db.execute("UPDATE sign_in_links SET used_at = ?, email = NULL WHERE token_hash = ?", (now, link["token_hash"]))
                acc = db.execute("SELECT account_id, status FROM accounts WHERE email_key = ?", (link["email_key"],)).fetchone()
                if acc and acc["status"] != "active":
                    raise AccountError("This account was closed.")
                if acc:
                    account_id = acc["account_id"]
                else:
                    account_id = str(uuid.uuid4())
                    db.execute("INSERT INTO accounts VALUES (?,?,?,?, 'active', ?, NULL)",
                               (account_id, link["email"], link["email_key"], now, now))
                    db.execute("INSERT INTO consents VALUES (?,?, 'account', ?, ?, NULL)",
                               (str(uuid.uuid4()), account_id, CONSENT_WORDING, now))
                db.execute("INSERT INTO account_sessions VALUES (?,?,?,?,?,NULL,?)",
                           (_hash(cookie), account_id, browser_session or "", now, now, 1 if remember else 0))
                self._claim(db, account_id, link["email_key"], [], "session")
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
        return account_id, cookie

    # ---- sessions ----------------------------------------------------------------------------

    def session_state(self, cookie):
        """(account or None, expired). The account is {"account_id", "masked", "recent"}. A session past its idle
        or absolute limit is revoked here, on the server, so the cookie can never be used again (ASVS 7.4.1)."""
        if not cookie:
            return None, False
        now, h = self.clock(), _hash(cookie)
        with closing(self.orders._connect()) as db:
            r = db.execute("SELECT a.account_id, a.email, s.linked_at, s.last_seen_at, s.remember FROM account_sessions s "
                           "JOIN accounts a USING (account_id) WHERE s.token_hash = ? AND s.revoked_at IS NULL "
                           "AND a.status = 'active'", (h,)).fetchone()
            if not r:
                return None, False
            idle, absolute = (REMEMBER_IDLE, REMEMBER_ABSOLUTE) if r["remember"] else (IDLE, ABSOLUTE)
            linked, seen = _parse(r["linked_at"]), _parse(r["last_seen_at"])
            if now - seen > idle or now - linked > absolute:
                db.execute("UPDATE account_sessions SET revoked_at = ? WHERE token_hash = ?", (_iso(now), h))
                return None, True
            db.execute("UPDATE account_sessions SET last_seen_at = ? WHERE token_hash = ?", (_iso(now), h))
        return {"account_id": r["account_id"], "masked": mask_email(r["email"]),
                "recent": now - linked <= RECENT}, False

    def account_for(self, cookie):
        return self.session_state(cookie)[0]

    def email_for(self, account_id):
        """The verified address, only to send that account a fresh link (never shown on a page)."""
        with closing(self.orders._connect()) as db:
            r = db.execute("SELECT email FROM accounts WHERE account_id = ? AND status = 'active'", (account_id,)).fetchone()
        return r[0] if r else None

    def sign_out(self, cookie, everywhere=False):
        now, h = _iso(self.clock()), _hash(str(cookie or ""))
        with closing(self.orders._connect()) as db:
            if everywhere:
                db.execute("UPDATE account_sessions SET revoked_at = ? WHERE revoked_at IS NULL AND account_id = "
                           "(SELECT account_id FROM account_sessions WHERE token_hash = ?)", (now, h))
            else:
                db.execute("UPDATE account_sessions SET revoked_at = ? WHERE token_hash = ?", (now, h))

    # ---- orders ------------------------------------------------------------------------------

    def _matching(self, db, email_key, sessions=None):
        """Unclaimed orders whose email has this keyed hash (computed here: orders store the address)."""
        q = "SELECT o.order_id, o.customer_email, o.session_id FROM orders o LEFT JOIN account_orders c USING (order_id) " \
            "WHERE c.order_id IS NULL"
        out = []
        for r in db.execute(q):
            if pii_key("email", r["customer_email"], self.secret) == email_key and \
                    (sessions is None or r["session_id"] in sessions):
                out.append(r["order_id"])
        return out

    def _claim(self, db, account_id, email_key, sessions, how):
        linked = [r[0] for r in db.execute("SELECT browser_session FROM account_sessions WHERE account_id = ?",
                                           (account_id,))]
        ids = self._matching(db, email_key, set(s for s in sessions + linked if s))
        db.executemany("INSERT INTO account_orders VALUES (?,?,?,?)",
                       [(o, account_id, _iso(self.clock()), how) for o in ids])
        return ids

    def unclaimed_count(self, account_id):
        """Orders placed with the verified address in browsers not linked to the account (shown as a count only)."""
        with closing(self.orders._connect()) as db:
            key = db.execute("SELECT email_key FROM accounts WHERE account_id = ?", (account_id,)).fetchone()
            return len(self._matching(db, key[0])) if key else 0

    def confirm_unclaimed(self, account_id):
        """The signed-in shopper confirms the orders placed with their verified address elsewhere."""
        with closing(self.orders._connect()) as db:
            key = db.execute("SELECT email_key FROM accounts WHERE account_id = ? AND status = 'active'",
                             (account_id,)).fetchone()
            if not key:
                return []
            ids = self._matching(db, key[0])
            db.executemany("INSERT INTO account_orders VALUES (?,?,?,?)",
                           [(o, account_id, _iso(self.clock()), "confirmed") for o in ids])
            return ids

    def order_ids(self, account_id, limit=20):
        with closing(self.orders._connect()) as db:
            return [r[0] for r in db.execute("SELECT c.order_id FROM account_orders c JOIN orders o USING (order_id) "
                                             "WHERE c.account_id = ? ORDER BY o.created_at DESC LIMIT ?", (account_id, limit))]

    def owns(self, account_id, order_id):
        with closing(self.orders._connect()) as db:
            return bool(db.execute("SELECT 1 FROM account_orders WHERE account_id = ? AND order_id = ?",
                                   (account_id, order_id)).fetchone())

    def order_email(self, order_id, session_id):
        """The address on an order, only for the browser that placed it (one-tap 'Keep your pieces')."""
        with closing(self.orders._connect()) as db:
            r = db.execute("SELECT customer_email FROM orders WHERE order_id = ? AND session_id = ?",
                           (order_id, session_id)).fetchone()
        return r[0] if r else None


class DemoOutbox:
    """ACCOUNTS_DEMO=1: links are shown on a local page instead of being emailed. Each browser sees only the
    links it asked for, so the demo can't be used to read someone else's link."""

    def __init__(self):
        self.by_session = {}

    def send(self, session_id, email, url):
        box = self.by_session.setdefault(session_id, deque(maxlen=5))
        box.appendleft({"to": mask_email(email), "url": url, "minutes": LINK_MINUTES})

    def for_session(self, session_id):
        return list(self.by_session.get(session_id, ()))


def accounts_mode(env=None):
    """(mode, reason, secret) from the environment, without touching a database. mode is 'off', 'demo'
    or 'email'. Fails closed: any missing piece means off."""
    from store.alerts import AlertConfig
    from store.privacy import MIN_KEY_CHARS, PII_KEY_ENV
    env = os.environ if env is None else env
    if env.get("ACCOUNTS_ENABLED") != "1":
        return "off", "ACCOUNTS_ENABLED is not 1", None
    key = env.get(PII_KEY_ENV) or ""
    if len(key) < MIN_KEY_CHARS:
        return "off", "PII_HASH_KEY is missing or shorter than 32 characters", None
    if env.get("ACCOUNTS_DEMO") == "1":
        # The demo outbox hands the link to whoever asked, so anyone could sign in as any address.
        # It must never run next to real money.
        if env.get("OZOW_ENV") == "production" or env.get("PEACH_ENV") == "live":
            return "off", "ACCOUNTS_DEMO=1 is refused while live payments are configured", None
        return "demo", "", key.encode()
    if AlertConfig.from_env(env).has_sender and (env.get("PUBLIC_BASE_URL") or "").startswith("https://"):
        return "email", "", key.encode()  # links name PUBLIC_BASE_URL, never the request's Host header
    return "off", "no way to deliver links: set ACCOUNTS_DEMO=1, or Gmail sending and an https PUBLIC_BASE_URL", None


def accounts_from_env(orders, env=None):
    """(AccountBook, mode, reason). mode is 'off', 'demo' or 'email'. Fails closed: any missing piece means off."""
    mode, reason, secret = accounts_mode(env)
    if mode == "off":
        return None, mode, reason
    return AccountBook(orders, secret), mode, ""
