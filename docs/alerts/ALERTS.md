# Shop alerts: setup for Thabang and Kamo

The shop emails both of you when something needs a person. Urgent alerts arrive straight away; everything
else arrives in one digest each morning, even when all is clear. If the digest stops arriving, the checks
stopped running.

The same four steps are on the staff page at <http://127.0.0.1:5000/ops/alerts> while the shop is running.
That page shows which settings are present and sends a test email. It never shows or accepts the password.

## What you'll hear about

| Area | Urgent (email now) | Daily digest |
|---|---|---|
| Security | A payment notification failed its signature check; repeated wrong staff keys on the alerts page | |
| Payments | A confirmed payment couldn't be applied (amount differs, or the order wasn't awaiting payment) | Unpaid orders holding items for 24+ hours; payments pending for 48+ hours |
| Orders | | Paid orders not sent after 2 days; returned pieces waiting for a decision, or not back after 7 days |
| Data | Personal data in the event log; the event log doesn't balance; logged orders missing from the database | Assistant handing off more than 30% of questions, or unsure more than 40% of the time (once there are 20+ questions); unknown pages; quarantined log lines |
| GitHub | Shop tests or the bot training ("Train and Deploy Second Story Bot") failed on main; the nightly build check failed | |

Each urgent rule emails at most once an hour (`ALERT_COOLDOWN_MINUTES`). Repeats are still recorded.
Every alert is written to `data/alerts/alerts.jsonl` before any email is sent. The folder is ignored by git.

**What an email contains:** the rule, counts, order ids and what to do first. Never a customer's name,
email address or phone number. Every text field passes the same scrubber as the event log (standard S6).

## Step 1 · Recipients

`ALERT_TO` is a comma-separated list: both of your addresses.

## Step 2 · Connect Gmail

1. On the Google account that will send alerts, turn on 2-Step Verification.
2. In that account, under Security, create an app password called "Second Story shop". Use it only here,
   and never use the account's own password.
3. On the computer that runs the shop, in PowerShell:

   ```powershell
   setx ALERT_TO "thabang@example.com,kamo@example.com"
   setx ALERT_SMTP_USER "alerts-sender@gmail.com"
   setx ALERT_SMTP_PASSWORD "the 16-letter app password"
   ```

   `setx` saves the values for your Windows user. Open a new PowerShell window and restart the shop to pick
   them up. The password is stored in plain text in your Windows user profile, like any environment
   variable: keep the laptop locked.
4. For GitHub Actions, add the same three as repository secrets (Settings → Secrets and variables →
   Actions), or from a terminal with the GitHub CLI, which prompts for each value without showing it:

   ```bash
   gh secret set ALERT_TO
   gh secret set ALERT_SMTP_USER
   gh secret set ALERT_SMTP_PASSWORD
   ```

Never paste the app password into chat, email, Notion or a commit. If it leaks, delete it in the Google
account and create a new one.

**Moving to Google Workspace (from January 2027):** set `ALERT_SMTP_USER` to the Workspace address, create an
app password on that account, and update the secret in both places. The server (`smtp.gmail.com:587`) stays
the same. A Workspace admin can turn off app passwords for the domain, so check that setting first.

## Step 3 · Schedule the data checks

The shop raises payment and security alerts itself, while it runs. The data checks read the orders database
and the event log, which live on the computer running the shop, so they're scheduled there. GitHub can't see
that data.

In PowerShell, with your own paths (the staff page prints them for you):

```powershell
$py = "C:\path\to\shop\.venv\Scripts\python.exe"
$dir = "C:\path\to\shop"
$hourly = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Hours 1)
$run = New-ScheduledTaskAction -Execute $py -Argument "scripts\alerts_check.py" -WorkingDirectory $dir
Register-ScheduledTask -TaskName "Second Story alerts (hourly)" -Action $run -Trigger $hourly
$daily = New-ScheduledTaskTrigger -Daily -At 7:30am
$run = New-ScheduledTaskAction -Execute $py -Argument "scripts\alerts_check.py --digest" -WorkingDirectory $dir
Register-ScheduledTask -TaskName "Second Story alerts (daily digest)" -Action $run -Trigger $daily
```

These tasks run only while the laptop is on and you're signed in. That's fine for the demo, but not for a live
shop: once the shop is hosted, run the same two commands on the host.

To see what would be sent without sending anything:

```powershell
.venv\Scripts\python scripts\alerts_check.py --dry-run
```

## Step 4 · Send a test

Use **Send a test email** on the staff page, or `.venv\Scripts\python scripts\alerts_check.py --test`. On
GitHub, go to Actions → Shop alerts → Run workflow → `send-test-email`. That run fails if the secrets are
missing or Gmail refuses them. The first email may land in spam: mark it "Not spam".

## GitHub Actions (`.github/workflows/alerts.yml`)

- **Shop tests or the bot training fail on main:** emails both of you with the run link and which workflow failed.
- **Nightly at 05:17 SAST:** runs `scripts/validate_local.py` and emails you if it fails.
- **Once a day:** runs the warehouse checks in BigQuery and emails you on a problem. Off until it is set up: [WAREHOUSE_CHECKS.md](../data/WAREHOUSE_CHECKS.md).
- **Run workflow:** `send-test-email`, `nightly-check`, `warehouse-checks` or `warehouse-self-test`, on demand.

Scheduled and `workflow_run` triggers only start once this file is on `main`. Without the secrets, the
failure job writes a warning in the run instead of emailing.

## Opening the staff page from another computer

By default `/ops/alerts` answers only on the computer running the shop. Requests that come through a proxy
are not treated as local. To open it from elsewhere, set a long random `OPS_KEY` and sign in with it. Five
wrong keys in 15 minutes lock that address out and send an urgent alert.

## If something goes wrong

| The page or run says | Do this |
|---|---|
| Gmail refused the login | `ALERT_SMTP_PASSWORD` must be an app password, and 2-Step Verification must be on. |
| Couldn't reach Gmail | Check the internet connection; some networks block port 587. |
| Logged: alerts not set up | Finish steps 1 and 2, then open a new window and restart the shop. |
| No digest this morning | Check Task Scheduler: the laptop may have been off, or the task disabled. |

## Weekly operations report

Every Monday morning, one email covers the week before (Monday to Sunday, South African time):
- **Sales:** net takings, paid orders and refunds, compared with the week before.
- **Stock:** sell-through, days to sell, stock by age with price-review candidates, Grade A vs B, and category.
- **Delivery and payments:** the PAXI, Postnet, Courier Guy and Cape Town hand-delivery mix, and payment success by provider.
- **Shoppers:** the funnel from visit to order, and how the assistant did.

The staff page <http://127.0.0.1:5000/ops/report> shows the same report for any week, plus the assistant's top
unanswered questions. Email leaves those out because they're shoppers' own words. Definitions are at the top of
`store/reporting.py`. The report opens the orders database read-only.

```powershell
.venv\Scripts\python scripts\ops_report.py                 # last complete week, printed
.venv\Scripts\python scripts\ops_report.py --week 2026-12-09
.venv\Scripts\python scripts\ops_report.py --email         # send it to ALERT_TO
```

Schedule it beside the alert checks (same `$py` and `$dir` as above):

```powershell
$monday = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At 7:45am
$run = New-ScheduledTaskAction -Execute $py -Argument "scripts\ops_report.py --email" -WorkingDirectory $dir
Register-ScheduledTask -TaskName "Second Story weekly report" -Action $run -Trigger $monday
```

Like the data checks, it reads data on the computer running the shop, so GitHub Actions doesn't run it.

## Not built yet

- A Notion "Shop alerts" database for triage (New, Investigating, Resolved, owner): planned as a second
  channel in a follow-up.
- Fulfilment data (dispatched and delivered dates) for delivery times (step 3 of the plan). Refunds now come
  from the refund flow; a returns policy is still unwritten.
