# Your EasyMigrate download

This folder holds the Google Cloud version of the Render workspace EasyMigrate scanned.

- `report.md`: what each service becomes, every difference between Render and Google Cloud, and
  the choice made for each. Read this first.
- `terraform/`: the Google Cloud infrastructure as Terraform code.

Nothing has been created in Google Cloud, and nothing was changed on Render. EasyMigrate moves
the setup, not the data: databases and caches start empty.

## Create it on Google Cloud

You need a Google Cloud project with billing turned on, and these two tools:

1. **OpenTofu** (or Terraform 1.6+): https://opentofu.org/docs/intro/install/
2. **Google Cloud CLI**: https://cloud.google.com/sdk/docs/install

### 1. Sign in and turn on the services

```sh
gcloud auth login
gcloud auth application-default login
gcloud services enable {gcp_services} --project {gcp_project}
```

Check the project and region in `terraform/terraform.tfvars`.

### 2. Fill in passwords and environment variables

```sh
# Database passwords: choose new ones
{password_vars}
```

EasyMigrate kept the names of your environment variables, never their values. Copy the values
from Render into a new file `terraform/secrets.auto.tfvars`. The names each service needs are in
the comments of `terraform/apps.tf`, for example:

```hcl
web_env = {
  API_KEY = "..."
}
```

Do not commit that file or `terraform.tfstate`: both hold secrets.

### 3. Build your images

{build_steps}

### 4. Create everything

```sh
cd terraform
tofu init
tofu plan      # shows exactly what will be created
tofu apply     # asks for "yes" before creating anything
```

The addresses of your new services are printed at the end.
{upload_steps}
## Before you switch your visitors over

1. Copy the data, with writes stopped: `pg_dump` from Render, `pg_restore` into Cloud SQL.
2. Test the new services at their `run.app` addresses.
3. Add your domain in Google Cloud, then change its DNS record.
4. Keep Render running until you are sure.

To delete everything this created: `tofu destroy` in the `terraform` folder. Databases are
protected; set `deletion_protection = false` on them and apply first.
