# Deploying the hosted EasyMigrate

The hosted version is the read-only free report: visitors connect AWS through a role they
create, scan, review and download the GCP Terraform. Design:
`docs/superpowers/specs/2026-10-28-hosted-report-design.md`.

```
easymigrate-api.onrender.com  Render   render.yaml: FastAPI (easymigrate.web) serving the built
                                       web app (frontend/dist) from the same address
database                      Neon     Postgres; workspaces + encrypted project archives
role template                 S3       deploy/aws/easymigrate-readonly-role.json
```

Site and API share one address so session cookies are first-party (Safari and Firefox drop
cookies sent across sites). The address carries a service name only; a custom domain can be added
later in Render (Settings, Custom Domains) by changing the three https values below.

## One-time setup

1. **Database (Neon).** Create a project and copy its pooled connection string
   (`postgresql://...?sslmode=require`). Tables are created on first start.
2. **Operator AWS identity** (account 538342414628). IAM user `easymigrate-web` with one
   inline policy and an access key:
   ```json
   {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "sts:AssumeRole",
     "Resource": "arn:aws:iam::*:role/EasyMigrateReadOnly-*"}]}
   ```
   The visitor template trusts exactly `arn:aws:iam::538342414628:user/easymigrate-web`. If the
   user is ever deleted and recreated, existing visitor roles stop trusting it (IAM pins the
   user's internal ID); visitors then recreate their stack.
3. **Role template.** `deploy/aws/publish-template.sh <bucket>` prints the template URL.
   Re-run it whenever the template or `docs/aws-scan-policy.json` changes.
4. **Data key.** `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
   Changing it makes every stored workspace unreadable (visitors start again).
5. **Render.** New → Blueprint → this repository. Fill the `sync: false` variables:
   `DATABASE_URL`, `EASYMIGRATE_DATA_KEY`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
   `EASYMIGRATE_CFN_TEMPLATE_URL`. The build also builds the web app, and
   `EASYMIGRATE_STATIC_DIR=frontend/dist` makes the API serve it. `EASYMIGRATE_WEB_ORIGIN`,
   `EASYMIGRATE_API_ORIGIN` and `EASYMIGRATE_SELF_URL` are all the service's own address.

Pushing to `main` redeploys.

## Transfer to Google Cloud (phase 2)

The site can also create the resources itself. It needs one dedicated Google Cloud project that
holds a *session account* per visitor, and a master service account that manages them:

```sh
OPS=easymigrate-ops-XXXXXX   # any unique ID; no billing needed
gcloud projects create $OPS
gcloud services enable iam.googleapis.com iamcredentials.googleapis.com \
  cloudresourcemanager.googleapis.com serviceusage.googleapis.com --project $OPS
gcloud iam service-accounts create em-master --project $OPS
for R in roles/iam.serviceAccountAdmin roles/iam.serviceAccountTokenCreator; do
  gcloud projects add-iam-policy-binding $OPS --condition=None \
    --member=serviceAccount:em-master@$OPS.iam.gserviceaccount.com --role=$R
done
gcloud iam service-accounts keys create master-key.json \
  --iam-account=em-master@$OPS.iam.gserviceaccount.com
```

Set on Render: `EASYMIGRATE_GCP_OPERATOR_PROJECT=$OPS` and `EASYMIGRATE_GCP_MASTER_KEY` = the
whole contents of `master-key.json` (one line). Unset the key to switch transfer off. The key can
mint tokens for every visitor's session account, so keep it only in Render; rotate it with
`keys create` / `keys delete` and update the variable.

Visitors grant their own session account roles on their project (the site shows the commands).
Nothing else of yours is ever in the OpenTofu process: it receives only a one-hour token for that
visitor's account. Applies run one at a time per instance.

**Free tier:** the app pings its own `/api/health` every 10 minutes (`EASYMIGRATE_SELF_URL`) and
`.github/workflows/keepalive.yml` pings it from outside, which keeps it from sleeping. Neither stops
Render restarting the instance, and the free instance has 512 MB: an apply with Cloud SQL or GKE
is the most likely thing to run out of memory. Starter (~$7/month) removes both risks. A job killed
this way loses nothing: the Terraform state is in the visitor's own bucket, so Plan then Create
again continues.

## Sign-in and accounts

Visitors can use the free report without an account; moving things to Google Cloud needs one.
Sign-in is Google and/or GitHub (OAuth); a provider appears only when both its id and secret are
set on Render. Neither needs a review by Google or GitHub for these basic scopes.

**Google:** Cloud console → APIs & Services → Credentials → Create credentials → OAuth client ID,
type *Web application*. Authorised redirect URI:
`https://easymigrate-api.onrender.com/api/auth/callback/google`. First time: set up the OAuth consent
screen (External; scopes `openid`, `email`, `profile`). Set `EASYMIGRATE_GOOGLE_CLIENT_ID` and
`EASYMIGRATE_GOOGLE_CLIENT_SECRET`.

**GitHub:** Settings → Developer settings → OAuth Apps → New OAuth App. Homepage
`https://easymigrate-api.onrender.com`, callback
`https://easymigrate-api.onrender.com/api/auth/callback/github`. Generate a client secret. Set
`EASYMIGRATE_GITHUB_CLIENT_ID` and `EASYMIGRATE_GITHUB_CLIENT_SECRET`.

**Admins:** `EASYMIGRATE_ADMIN_USERS` (comma separated `provider:id`, e.g. `google:1234567890`)
lists the accounts that can read `/api/admin/audit` and `/api/admin/jobs`. They are pinned to the
provider's own id, not an email address, because an address can pass to another person. To find
yours: sign in, open `https://easymigrate-api.onrender.com/api/me` in the same browser and copy
`sign_in_id`.

**Logs and traces:** every request logs one JSON line (time, request id, who, path, status, ms);
the same request id is returned in the `X-Request-Id` header and stored on each audit event. Search
Render's logs by `request_id`. The audit trail and job history live in Postgres
(`audit_events`, `job_history`); there is no table for logs of job output.

**Startup checks:** the server refuses to start in production if `DATABASE_URL`, the data key or an
https origin is missing, or a setting is half-filled, and prints every problem at once.

## Operating it

- Free tiers: the API sleeps after 15 minutes idle and takes up to a minute to wake (the site
  says so). Render Starter (~$7/month) keeps it awake; no code change.
- Workspaces are deleted 7 days after their last activity (hourly cleanup).
- Limits: 10 new sessions per IP per hour, 10 scans per session per day, 2 scans at once.
- Local run: `EASYMIGRATE_WEB_DEV=1 uv run --extra web uvicorn easymigrate.web.app:create_web_app --factory`
  plus `npm --prefix frontend run dev -- --mode hosted` with `VITE_API_BASE=http://127.0.0.1:8000`.

## Seeing how the site is used

Everything is in the database already (tables `users`, `audit_events`, `job_history`). An admin
(see above) can open `https://easymigrate-api.onrender.com/admin` for visitors per day, how far people
get (visited, connected AWS, scanned, downloaded, connected Google Cloud, moved things), where
visitors came from (the linking site, or `?utm_source=` / `?ref=` on a link you post), which
services get scanned, and every account. The same numbers are at `/api/admin/stats?days=30`.
Tag links you post, e.g. `https://easymigrate-api.onrender.com/?utm_source=reddit-r-aws`.
For anything else, query Postgres directly, e.g. `select event, count(*) from audit_events group by 1`.
