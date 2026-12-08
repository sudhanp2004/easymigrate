# Hosted EasyMigrate, phase 2: transfer the infrastructure from the site (2026-12-08)

Phase 1 (`2026-10-28-hosted-report-design.md`) ends at a downloaded zip. Phase 2 lets the
visitor have the site build the Google Cloud resources, and undo them. Direction from Sudhan:
apply directly in the visitor's GCP project, keep the free server awake with pings, include
a Destroy button, and keep "just checking" clearly separate from "really shifting".

## Flow

Steps 1–4 are unchanged (Connect AWS, Scan, Review, Decisions). Step 5 **Finish** asks:

- **Just check / download**: the report and the Terraform zip. Nothing touches Google Cloud.
- **Transfer for me**: a page with four stages, each unlocked by the one before:
  1. **Connect Google Cloud**: visitor enters their GCP project ID; the site creates a service
     account for this session and shows a `gcloud` command granting it roles on that project
     (plus the `gcloud services enable` list); "Test access" checks the grants.
  2. **Plan**: region, database passwords, a job runs `plan` and shows what will be created.
  3. **Apply**: tick "this creates billable resources in project X", press Apply; job log
     streams. The apply is exactly the reviewed plan (fingerprint check, as in the local UI).
  4. **Done**: resources list, and **Destroy**: lists what is in state, optional "also lift
     deletion protection", press-to-confirm; peering clean-up and state-bucket deletion as in
     the CLI `destroy`.

## Access model (no keys, no Google app review)

- One master service account of ours (in a dedicated operator GCP project) holds
  `roles/iam.serviceAccountAdmin` and `roles/iam.serviceAccountTokenCreator` there. Its key is
  a Render environment variable, never stored elsewhere.
- Each workspace gets its own service account `em-<ws8>@<operator>.iam.gserviceaccount.com`.
  The visitor grants *that* account roles on their project, so only that session can act
  there (the GCP equivalent of the AWS external ID: a stranger cannot point our server at
  someone else's project, because the grant is to an account only the owner session can use).
- Roles on the visitor's project: `serviceusage.serviceUsageConsumer`, `storage.admin`,
  `compute.admin`, `cloudsql.admin`, `servicenetworking.networksAdmin`, `container.admin`,
  `iam.serviceAccountUser`. (Same set as the CLI README.)
- Per job the server mints a one-hour access token for the session account and gives
  **only that token** to the OpenTofu subprocess, with a minimal environment (PATH, HOME,
  plugin cache, `GOOGLE_OAUTH_ACCESS_TOKEN`, `GOOGLE_USER_PROJECT_OVERRIDE`,
  `GOOGLE_BILLING_PROJECT`). Server secrets (master key, AWS operator keys, database URL, data
  key) are never in that environment, so even Terraform that misbehaves can only touch the
  visitor's own project. The generator already escapes `${`/`%{` in every string.
- Disconnect/Delete my data deletes the session service account.

## Running the apply

- Same pipeline functions as the CLI (`plan`, `apply`, `destroy`), run in a background job
  thread with injected GCP target and tofu objects. One heavy job at a time per instance
  (`HeavySlots(1)`, 90-minute slot TTL); 10 plans and 10 applies per workspace per day.
- State lives in `gs://<project>-easymigrate-tfstate` in the visitor's project, so a killed
  job loses nothing: re-run Plan then Apply, which reconciles. After a restore the job runs
  `tofu init` first (the `.terraform` directory is not archived: it holds the provider
  binaries). A state lock left by a killed job is force-unlocked once, only when a killed
  job is recorded for this workspace.
- Database passwords are written to `secrets.auto.tfvars.json` by `plan` (it is hashed into
  the plan lock, so it must stay for `apply`); the archive is encrypted; the file is deleted
  after a successful apply. `destroy` writes placeholder values if it is missing.

## Keeping the free server awake

Render's free tier sleeps after 15 minutes without inbound traffic and may restart at any
time. Two pingers, both best effort: the app requests its own public `/api/health` every 10
minutes while it runs (`EASYMIGRATE_SELF_URL`), and a GitHub Actions workflow requests it
every 10 minutes from outside. Neither prevents a restart or an out-of-memory kill: the free
instance has 512 MB, and an apply that includes Cloud SQL or GKE is the likeliest thing to
hit it. The honest fix is Render Starter (~$7/month); the live test records the peak memory.

## Calls made (Sudhan to check)

1. **Per-session service account, not Google sign-in**: no verification review, no keys.
2. **Token-only environment for tofu**: limits what a malicious template could reach.
3. **Passwords kept (encrypted) until apply succeeds**, because the plan lock hashes them.
4. **Destroy can lift deletion protection** only when the visitor ticks it, naming the
   protected resources (CLI behaviour).
5. **Finish page** separates "download" from "transfer"; nothing in "download" needs GCP.
6. The server never deletes data: buckets with objects make destroy fail and say so.
