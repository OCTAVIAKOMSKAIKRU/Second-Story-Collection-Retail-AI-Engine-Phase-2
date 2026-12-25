"""Run the retail warehouse checks in BigQuery (read-only) and email the team if anything is wrong.

    python scripts/warehouse_checks.py               # run, print, email on a problem (GitHub Actions does this daily)
    python scripts/warehouse_checks.py --weekly      # the same, and on Mondays also email that all is well
    python scripts/warehouse_checks.py --dry-run     # run and print; send nothing
    python scripts/warehouse_checks.py --self-test   # no query: pretend one check failed, to prove the email arrives

It runs db/bigquery/qa/retail_dataform_checks.sql, the same query a person runs after a build. A problem is any
check that says FAIL or NOT TESTED, a missing check, paid totals that disagree, or a query that can't run.

Sign-in, never a stored key:
- on GitHub, GCP_WIF_PROVIDER and GCP_CHECKS_SA say who to sign in as (docs/data/WAREHOUSE_CHECKS.md);
- by hand, set BQ_ACCESS_TOKEN to the output of `gcloud auth print-access-token`.

The repository is public, so its logs are too: only check names, counts and error codes are printed, never rows,
tokens or the text of a BigQuery error (it can quote data). Exit code 1 on a problem.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from store.alerts import notifier_from_env  # noqa: E402

PROJECT, LOCATION = "gtm-5vw2v855-zgezz", "africa-south1"
SQL_FILE = os.path.join(ROOT, "db", "bigquery", "qa", "retail_dataform_checks.sql")
MAX_BYTES_BILLED = 1024 ** 3  # 1 GiB; a run bills about 160 MiB. Above the cap BigQuery refuses, at no charge
EXPECTED_CHECKS = 20          # rows of kind 'check'; tests/test_warehouse_checks.py keeps it equal to the SQL
PAID_FACTS = ("paid_zar (users)", "paid_zar (payments)", "paid_zar (dashboard)")
SAST = timezone(timedelta(hours=2))


class CheckError(Exception):
    """The checks couldn't run. The text is safe to print: a step and a code only."""


def call(step, url, body=None, bearer=None):
    headers = {"Content-Type": "application/json"}
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    request = urllib.request.Request(url, headers=headers, data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        try:
            error = json.load(e).get("error")
            reason = error if isinstance(error, str) else (error.get("errors") or [{}])[0].get("reason") or error.get("status")
        except (ValueError, AttributeError):
            reason = None
        reason = reason if re.fullmatch(r"[A-Za-z_]{1,40}", str(reason or "")) else "no reason given"
        raise CheckError(f"{step}: HTTP {e.code}, {reason}") from None
    except (OSError, ValueError):
        raise CheckError(f"{step}: no usable answer") from None


def access_token(env):
    """A BigQuery token: given by hand, or GitHub's identity token swapped for a short-lived Google one."""
    if env.get("BQ_ACCESS_TOKEN"):
        return env["BQ_ACCESS_TOKEN"]
    provider, account = env.get("GCP_WIF_PROVIDER"), env.get("GCP_CHECKS_SA")
    url, request_token = env.get("ACTIONS_ID_TOKEN_REQUEST_URL"), env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not (provider and account and url and request_token):
        raise CheckError("sign-in: not set up (docs/data/WAREHOUSE_CHECKS.md)")
    audience = urllib.parse.quote(f"https://iam.googleapis.com/{provider}", safe="")
    identity = call("GitHub identity", f"{url}&audience={audience}", bearer=request_token)["value"]
    federated = call("Google sign-in", "https://sts.googleapis.com/v1/token", {
        "grantType": "urn:ietf:params:oauth:grant-type:token-exchange",
        "audience": f"//iam.googleapis.com/{provider}",
        "scope": "https://www.googleapis.com/auth/cloud-platform",
        "requestedTokenType": "urn:ietf:params:oauth:token-type:access_token",
        "subjectTokenType": "urn:ietf:params:oauth:token-type:jwt",
        "subjectToken": identity})["access_token"]
    return call("service account", "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
                f"{urllib.parse.quote(account)}:generateAccessToken",
                {"scope": ["https://www.googleapis.com/auth/bigquery"], "lifetime": "600s"}, federated)["accessToken"]


def run_query(token):
    with open(SQL_FILE, encoding="utf-8") as f:
        sql = f.read()
    answer = call("BigQuery", f"https://bigquery.googleapis.com/bigquery/v2/projects/{PROJECT}/queries", {
        "query": sql, "useLegacySql": False, "location": LOCATION, "timeoutMs": 60000, "jobTimeoutMs": "60000",
        "maximumBytesBilled": str(MAX_BYTES_BILLED),
        "labels": {"product": "retail", "layer": "checks", "repo": "retail-ai-engine"}}, token)
    if not answer.get("jobComplete") or answer.get("errors"):
        raise CheckError("BigQuery: the query didn't finish")
    names = [c["name"] for c in answer["schema"]["fields"]]
    return [dict(zip(names, (cell["v"] for cell in row["f"]))) for row in answer.get("rows", [])]


def problems(rows):
    """Plain sentences for everything wrong; empty means all is well."""
    out = [f"{r['chk']}: {r['status']}, {r['violations']} of {r['checked']}"
           for r in rows if r["kind"] != "fact" and r["status"] != "PASS"]
    checks = {r["chk"] for r in rows if r["kind"] == "check"}
    if len(checks) != EXPECTED_CHECKS:
        out.append(f"{len(checks)} checks ran, expected {EXPECTED_CHECKS}")
    paid = {r["chk"]: r["value"] for r in rows if r["chk"] in PAID_FACTS}
    if len(paid) != len(PAID_FACTS) or None in paid.values() or len(set(map(float, paid.values()))) != 1:
        out.append("paid totals disagree between buyers, payments and the dashboard")
    return out


def main(argv=None, env=None, notifier=None, now=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--weekly", action="store_true")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    env = os.environ if env is None else env

    rows = []
    if args.self_test:
        found = ["self-test: this is a drill, no check really failed"]
    else:
        try:
            rows = run_query(access_token(env))
            found = problems(rows)
        except CheckError as e:
            found = [str(e)]
        except Exception as e:  # an answer in an unexpected shape must still reach a person
            rows, found = [], [f"unexpected answer: {type(e).__name__}"]
    for r in rows:
        if r["kind"] != "fact":
            print(f"{r['status']:10} {r['chk']}: {r['violations']} of {r['checked']}")
    for p in found:
        print(f"PROBLEM    {p}")
    if not found:
        print("all clear")
    if args.dry_run:
        return 1 if found else 0

    notifier = notifier or notifier_from_env(ROOT)
    notifier.synchronous = True
    run_url = env.get("RUN_URL") or "run by hand"
    if found:
        sent = notifier.raise_alert("warehouse_checks_failed", f"{len(found)} problem(s) in the retail warehouse",
                                    {"problems": found, "run": run_url}, source="warehouse")
    elif args.weekly and (now or datetime.now(SAST)).astimezone(SAST).weekday() == 0:
        sent = notifier.send_report("Weekly: the warehouse checks are running",
                                    f"All {EXPECTED_CHECKS} retail warehouse checks passed today.\n\nYou get this every "
                                    f"Monday. If it stops, the daily job has stopped: see docs/data/WAREHOUSE_CHECKS.md.\n\n"
                                    f"{run_url}", source="warehouse")
    else:
        return 0
    print(f"email: {sent['outcome']}")
    return 1 if found or sent["outcome"] != "sent" else 0


if __name__ == "__main__":
    sys.exit(main())
