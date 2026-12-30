# Dataform in Google Cloud, the service accounts, and hard cost caps

**Status 2026-12-30: written, not run.** This session has no Google Cloud sign-in, so nothing here was created. The API calls were checked against Google's discovery documents (`dataform.googleapis.com` v1, revision 20261213; `serviceusage.googleapis.com` v1beta1). The roles come from Google's Dataform IAM pages, linked at the end.

**Production stays in `gtm-5vw2v855-zgezz`, region `africa-south1`** (decided by Thabang, 2026-12-30). That holds even though the project ID suggests it was made for the GTM-5VW2V855 Tag Manager container.

## How to run it
- Run it in [Cloud Shell](https://shell.cloud.google.com), signed in as the project owner, one block at a time. Nothing is installed on a laptop.
- No key file is made at any step.
- The only secret is the GitHub token. You type it into your own Cloud Shell (step 7). It is never pasted into a chat, an issue or a file.

**Before step 1:** the budget alert in `WAREHOUSE_CHECKS.md` step 1, if it isn't set yet.

## The identities

| Account | Does | Can read | Can write |
|---|---|---|---|
| `retail-dataform-runner` | runs the Dataform build | `ssc_shop_synthetic`, `ssc_retail_raw` | `ssc_retail_core`, `ssc_retail_marts`, `ssc_retail_assertions` |
| `retail-loader` | loads shop exports | nothing | `ssc_retail_raw` |
| `retail-dashboard-reader` | the shop backend's embedded dashboards | `ssc_retail_marts` | nothing |
| `retail-checks-reader` | already designed, in `WAREHOUSE_CHECKS.md` | four datasets | nothing |

- Each account also gets `bigquery.jobUser` on the project, which only lets it run jobs.
- None of them can change IAM, or touch another product's datasets: `homes_*`, `ssc_shop_*` (the other Dataform project), or Finance's project.
- Finance and Home have their own runners in their own repos (`finance-dataform` in the Finance project; Home's `warehouse/`).

## Steps

**1. Project and APIs**

```bash
gcloud config set project gtm-5vw2v855-zgezz
```

```bash
gcloud services enable dataform.googleapis.com secretmanager.googleapis.com bigquery.googleapis.com iam.googleapis.com serviceusage.googleapis.com
```

**2. Check that Dataform is offered in `africa-south1`.** This must print `1`. If it prints `0`, stop: the region choice needs a decision (§ Open points).

```bash
curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" "https://dataform.googleapis.com/v1/projects/gtm-5vw2v855-zgezz/locations" | grep -c '"locationId": "africa-south1"'
```

**3. The three accounts**

```bash
for a in retail-dataform-runner:"Retail Dataform build" retail-loader:"Retail raw loader" retail-dashboard-reader:"Retail dashboards (marts, read-only)"; do gcloud iam service-accounts create "${a%%:*}" --display-name="${a#*:}"; done
```

```bash
for a in retail-dataform-runner retail-loader retail-dashboard-reader; do gcloud projects add-iam-policy-binding gtm-5vw2v855-zgezz --member="serviceAccount:$a@gtm-5vw2v855-zgezz.iam.gserviceaccount.com" --role="roles/bigquery.jobUser" --condition=None; done
```

**4. Dataset rights**, granted on each dataset, never on the project

```bash
SA=gtm-5vw2v855-zgezz.iam.gserviceaccount.com; while read role ds who; do bq query --location=africa-south1 --use_legacy_sql=false "GRANT \`roles/bigquery.$role\` ON SCHEMA \`gtm-5vw2v855-zgezz\`.$ds TO 'serviceAccount:$who@$SA'"; done <<'EOF'
dataViewer ssc_shop_synthetic retail-dataform-runner
dataViewer ssc_retail_raw retail-dataform-runner
dataEditor ssc_retail_core retail-dataform-runner
dataEditor ssc_retail_marts retail-dataform-runner
dataEditor ssc_retail_assertions retail-dataform-runner
dataEditor ssc_retail_raw retail-loader
dataViewer ssc_retail_marts retail-dashboard-reader
EOF
```

**5. The Dataform service agent.** Google's own Dataform identity, which acts as the runner. This prints its email, which looks like `service-<number>@gcp-sa-dataform.iam.gserviceaccount.com`:

```bash
PN=$(gcloud projects describe gtm-5vw2v855-zgezz --format='value(projectNumber)'); curl -s -X POST -H "Authorization: Bearer $(gcloud auth print-access-token)" "https://serviceusage.googleapis.com/v1beta1/projects/$PN/services/dataform.googleapis.com:generateServiceIdentity"; echo
```

**6. Let the agent run the build as the runner, and nothing else.** These are the two roles Google's Dataform IAM page names for a custom service account.

```bash
AGENT="service-$(gcloud projects describe gtm-5vw2v855-zgezz --format='value(projectNumber)')@gcp-sa-dataform.iam.gserviceaccount.com"; for r in roles/iam.serviceAccountTokenCreator roles/iam.serviceAccountUser; do gcloud iam service-accounts add-iam-policy-binding retail-dataform-runner@gtm-5vw2v855-zgezz.iam.gserviceaccount.com --member="serviceAccount:$AGENT" --role="$r"; done
```

**7. The GitHub token, kept in Secret Manager**

7a. **Make the token on GitHub:** Settings → Developer settings → Fine-grained tokens.
- Repository access: **only** `Second-Story-Collection-Retail-AI-Engine-Phase-2`.
- Permission: **Contents**. Google's page asks for read and write; read-only is untested.
- Expiry: 90 days. Put a reminder in your calendar.

7b. **Create the secret.** Dataform accepts only global secrets, so this one is global, with its data held only in `africa-south1`:

```bash
gcloud secrets create retail-dataform-github --replication-policy=user-managed --locations=africa-south1 --labels=product=retail,managed_by=hand
```

7c. **Store the token.** Paste it when the cursor waits. Nothing shows on screen, and it isn't kept in the shell history.

```bash
read -rs GH && printf %s "$GH" | gcloud secrets versions add retail-dataform-github --data-file=- && unset GH
```

7d. **Only the Dataform agent may read it:**

```bash
gcloud secrets add-iam-policy-binding retail-dataform-github --member="serviceAccount:service-$(gcloud projects describe gtm-5vw2v855-zgezz --format='value(projectNumber)')@gcp-sa-dataform.iam.gserviceaccount.com" --role="roles/secretmanager.secretAccessor"
```

**8. The Dataform repository**, linked to GitHub.

- It reads the branch **`dataform-release`**, not `main`. Dataform needs `workflow_settings.yaml` at the top of the branch it reads, and the API has no setting for a folder. Ours is in `dataform/`.
- **CI makes that branch.** The `dataform-release` job (`.github/workflows/tests.yml`) runs `scripts/publish_dataform_release.sh` on every push to main, once the tests and the compile pass. It publishes `dataform/` as the top of the branch: one commit per change, each a fast-forward on the last, and nothing when `dataform/` hasn't changed. Each commit names the main commit it came from.
- **Edit `dataform/` on main only.** A commit made on the release branch itself, for example from a Dataform workspace, is kept in its history, but the next release replaces its files with main's.
- The secret version is the number, not `latest`: the API asks for `projects/*/secrets/*/versions/*`.

```bash
V=$(gcloud secrets versions list retail-dataform-github --filter=state=enabled --sort-by=~createTime --limit=1 --format='value(name)'); PN=$(gcloud projects describe gtm-5vw2v855-zgezz --format='value(projectNumber)'); curl -s -X POST -H "Authorization: Bearer $(gcloud auth print-access-token)" -H "Content-Type: application/json" "https://dataform.googleapis.com/v1/projects/gtm-5vw2v855-zgezz/locations/africa-south1/repositories?repositoryId=retail" -d "{\"displayName\": \"Retail (ssc_retail_*)\", \"serviceAccount\": \"retail-dataform-runner@gtm-5vw2v855-zgezz.iam.gserviceaccount.com\", \"labels\": {\"product\": \"retail\", \"managed_by\": \"hand\"}, \"gitRemoteSettings\": {\"url\": \"https://github.com/OCTAVIAKOMSKAIKRU/Second-Story-Collection-Retail-AI-Engine-Phase-2.git\", \"defaultBranch\": \"dataform-release\", \"authenticationTokenSecretVersion\": \"projects/$PN/secrets/retail-dataform-github/versions/$V\"}}"; echo
```

**9. Compile every night, then run.** Times are SAST: compile at 02:10, run at 02:40. That is after the nightly export and before anyone looks.

```bash
curl -s -X POST -H "Authorization: Bearer $(gcloud auth print-access-token)" -H "Content-Type: application/json" "https://dataform.googleapis.com/v1/projects/gtm-5vw2v855-zgezz/locations/africa-south1/repositories/retail/releaseConfigs?releaseConfigId=nightly" -d '{"gitCommitish": "dataform-release", "cronSchedule": "10 2 * * *", "timeZone": "Africa/Johannesburg"}'; echo
```

```bash
curl -s -X POST -H "Authorization: Bearer $(gcloud auth print-access-token)" -H "Content-Type: application/json" "https://dataform.googleapis.com/v1/projects/gtm-5vw2v855-zgezz/locations/africa-south1/repositories/retail/workflowConfigs?workflowConfigId=nightly" -d '{"releaseConfig": "projects/gtm-5vw2v855-zgezz/locations/africa-south1/repositories/retail/releaseConfigs/nightly", "cronSchedule": "40 2 * * *", "timeZone": "Africa/Johannesburg", "invocationConfig": {"serviceAccount": "retail-dataform-runner@gtm-5vw2v855-zgezz.iam.gserviceaccount.com"}}'; echo
```

**10. Prove it**
1. In the console: BigQuery → Dataform → `retail` → Release configurations → `nightly` → **New compilation**. It must finish with no errors, with 5 tables and 20 assertions (CI printed the same on 2026-12-30; console counts can also include source declarations).
2. Workflow configurations → `nightly` → **Execute**.
3. Run `db/bigquery/qa/retail_dataform_checks.sql`. Every check must read `PASS`.

**To undo:** delete the repository `retail` (its configs go with it), the secret `retail-dataform-github`, the three accounts, and revoke the token on GitHub.

## Hard cost caps

**Status: set by Thabang** (reported 2026-12-30). The amounts aren't recorded in any of the three repos, and this session can't read GCP quota settings, so they are not verified here. Write the amounts below when convenient; they aren't secret.

What BigQuery can and cannot cap (Google's docs, checked 2026-12-30):

| Cap | Exists? | How |
|---|---|---|
| Per dataset | **No** | No such setting exists. A dataset is capped through who can read it (below). |
| Per product | **Yes, by identity** | The per-user daily quota applies to each user **and each service account** separately. Each product's accounts can read only that product's datasets, so their quota caps that product's work. |
| A different limit per product | Only with one query project per product | Inside one project the per-user limit is the same for every identity. For different limits, each product runs its jobs from its own project (data stays here). Not needed now. |
| Whole project | **Yes** | `Query usage per day`. The default is 200 TiB, which is no protection. |
| One query | **Yes** | `maximumBytesBilled`: the query is refused, at no charge, if it would bill more. The checks job has it (1 GiB). The dashboard endpoint must have it. Dataform has no such setting, so its cap is its account's daily quota. |
| Storage | **No** | Budget alerts only, and they warn; they don't stop anything. |

Points to keep in mind:
- The quotas cover on-demand queries only, and Google calls them approximate, not exact.
- They reset at midnight Pacific time, which is 09:00 or 10:00 SAST.
- A capped job fails with `quotaExceeded`, so the daily checks email shows it.

**Proposed numbers.** These are yours to change; today a full build and the checks each bill well under 1 GiB.
- **Per user per day: 10 GiB.** This also caps you in the console.
- **Project per day: 50 GiB.** The project cap always wins.

**Where to set them:** console → IAM & Admin → Quotas & System Limits → search `BigQuery API` and `Query usage per day`. There are two rows: per project, and per user. Select each → Edit.

## Open points (yours to decide)
1. ~~How the `dataform-release` branch is made.~~ **Decided 2026-12-30: a CI job** (option a), as step 8 describes. Only that job has `contents: write`. It uses `git commit-tree` rather than `git subtree split`, so each run handles one commit instead of replaying history. The branch first appears at the first push to main after this change.
2. **If `africa-south1` isn't offered (step 2):** Dataform's own region can differ from the data's. The build still runs in `africa-south1` from `workflow_settings.yaml`. Choosing another Dataform region would store code and compilation metadata outside South Africa. Your call under POPIA.
3. **The no-keys policy.** `iam.disableServiceAccountKeyCreation` is an organisation policy, and this project has no organisation yet. See `DOMAINS_AND_WORKSPACE.md`.
4. **Where `retail-loader` and `retail-dashboard-reader` sign in from** depends on where the shop is hosted. Use Workload Identity Federation, like the checks reader, or an account attached to Cloud Run. Never a key.

## Sources
- Dataform IAM, service agent and custom accounts: [Control access with IAM](https://docs.cloud.google.com/dataform/docs/access-control), [Required access](https://docs.cloud.google.com/dataform/docs/required-access), [Strict act-as mode](https://cloud.google.com/dataform/docs/strict-act-as-mode)
- Git token in Secret Manager, global secrets only, the agent as accessor: [Connect to a third-party Git repository](https://docs.cloud.google.com/dataform/docs/connect-repository)
- Repository fields: [REST: projects.locations.repositories](https://docs.cloud.google.com/dataform/reference/rest/v1/projects.locations.repositories)
- Quotas: [Create custom query quotas](https://docs.cloud.google.com/bigquery/docs/custom-quotas), [Quotas and limits](https://docs.cloud.google.com/bigquery/quotas), [Estimate and control costs](https://docs.cloud.google.com/bigquery/docs/best-practices-costs)
