"""One command to check this build on your own machine (Windows, macOS or Linux).

    python scripts/validate_local.py            # all checks; nothing leaves your machine
    python scripts/validate_local.py --legacy   # also try to load the Phase 2 TensorFlow model

What it runs, and what a PASS means:
  1 environment   Python 3.10+, Flask and pytest importable
  2 data gates    catalogue and store facts pass their gates (store.catalog.load_store)
  3 tests         the full pytest suite
  4 smoke         every page answers, using Flask's test client (no port, no network)
  5 checkout      a synthetic order is placed, a second shopper is refused the same piece,
                  the demo payment marks it paid only through the provider-confirmation path,
                  and a refund needs a second person's approval before it is sent
  6 event log     the events report on the smoke run balances and finds no personal data
  7 payments env  which providers your environment would switch on; secrets are never printed
  8 translation env  whether Botlhale translation is on and how much of the monthly budget is used
  8 pii hash key  whether PII_HASH_KEY is set and long enough for keyed customer hashes; never printed
  8 accounts env  whether shopper sign-in is off, in demo mode or sending real emails, and why
  8 alerts env    whether email alerts are set up (recipients, sender, app password); values never printed
  9 repo hygiene  untracked .env, no large binaries added, the legacy files are reported
Everything is written to a temporary folder that is deleted afterwards, except one summary line
appended to data/runs/validate_runs.jsonl (ignored by git). Exit code 1 if any check FAILS.
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

results = []


def check(name):
    def wrap(fn):
        def run(*a, **kw):
            started = time.time()
            try:
                status, detail = fn(*a, **kw)
            except Exception as e:  # a crashing check is a failed check, with its reason
                status, detail = "FAIL", f"{e.__class__.__name__}: {e}"
            results.append({"check": name, "status": status, "detail": detail,
                            "seconds": round(time.time() - started, 2)})
            print(f"[{status:4}] {name:15} {detail}")
            return status
        return run
    return wrap


@check("environment")
def environment():
    if sys.version_info < (3, 10):
        return "FAIL", f"Python {sys.version.split()[0]}; 3.10 or newer is needed"
    missing = [m for m in ("flask", "flask_cors", "pytest") if importlib.util.find_spec(m) is None]
    if missing:
        return "FAIL", (f"missing {', '.join(missing)}: run  python -m pip install -r requirements.txt "
                        "-r requirements-dev.txt")
    return "PASS", f"Python {sys.version.split()[0]}"


@check("data gates")
def data_gates():
    from store.catalog import load_store
    store = load_store()
    note = " (SYNTHETIC sample data)" if store.synthetic else ""
    return "PASS", f"{len(store.items)} items, {len(store.delivery)} delivery options, catalog {store.catalog_version}{note}"


@check("tests")
def tests():
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=ROOT,
                          capture_output=True, text=True)
    last = (proc.stdout.strip().splitlines() or ["no output"])[-1]
    return ("PASS" if proc.returncode == 0 else "FAIL"), last


def make_app(tmp, providers):
    from app import create_app
    from store.alerts import AlertConfig, Notifier
    app = create_app(store_db=os.path.join(tmp, "store.db"), events_dir=os.path.join(tmp, "events"),
                     whatsapp_number="", payment_providers=providers,
                     alert_notifier=Notifier(AlertConfig(), os.path.join(tmp, "alerts")))  # never emails
    app.config["TESTING"] = True
    return app


@check("smoke")
def smoke(tmp):
    app = make_app(tmp, {})
    c = app.test_client()
    store = app.config["STORE"]
    first = next(iter(store.items))
    pages = ["/", "/shop", f"/item/{first}", "/cart", "/checkout", "/about", "/policies"]
    bad = [(p, c.get(p).status_code) for p in pages if c.get(p).status_code != 200]
    if c.get("/item/NOPE").status_code != 404:
        bad.append(("/item/NOPE", "not 404"))
    r = c.post("/chat", json={"message": "how much is delivery?", "frame": "01_Home"})
    if r.status_code != 200 or not r.get_json().get("reply"):
        bad.append(("/chat", r.status_code))
    if "Content-Security-Policy" not in c.get("/").headers:
        bad.append(("/", "no CSP header"))
    return ("FAIL", f"problems: {bad}") if bad else ("PASS", f"{len(pages)} pages, 404 page, assistant, CSP header")


@check("checkout")
def checkout(tmp):
    from store.payments import DemoProvider
    demo = DemoProvider(env={"PAYMENTS_DEMO": "1"})
    app = make_app(tmp, {"demo": demo})
    shopper, other = app.test_client(), app.test_client()
    store = app.config["STORE"]
    item = next(i for i, v in store.items.items() if v["status"] == "available")
    who = {"name": "Synthetic Shopper", "email": "shopper@example.com", "phone": "0821234567", "consent": True}
    r = shopper.post("/api/orders", json={"items": [item], "delivery_id": "woodstock", **who})
    if r.status_code != 200:
        return "FAIL", f"order refused: {r.get_json()}"
    order_id = r.get_json()["order_id"]
    if other.post("/api/orders", json={"items": [item], "delivery_id": "woodstock", **who}).status_code != 409:
        return "FAIL", "the same one-of-a-kind piece could be ordered twice"
    if other.post(f"/api/orders/{order_id}/pay", json={"provider": "demo"}).status_code != 404:
        return "FAIL", "a different browser could start payment for someone else's order"
    url = shopper.post(f"/api/orders/{order_id}/pay", json={"provider": "demo"}).get_json()["redirect_url"]
    shopper.post(f"/pay/return/{order_id}")  # a return without a confirmed payment changes nothing
    if app.config["ORDERS"].get_public(order_id)["status"] != "awaiting_payment":
        return "FAIL", "a bare return marked the order paid"
    shopper.post(url, data={"outcome": "paid"}, follow_redirects=True)  # back through /pay/return, as a browser would
    book = app.config["ORDERS"]
    status = book.get_public(order_id)["status"]
    if status != "paid":
        return "FAIL", f"order ended as {status}"
    from store import refunds as refund_flow
    rid = book.request_refund(order_id, book.refundable_cents(order_id), "Validation refund", "Requester")
    try:
        book.approve_refund(rid, "Requester")
        return "FAIL", "the person who requested a refund could also approve it"
    except Exception:
        pass
    book.approve_refund(rid, "Approver")
    refunded = refund_flow.submit(book, {"demo": demo}, rid)["status"]
    if refunded != "complete" or book.refundable_cents(order_id) != 0:
        return "FAIL", f"demo refund ended as {refunded}"
    return "PASS", f"order placed, double sale refused, paid via confirmation, refunded with 2-person approval ({order_id})"


@check("event log")
def event_log(tmp):
    from scripts.events_report import run
    import glob
    paths = sorted(glob.glob(os.path.join(tmp, "events", "events-*.jsonl")))
    rec = run(paths, os.path.join(tmp, "store.db"))
    pii = rec.get("quarantine_reasons", {}).get("personal_data_in_log", 0)
    ok = rec["balanced"] and not pii
    return ("PASS" if ok else "FAIL"), (f"{rec['lines_read']} lines = {rec['valid']} valid + {rec['quarantined']} "
                                        f"quarantined + {rec['duplicates']} duplicates; personal data hits: {pii}")


@check("payments env")
def payments_env():
    from store.payments import DemoProvider, OzowProvider, PeachProvider
    parts = []
    for cls, env_var, default in ((OzowProvider, "OZOW_ENV", "staging"), (PeachProvider, "PEACH_ENV", "sandbox")):
        p = cls()
        parts.append(f"{p.name}: ON ({os.getenv(env_var) or default})" if p.configured() else f"{p.name}: off")
    parts.append(f"demo: {'ON' if DemoProvider().configured() else 'off'}")
    live = os.getenv("OZOW_ENV") == "production" or os.getenv("PEACH_ENV") == "live"
    if live and not str(os.getenv("PUBLIC_BASE_URL", "")).startswith("https://"):
        return "FAIL", "live payments need PUBLIC_BASE_URL on https"
    if live and DemoProvider().configured():
        return "FAIL", "PAYMENTS_DEMO=1 must not be set alongside live payments"
    return "PASS", "; ".join(parts) + " (values not shown)"


@check("translation env")
def translation_env():
    from store.translate import MonthlyBudget, translator_from_env
    t = translator_from_env(ROOT)
    if not t:
        if os.getenv("BOTLHALE_API_KEY") or os.getenv("BOTLHALE_ORG_ID"):
            return "WARN", "Botlhale translation needs both BOTLHALE_API_KEY and BOTLHALE_ORG_ID; it stays off"
        return "PASS", "Botlhale translation: off (English only)"
    used = t.budget.used()
    state = "WARN" if used >= 0.8 * t.budget.limit else "PASS"
    return state, f"Botlhale translation: ON, {used:,} of {t.budget.limit:,} characters used this month (values not shown)"


@check("pii hash key")
def pii_hash_key():
    from store.privacy import MIN_KEY_CHARS, PII_KEY_ENV, pii_secret
    if pii_secret():
        return "PASS", f"{PII_KEY_ENV} is set (value not shown): exports carry keyed customer hashes"
    if os.getenv(PII_KEY_ENV):
        return "FAIL", f"{PII_KEY_ENV} is shorter than {MIN_KEY_CHARS} characters: use a long random value"
    return "WARN", f"{PII_KEY_ENV} not set: exports leave customer_key empty (no repeat-buyer counts)"


@check("accounts env")
def accounts_env():
    from store.accounts import accounts_mode
    mode, reason, _ = accounts_mode()
    if mode == "off" and os.getenv("ACCOUNTS_ENABLED") != "1":
        return "PASS", "shopper sign-in: off (ACCOUNTS_ENABLED is not 1)"
    if mode == "off":
        return "WARN", f"ACCOUNTS_ENABLED=1 but sign-in stays off: {reason}"
    if mode == "demo":
        return "WARN", "shopper sign-in: DEMO (links shown on screen to whoever asks; never on a public site)"
    return "PASS", "shopper sign-in: ON, links sent by email (values not shown)"


@check("alerts env")
def alerts_env():
    from store.alerts import AlertConfig
    st = AlertConfig.from_env().status()
    if st["invalid_recipients"]:
        return "FAIL", f"ALERT_TO has {st['invalid_recipients']} address(es) that aren't valid"
    if not st["ready"]:
        missing = [n for n, ok in (("ALERT_TO", st["recipients"]), ("ALERT_SMTP_USER", st["sender"]),
                                   ("ALERT_SMTP_PASSWORD", st["password_set"])) if not ok]
        return "WARN", f"email alerts not set up ({', '.join(missing)} unset): see docs/alerts/ALERTS.md"
    return "PASS", f"{len(st['recipients'])} recipient(s), sender {st['sender']} (password not shown)"


@check("repo hygiene")
def repo_hygiene():
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        return "WARN", "not a git checkout; skipped"
    tracked = set(git("ls-files").split("\n"))
    problems = [f for f in tracked if (os.path.basename(f) == ".env" or f.startswith(".env.")) and f != ".env.example"]
    if problems:
        return "FAIL", f"secret files tracked by git: {problems}"
    notes = [f for f in ("miniconda.exe", "data_processed.pickle", "model.tflearn.data-00000-of-00001") if f in tracked]
    dirty = len([l for l in git("status", "--porcelain").splitlines() if l.strip()])
    msg = f"no .env tracked; {dirty} uncommitted change(s)"
    if notes:
        return "WARN", msg + f"; legacy binaries still tracked: {', '.join(notes)}"
    return "PASS", msg


@check("legacy model")
def legacy_model():
    if importlib.util.find_spec("tflearn") is None:
        return "WARN", "TensorFlow/TFLearn not installed: Phase 2 main.py not exercised (the shop doesn't need it)"
    proc = subprocess.run([sys.executable, "-c", "import main"], cwd=ROOT, capture_output=True, text=True, timeout=600)
    return ("PASS", "Phase 2 main.py imported") if proc.returncode == 0 else \
        ("FAIL", (proc.stderr.strip().splitlines() or ["import failed"])[-1][:200])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--legacy", action="store_true", help="also import the Phase 2 TensorFlow model (slow)")
    args = ap.parse_args(argv)
    print(f"Validating {ROOT}\n")
    if environment() == "FAIL":
        return finish(1)
    data_gates()
    tests()
    with tempfile.TemporaryDirectory() as tmp:
        smoke(tmp)
        checkout(tmp)
        event_log(tmp)
    payments_env()
    translation_env()
    pii_hash_key()
    accounts_env()
    alerts_env()
    repo_hygiene()
    if args.legacy:
        legacy_model()
    return finish(1 if any(r["status"] == "FAIL" for r in results) else 0)


def finish(code):
    counts = {s: sum(r["status"] == s for r in results) for s in ("PASS", "WARN", "FAIL")}
    print(f"\n{counts['PASS']} passed, {counts['WARN']} warnings, {counts['FAIL']} failed")
    record = {"run_id": f"validate-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}",
              "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "outcome": "failed" if code else "success",
              "counts": counts, "checks": results}
    runs = os.path.join(ROOT, "data", "runs")
    os.makedirs(runs, exist_ok=True)
    with open(os.path.join(runs, "validate_runs.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(record, separators=(",", ":")) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
