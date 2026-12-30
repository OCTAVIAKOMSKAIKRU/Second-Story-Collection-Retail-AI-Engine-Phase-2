# When the Second Story domains and Google Workspace arrive: what to prepare

**Status 2026-12-30: a checklist, nothing done.**
- Today the Google Cloud projects belong to a personal Google account, with no organisation above them. Several protections need an organisation, so they can't exist yet.
- Every step here is done by the owner, signed in. None of it needs a key or token pasted anywhere.

## 1. Before the day: decide
- [ ] **The domain(s).** One group domain, with each product on a subdomain, keeps one Workspace and one organisation. For example `shop.`, `homes.`, `finance.`. Separate domains per product are possible, but they need more DNS, mail and certificate work.
- [ ] **Two administrators, not one.** You day to day, plus a break-glass super-admin account. Keep it unused, with a hardware security key, and store its recovery codes offline.
- [ ] **Workspace edition.** Cloud Identity Free is enough for the Google Cloud organisation alone. Workspace adds mail on the domain, which the alert emails want.

## 2. Workspace and the organisation (day 1)
- [ ] **Verify the domain** with the DNS TXT record Google gives you. Verifying creates the Google Cloud **organisation** for that domain.
- [ ] **2-Step Verification enforced** for everyone, and security keys required for admins.
- [ ] **Groups, so access goes to groups, never to individuals.** The names are suggestions:

  | Group | Gets |
  |---|---|
  | `gcp-admins@` | Organisation admin, project owner (2 people) |
  | `billing-admins@` | Billing account administrator |
  | `data-engineers@` | BigQuery and Dataform roles on the warehouse datasets |
  | `analytics-viewers@` | `dataViewer` on marts only |
  | `security-alerts@` | Budget, quota and check alerts land here |

## 3. Move the projects under the organisation
- [ ] Move `gtm-5vw2v855-zgezz` (production: Retail and Home) into the organisation. Console → IAM & Admin → Settings / Migrate. Moving keeps its data, datasets and IAM.
- [ ] **Folders:** `second-story/` → `retail-homes/` for the shared production project and `finance/`. Create the **Finance project inside the organisation from the start**, as the Finance repo's own runbook plans.
- [ ] Move the **billing account** under the organisation, and point budget alerts at `security-alerts@`.
- [ ] Replace each personal-account grant with the matching group. Keep one personal owner until the groups are proven.
- [ ] **Check the GTM link.** The production project's ID suggests it was auto-created with Tag Manager container GTM-5VW2V855. Before moving or cleaning up Tag Manager, confirm that deleting the container doesn't touch the project.

## 4. Organisation policies (only possible once the organisation exists)
- [ ] `iam.disableServiceAccountKeyCreation`: nobody can download a service account key. Our setup uses none (`DATAFORM_GCP_SETUP.md`, `WAREHOUSE_CHECKS.md`).
- [ ] `iam.allowedPolicyMemberDomains` (domain-restricted sharing): only the organisation's own identities can be granted access. Allow-list Google's own service agents first, or the Dataform agent and the Pub/Sub agent break. Test it on one folder.
- [ ] `gcp.resourceLocations`: limit new resources to `africa-south1` (plus `global` for IAM and Secret Manager metadata). Look up the exact value-group name in the console before applying.
- [ ] `iam.automaticIamGrantsForDefaultServiceAccounts`: no automatic Editor grant to default accounts.
- [ ] `storage.uniformBucketLevelAccess` and `storage.publicAccessPrevention`, for any bucket.

## 5. Mail on the domain (the alert emails)
- [ ] MX records for Workspace.
- [ ] **SPF:** `v=spf1 include:_spf.google.com ~all`
- [ ] **DKIM:** generate the key in Admin console → Gmail → Authenticate email, and publish the TXT record.
- [ ] **DMARC:** start with `p=none` and a report address. Move to `quarantine` once reports are clean.
- [ ] An `alerts@` sender account. Set `ALERT_SMTP_USER` and a new app password in both places, as in `docs/alerts/ALERTS.md` ("Moving to Google Workspace"). Revoke the old Gmail app password afterwards.

## 6. The shop on its domain
- [ ] DNS for the shop host, HTTPS only, and HSTS once the certificate is stable.
- [ ] Update `ALLOWED_ORIGINS` and any hard-coded URLs.
- [ ] **Payments:** register the new site, return and notify URLs with Ozow and Peach Payments, then run their sandbox tests again (`docs/payments/`).
- [ ] **WhatsApp Business:** Meta business verification wants the domain and an email on it.
- [ ] **POPIA:** the privacy notice and the Information Officer's contact on the domain. Registration with the Information Regulator is a legal duty; confirm the current process with them or an adviser (this is not legal advice).

## 7. GitHub
- [ ] Give the GitHub organisation's members their domain emails, and keep 2FA required.
- [ ] Workload Identity Federation stays keyed to repository IDs, not names, so nothing breaks. A new Dataform GitHub token (`DATAFORM_GCP_SETUP.md` step 7) is made by an account on the domain.

## What not to do on the day
- Don't delete the old personal account until every project, billing account and group shows another owner.
- Don't turn on domain-restricted sharing for the whole organisation before testing it on one folder.
