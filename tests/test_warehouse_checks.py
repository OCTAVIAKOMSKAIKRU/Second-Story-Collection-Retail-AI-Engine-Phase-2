"""The daily warehouse job: what counts as a problem, who is told, and what must never be printed.

Nothing here reaches Google or a mail server. The query's answer is made up, in the shape BigQuery's API returns."""
import io
import json
import re
import urllib.error
from datetime import datetime, timezone
from urllib.parse import unquote

import pytest

from scripts import warehouse_checks as job
from store.alerts import AlertConfig, Notifier

COLUMNS = ["kind", "chk", "violations", "checked", "unit", "status", "result", "value"]
GITHUB = {"GCP_WIF_PROVIDER": "projects/1/locations/global/workloadIdentityPools/github/providers/retail",
          "GCP_CHECKS_SA": "reader@example.com", "ACTIONS_ID_TOKEN_REQUEST_URL": "https://github.example/token?v=1",
          "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "SECRET-request"}
MONDAY, TUESDAY = datetime(2026, 12, 28, 9, tzinfo=timezone.utc), datetime(2026, 12, 29, 9, tzinfo=timezone.utc)


def good_rows():
    rows = [["check", f"check_{i}", "0", "3", "orders", "PASS", "", None] for i in range(job.EXPECTED_CHECKS)]
    rows += [["readable", "core columns without description", "0", "54", "columns", "PASS", "", None]]
    return rows + [["fact", name, None, None, None, None, None, "1840"] for name in job.PAID_FACTS]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The job with a fake Google and an outbox. w.rows is what BigQuery answers; w.calls is what it was asked."""
    class World:
        rows, calls, outbox, fail = good_rows(), [], [], None

        def run(self, *args, env=GITHUB, now=TUESDAY):
            config = AlertConfig(to=["a@example.com"], user="s@example.com", password="x")
            notifier = Notifier(config, str(tmp_path), sender=self.outbox.append)
            return job.main(list(args), env=env, notifier=notifier, now=now)

    w = World()
    w.calls, w.outbox = [], []

    def urlopen(request, timeout):
        body = json.loads(request.data) if request.data else None
        w.calls.append((request.full_url, body, request.get_header("Authorization")))
        if w.fail and w.fail[0] in request.full_url:
            raise urllib.error.HTTPError(request.full_url, w.fail[1], "", {}, io.BytesIO(w.fail[2].encode()))
        if "github.example" in request.full_url:
            answer = {"value": "SECRET-identity"}
        elif "sts." in request.full_url:
            answer = {"access_token": "SECRET-federated"}
        elif "iamcredentials." in request.full_url:
            answer = {"accessToken": "SECRET-access"}
        else:
            answer = {"jobComplete": True, "schema": {"fields": [{"name": c} for c in COLUMNS]},
                      "rows": [{"f": [{"v": v} for v in row]} for row in w.rows]}
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr(job.urllib.request, "urlopen", urlopen)
    return w


def body(message):
    return message.get_content()


def test_all_clear_sends_nothing_except_on_mondays(world):
    assert world.run("--weekly") == 0 and world.outbox == []
    assert world.run("--weekly", now=MONDAY) == 0
    assert len(world.outbox) == 1 and "Weekly" in world.outbox[0]["Subject"]


@pytest.mark.parametrize("change, expected", [
    (lambda r: r[0].__setitem__(slice(2, 6), ["2", "3", "orders", "FAIL"]), "check_0: FAIL, 2 of 3"),
    (lambda r: r[0].__setitem__(slice(2, 6), ["0", "0", "orders", "NOT TESTED"]), "check_0: NOT TESTED, 0 of 0"),
    (lambda r: r[job.EXPECTED_CHECKS].__setitem__(5, "FAIL"), "core columns without description: FAIL"),
    (lambda r: r.pop(0), "19 checks ran, expected 20"),
    (lambda r: r.clear(), "0 checks ran, expected 20"),
    (lambda r: r[-1].__setitem__(7, "1839"), "paid totals disagree"),
    (lambda r: r[-1].__setitem__(7, None), "paid totals disagree"),
    (lambda r: r[0].pop(), "unexpected answer"),
    (lambda r: r[-1].__setitem__(7, "not a number"), "unexpected answer: ValueError"),
])
def test_every_problem_is_emailed_and_fails_the_run(world, change, expected, capsys):
    change(world.rows)
    if expected == "unexpected answer":
        world.rows = [["check"]]   # a row in a shape we don't know
    assert world.run("--weekly", now=MONDAY) == 1
    assert len(world.outbox) == 1 and "Weekly" not in world.outbox[0]["Subject"]
    assert expected in " ".join(body(world.outbox[0]).split())
    assert expected in capsys.readouterr().out


@pytest.mark.parametrize("fail, expected", [
    (("github.example", 403, "{}"), "GitHub identity: HTTP 403, no reason given"),
    (("sts.", 400, '{"error": "invalid_grant", "error_description": "SECRET-identity"}'), "Google sign-in: HTTP 400, invalid_grant"),
    (("iamcredentials.", 403, '{"error": {"status": "PERMISSION_DENIED"}}'), "service account: HTTP 403, PERMISSION_DENIED"),
    (("bigquery.", 404, '{"error": {"message": "SECRET-row", "errors": [{"reason": "notFound"}]}}'), "BigQuery: HTTP 404, notFound"),
    (("bigquery.", 500, "<html>SECRET</html>"), "BigQuery: HTTP 500, no reason given"),
])
def test_a_run_that_cannot_check_is_a_problem_and_leaks_nothing(world, fail, expected, capsys):
    world.fail = fail
    assert world.run() == 1
    printed = capsys.readouterr().out
    assert expected in printed and expected in " ".join(body(world.outbox[0]).split())
    assert "SECRET" not in printed + body(world.outbox[0])


def test_sign_in_and_query_are_what_google_expects(world, capsys):
    assert world.run() == 0
    identity, sts, account, query = world.calls
    assert unquote(identity[0]).endswith("&audience=https://iam.googleapis.com/" + GITHUB["GCP_WIF_PROVIDER"])
    assert sts[1]["audience"] == "//iam.googleapis.com/" + GITHUB["GCP_WIF_PROVIDER"] and sts[2] is None
    assert account[0].endswith("/serviceAccounts/reader%40example.com:generateAccessToken")
    assert query[1]["maximumBytesBilled"] == str(1024 ** 3) and query[1]["useLegacySql"] is False
    assert query[1]["location"] == "africa-south1" and query[2] == "Bearer SECRET-access"
    assert "SECRET" not in capsys.readouterr().out


def test_not_set_up_is_said_plainly_and_a_token_by_hand_skips_sign_in(world, capsys):
    assert world.run("--dry-run", env={}) == 1 and world.outbox == []
    assert "sign-in: not set up" in capsys.readouterr().out
    assert world.run("--dry-run", env={"BQ_ACCESS_TOKEN": "t"}) == 0 and len(world.calls) == 1


def test_the_drill_emails_without_a_query(world):
    assert world.run("--self-test") == 1
    assert world.calls == [] and "drill" in body(world.outbox[0])


def test_an_email_that_cannot_be_sent_fails_the_run(tmp_path, world):
    silent = Notifier(AlertConfig(), str(tmp_path / "x"))
    assert job.main(["--weekly"], env=GITHUB, notifier=silent, now=MONDAY) == 1


def test_the_sql_is_read_only_and_has_the_expected_checks():
    sql = re.sub(r"--.*", "", open(job.SQL_FILE, encoding="utf-8").read())
    checks = sql[sql.index("WITH checks AS"):sql.index("readable AS")]
    assert checks.count("ssc_retail_assertions.") == job.EXPECTED_CHECKS
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE|GRANT)\b", sql)


def test_the_workflow_job_is_off_until_set_up_and_only_it_can_sign_in():
    text = open(job.ROOT + "/.github/workflows/alerts.yml", encoding="utf-8").read()
    jobs = dict(re.findall(r"(?ms)^  ([a-z-]+):\n(.*?)(?=^  [a-z-]+:\n|\Z)", text[text.index("\njobs:"):]))
    assert [name for name, spec in jobs.items() if "id-token: write" in spec] == ["warehouse-checks"]
    assert "vars.GCP_WIF_PROVIDER != ''" in jobs["warehouse-checks"]
