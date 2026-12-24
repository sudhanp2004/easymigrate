# Accounts, traceability and a cleaner hosted backend (2026-12-08)

Direction from Sudhan: reduce technical debt; make the hosted app more scalable, manageable and
traceable; add user login. The free report stays open to anyone without an account.

## What changes for people

- **Without signing in:** exactly today's report flow (connect AWS, scan, review, decide,
  download). Work is kept 7 days in this browser.
- **Signing in** (Google or GitHub): their work is kept for 30 days of inactivity, they see a
  **My migrations** list and can have several, and they can come back from any browser.
- **Moving things to Google Cloud needs a signed-in account.** Reason: a person is then
  accountable for every apply and destroy, and anonymous visitors can no longer create
  service accounts in the operator project.
- Signing in while a report is in progress keeps it: the anonymous workspace is attached to the
  account.

## Debt found in the audit (what this work removes)

- The hosted API is three giant closure-based `register()` functions (complexity 60, 38, 26),
  which need the no-`__future__` workaround and can only be tested through the whole app.
- No type checking; logging in 4 files; 43 broad `except Exception`; job state and logs live
  only in a local directory, so a second server instance would show 404 for another's job.
- Settings are read in several places with no startup validation.

## Design

### Backend structure
`easymigrate.web` becomes: `context.py` (an `AppContext` holding manager, settings, slots,
operator, store), `deps.py` (module-level FastAPI dependencies reading `request.app.state.ctx`),
and routers `api_workspace.py`, `api_aws.py`, `api_scan.py`, `api_download.py`, `transfer.py`,
`api_auth.py`, `api_admin.py`; one function per route. No behaviour change in this step: the
existing 150+ web tests must pass unchanged apart from import paths.

### Traceability
- Structured JSON logs (one object per line: time, level, event, request_id, user_id,
  workspace id prefix) from one `logging_setup.py`; the request id is also returned in an
  `X-Request-Id` header and in error bodies the visitor sees.
- `audit_events` table: who (user id or anonymous workspace), what (`login`, `logout`,
  `workspace.create`, `aws.connect`, `scan.start`, `gcp.connect`, `plan.start`, `apply.start`,
  `destroy.start`, `workspace.delete`, ...), when, workspace, and a small JSON detail (never
  secrets, never full role ARNs). Written by one `audit()` helper.
- `job_history` holds every job's id, workspace, owner, stage, status, times and error, written
  by `JobStore` as each record changes. Per-user history and the admin view read it. The job's
  *output lines* still live in the workspace directory (the live stream reads them there), so on
  more than one server instance a stream must reach the instance that runs the job; moving the
  output into the database is the first step of the worker split below.
- Admin: `GET /api/admin/audit` and `/api/admin/jobs` for emails listed in
  `EASYMIGRATE_ADMIN_EMAILS`.

### Accounts
- Tables `users` (id, email, name, provider, provider_subject, created_at, last_login_at,
  unique on provider+subject) and `sessions` (token hash, user id, expires_at 30 days,
  created_at, user agent hash). `workspaces.user_id` nullable.
- OAuth 2.0 authorisation-code flow written directly against Google and GitHub with `httpx`,
  no auth framework. Routes: `GET /api/auth/providers`, `GET /api/auth/login/{provider}`
  (redirect), `GET /api/auth/callback/{provider}`, `POST /api/auth/logout`, `GET /api/me`.
- State: a random value plus the provider, signed (HMAC with a key derived from the data key)
  and also stored in a short-lived host-only cookie; the callback requires both to match.
  Redirect after login goes only to the configured site origin.
- Session cookie `em_sess`: `HttpOnly; Secure; SameSite=Lax`, host-only on the API, 30 days,
  stored hashed. Mutating routes still need the `X-EasyMigrate` header.
- A signed-in request uses the account's workspaces: the active one is `em_active` (a
  workspace id, authorised by ownership, so it needs no secret). Anonymous requests keep the
  `em_ws` secret cookie. Logging in attaches the current anonymous workspace to the account.
- Accounts are **not** merged by email across providers (a security-review call: two
  providers vouching for one address is not proof of one person once an account can administer
  or move things). One account per provider identity.
- Once a migration belongs to an account, its anonymous secret cookie stops working: only the
  signed-in owner reaches it.
- Retention: anonymous 7 days, signed-in 30 days since last activity. Deleting an account (a
  button in the account menu) deletes its sessions and workspaces, with the same
  resources-may-exist guard as "Delete my data".

### Gating
`/api/transfer/*` requires a session; everything else works anonymously. The frontend shows
"Sign in to move it" on the Finish page and signs the visitor in without losing their work.

### Scaling path (this step) and what comes after
Done now: the hosted code is one function per route over a shared `AppContext`, state is in
Postgres (workspaces, accounts, sessions, audit, job history, rate limits), and any instance can
restore any workspace from its archive. Not done, and needed before a second instance: job output
lines in the database, and a worker process that claims `queued` jobs. Both need a second paid
Render service; `job_history` already has the columns for a queue.

### Typing and checks
`mypy` for `easymigrate.web` in CI (clean; `core` has 9 older gaps, mostly in `report.py`, to close
before it is added). Settings are validated once at startup with clear errors.

## Operator setup this needs (the visitor never sees it)

- Google: an OAuth client (type Web) with redirect
  `https://api.easymigrate.sudhan.tech/api/auth/callback/google`. Scopes `openid email profile`
  only, which need no Google verification review.
- GitHub: an OAuth App with callback
  `https://api.easymigrate.sudhan.tech/api/auth/callback/github`, scope `user:email`.
- Env: `EASYMIGRATE_GOOGLE_CLIENT_ID/_SECRET`, `EASYMIGRATE_GITHUB_CLIENT_ID/_SECRET`,
  `EASYMIGRATE_ADMIN_EMAILS`. A provider without credentials simply does not show.

## Calls made (Sudhan to check)

1. Google and GitHub sign-in first; an emailed sign-in link later (it needs an email service).
2. Report stays anonymous. Google Cloud transfer first needed an account; changed 2026-12-24: it is open to anyone, an account only adds 30-day retention and access from any browser.
3. 30-day retention for signed-in work (7 for anonymous).
4. No auth library: two providers, one flow, kept small and tested with fake providers.
5. Worker split deferred; the data model is ready for it.
