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
  key) are never in that environment. The generator escapes `${`/`%{` in every string.
- **The state bucket is the visitor's, so the state is untrusted input.** `tofu init` installs
  every provider the *state* names, so a crafted state could name a provider of the visitor's own
  and run it on our server beside the master key (found in the security review). OpenTofu is
  therefore started with a CLI config that lets it install `hashicorp/google` only
  (`provider_installation { direct { include = [...] } }`); verified: Google installs, a foreign
  provider fails to install. **Residual risk:** OpenTofu and the Google provider still run as the
  server's own OS user, so a vulnerability in either would reach the server's environment. A
  separate user or container for OpenTofu is the next hardening step (it needs a Docker deploy on
  Render, not the native Python runtime).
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

## Added after the security review (2026-12-08)

- **Undo is always reachable once an apply was attempted.** `has_resources` = an apply started
  and no destroy has succeeded since, so a half-finished apply keeps the Undo button; `connect`,
  `disconnect` and "Delete my data" refuse (or ask, with `force`) while it holds, and all of
  `connect`/`disconnect` refuse while a job runs.
- **An apply attempt consumes the plan.** The saved plan holds database passwords in plain
  text, and after a partial apply it is stale anyway, so the plan, its lock and the passwords file
  are deleted whether the apply succeeded or failed. The apply also checks that the plan was made
  for the project the session is connected to.
- **Heavy-job limits:** 120 per hour across the server, 10 plans and 10 applies per workspace per
  day, 30 inspects and 30 destroys per workspace per day; OpenTofu is killed after 75 minutes
  (the slot lives 90) and the slot is freed if a job cannot start. Connecting needs a finished
  scan (a session account is created per connect) and is limited to 20 a day; access checks to
  100 a day.
- **Force-unlock only releases a lock that looks like a lock** (id matches `[0-9A-Za-z-]{8,64}`)
  **and is at least ten minutes old**, so a lock held by a live run on another instance is left.
- **Destroy:** retried twice by itself on a lost connection (a destroy is safe to repeat), and it
  accepts the resources still in the state if they are all on the list the visitor approved. The
  state bucket is deleted only if resources were confirmed and destroyed in that job.
- Plan resources are listed with what happens to each (creates were missing).

## Known limits

- A **create whose answer is lost** (`http2: client connection lost` mid-apply, seen repeatedly
  from a home network in the live tests) leaves a resource in Google Cloud that OpenTofu has no
  record of. A retry then fails with "already exists" and a destroy fails because the resource
  still uses a subnet. The site says so in plain words and the visitor deletes that one resource
  in the console. Automatic import of such resources was considered and left out for now.
- Render's free instance has 512 MB. The largest single OpenTofu/provider process in the live
  tests was about 175 MB for 8 resources; an apply with Cloud SQL or GKE has not been measured.
- Not done: bucket-name squatting check (projectNumber), process isolation for OpenTofu (above).

## Live test (2026-12-08)

Real AWS scan (read-only role), a real Google Cloud project, per-session service account created
by the operator, grants made with a different account the way a visitor would. Plan (+8), apply
(60-70 s, 8 resources: VPC, 3 subnets, 3 firewall rules, route), inspect (8 resources), destroy
(retried: the first attempt lost its connection, the second finished), state bucket and session
account deleted, nothing left in the project. A `t4g.small` instance takes ~2m40s to create
because it is created stopped (started, then stopped); it created fine on its own with OpenTofu.
