# Daily warehouse checks: setup and what to do when they fail

**Status:** code only. Nothing here has been created in Google Cloud, and the job is skipped until step 4 is done.

Once a day GitHub Actions runs `db/bigquery/qa/retail_dataform_checks.sql` in BigQuery and emails `ALERT_TO` if any of
the 20 checks says `FAIL` or `NOT TESTED`, a check is missing, the paid totals disagree, or the query can't run. On
Mondays it also emails that all is well: if that email stops, the job has stopped.

- **It only reads.** It never rebuilds a table. The data is still loaded and built by hand.
- **No key is stored.** Google accepts the run's own GitHub identity, from this repository's `main` branch only.
- **The logs are public**, like the repository. They hold check names, counts and error codes, never rows.
- **Cost:** about 160 MiB billed per run, about 5 GiB a month. A run above 1 GiB is refused at no charge.
- **Timing:** it shares the nightly schedule (05:17 SAST). GitHub has started that job between 09:00 and 14:30 UTC, so
  treat it as "once a day", not as an urgent alarm.

## Setup (once, by someone who administers the Google Cloud project)
Use [Cloud Shell](https://shell.cloud.google.com), so nothing is installed or saved on a laptop. Run the steps in order.

**1. Budget first.** In the console: Billing → Budgets & alerts, alerts at 50, 90 and 100%. You choose the amount.

**2. The reader: an account that can run queries and read four datasets.**

```bash
gcloud config set project gtm-5vw2v855-zgezz
```

```bash
gcloud services enable iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com cloudresourcemanager.googleapis.com
```

```bash
gcloud iam service-accounts create retail-checks-reader --display-name="Retail warehouse checks (read-only)"
```

```bash
gcloud projects add-iam-policy-binding gtm-5vw2v855-zgezz --member="serviceAccount:retail-checks-reader@gtm-5vw2v855-zgezz.iam.gserviceaccount.com" --role="roles/bigquery.jobUser" --condition=None
```

```bash
for d in ssc_shop_synthetic ssc_retail_core ssc_retail_marts ssc_retail_assertions; do
  bq query --location=africa-south1 --use_legacy_sql=false "GRANT \`roles/bigquery.dataViewer\` ON SCHEMA \`gtm-5vw2v855-zgezz\`.$d TO 'serviceAccount:retail-checks-reader@gtm-5vw2v855-zgezz.iam.gserviceaccount.com'"
done
```

**3. Let this repository's `main` branch sign in as the reader.** `962157860` is this repository's GitHub id. An id can't
be reused by someone else; a name can.

```bash
gcloud iam workload-identity-pools create github --location=global --display-name="GitHub Actions"
```

```bash
gcloud iam workload-identity-pools providers create-oidc retail-ai-engine --location=global --workload-identity-pool=github \
  --issuer-uri="https://token.actions.githubusercontent.com/" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository_id=assertion.repository_id" \
  --attribute-condition="assertion.repository_id=='962157860' && assertion.ref=='refs/heads/main' && assertion.event_name in ['schedule','workflow_dispatch']"
```

```bash
gcloud iam service-accounts add-iam-policy-binding retail-checks-reader@gtm-5vw2v855-zgezz.iam.gserviceaccount.com \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/$(gcloud projects describe gtm-5vw2v855-zgezz --format='value(projectNumber)')/locations/global/workloadIdentityPools/github/attribute.repository_id/962157860"
```

**4. Turn the job on.** This prints the provider name:

```bash
gcloud iam workload-identity-pools providers describe retail-ai-engine --location=global --workload-identity-pool=github --format='value(name)'
```

On GitHub, under Settings → Secrets and variables → Actions → **Variables**, add two (they are names, not secrets):
- `GCP_WIF_PROVIDER`: the line printed above, starting with `projects/`.
- `GCP_CHECKS_SA`: `retail-checks-reader@gtm-5vw2v855-zgezz.iam.gserviceaccount.com`

**5. Prove it.** Actions → Shop alerts → Run workflow, on `main`, one at a time:
1. `send-test-email`: the email settings work.
2. `warehouse-self-test`: a drill. It ends red on purpose, and the alert email must arrive.
3. `warehouse-checks`: the real run. It must end green with 20 checks on `PASS`.

**To switch it off:** delete the variable `GCP_WIF_PROVIDER`. **To remove the access:** delete the service account
`retail-checks-reader` and the pool `github`.

## When the email arrives
| It says | Do this |
|---|---|
| `FAIL` | Open the view of that name in `ssc_retail_assertions`: it lists the rows. For `…_uniqueKey` and `…_rowConditions`, the view is named after the table. |
| `NOT TESTED` | A table the check reads is empty. Was a load missed? |
| `BigQuery: HTTP 404, notFound` | A table or view is gone. The synthetic tables expire on 13 February 2027: export and load them again, or point the project at real exports. |
| `BigQuery: HTTP 403, accessDenied` | The reader lost a grant: repeat step 2. |
| `bytesBilledLimitExceeded` | The query would bill more than 1 GiB. Find out why it grew before raising the cap. |
| `Google sign-in` or `service account` | The provider, its condition or the variables changed: compare with steps 3 and 4. |
