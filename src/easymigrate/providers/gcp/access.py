"""Hosted access to a visitor's GCP project, without keys or Google sign-in.

Each workspace gets its own service account in an operator project. The visitor grants that
account roles on their project; the server impersonates it with a master service account to
mint short-lived tokens. See docs/superpowers/specs/2026-12-08-hosted-transfer-design.md.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import google.auth
from google.auth import impersonated_credentials
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2 import service_account

CLOUD_PLATFORM = "https://www.googleapis.com/auth/cloud-platform"
TOKEN_LIFETIME_S = 3600
_IAM = "https://iam.googleapis.com/v1/projects/{project}/serviceAccounts"
_TEST_PERMISSIONS = (
    "https://cloudresourcemanager.googleapis.com/v1/projects/{project}:testIamPermissions"
)

# role -> (a permission that proves it is granted, service that makes it necessary or None)
_ROLE_CHECKS: dict[str, tuple[str, str | None]] = {
    "roles/serviceusage.serviceUsageConsumer": ("serviceusage.services.use", None),
    "roles/storage.admin": ("storage.buckets.create", None),
    "roles/compute.admin": ("compute.networks.create", None),
    "roles/iam.serviceAccountUser": ("iam.serviceAccounts.actAs", None),
    "roles/cloudsql.admin": ("cloudsql.instances.create", "sqladmin.googleapis.com"),
    "roles/servicenetworking.networksAdmin": (
        "servicenetworking.services.addPeering",
        "servicenetworking.googleapis.com",
    ),
    "roles/container.admin": ("container.clusters.create", "container.googleapis.com"),
}
BASE_SERVICES = ("compute.googleapis.com", "storage.googleapis.com")
_PASSED_THROUGH = ("SSL_CERT_FILE", "SSL_CERT_DIR", "LANG", "TMPDIR")

# The Terraform state lives in a bucket the visitor controls, and `tofu init` installs every
# provider the state names, not only those in our configuration. Without this file a visitor
# could name their own provider and have it run on our server beside the master key. With it,
# init refuses everything except HashiCorp's Google provider.
CLI_CONFIG = """provider_installation {
  direct {
    include = ["registry.opentofu.org/hashicorp/google"]
  }
}
"""


class GcpAccessError(Exception):
    """A problem the visitor can act on; the message is shown as is."""


# 3 + 26 = 29 of the 30 characters a service account ID may have. 26 hex characters of the
# workspace ID is 104 bits: two workspaces can never share an account, and so never share the
# grants a visitor made to it.
ACCOUNT_ID_HEX = 26


def account_id(workspace_id: str) -> str:
    return f"em-{workspace_id[:ACCOUNT_ID_HEX]}"


def service_account_email(operator_project: str, workspace_id: str) -> str:
    return f"{account_id(workspace_id)}@{operator_project}.iam.gserviceaccount.com"


def roles_for(services: set[str]) -> list[str]:
    """Roles the visitor must grant: the always-needed ones plus those the migration's
    services (Cloud SQL, private services access, GKE) call for."""
    return sorted(
        role for role, (_p, needs) in _ROLE_CHECKS.items() if needs is None or needs in services
    )


def services_to_enable(services: set[str]) -> list[str]:
    return sorted(set(BASE_SERVICES) | services)


@dataclass
class GcpSession:
    """One workspace's access to one GCP project for the length of a job."""

    email: str
    project: str
    credentials: Any  # refreshing credentials; calls count against the operator project
    token: str
    # The same credentials with the visitor's project as quota project: Google API calls the
    # server makes for them (state bucket, Service Usage) are then billed there, so the
    # operator project needs no APIs enabled beyond IAM.
    quota_credentials: Any = None

    @property
    def target_credentials(self) -> Any:
        return self.quota_credentials or self.credentials

    def tofu_env(self, plugin_dir: Path) -> dict[str, str]:
        """The only environment OpenTofu gets: no server secret is ever in it, so even
        Terraform that misbehaves can reach nothing but this visitor's project."""
        plugin_dir.mkdir(parents=True, exist_ok=True)
        cli_config = plugin_dir.parent / "tofu.tfrc"
        cli_config.write_text(CLI_CONFIG, encoding="utf-8")
        values = {
            "TF_CLI_CONFIG_FILE": str(cli_config),
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "TF_PLUGIN_CACHE_DIR": str(plugin_dir),
            "TF_IN_AUTOMATION": "1",
            "GOOGLE_OAUTH_ACCESS_TOKEN": self.token,
            "GOOGLE_USER_PROJECT_OVERRIDE": "true",
            "GOOGLE_BILLING_PROJECT": self.project,
        }
        for name in _PASSED_THROUGH:
            if name in os.environ:
                values[name] = os.environ[name]
        return values

    def missing_roles(self, services: set[str], *, session: Any = None) -> list[str]:
        """Roles from `roles_for(services)` that this account does not have on the project.
        Raises GcpAccessError when the project cannot be read at all."""
        needed = roles_for(services)
        permissions = [_ROLE_CHECKS[role][0] for role in needed]
        http = session or AuthorizedSession(self.credentials)
        response = http.post(
            _TEST_PERMISSIONS.format(project=self.project), json={"permissions": permissions}
        )
        if response.status_code in (403, 404):
            raise GcpAccessError(
                f"Google Cloud project {self.project!r} was not found, or the grant for "
                f"{self.email} has not been made yet."
            )
        if response.status_code != 200:
            raise GcpAccessError(f"Google Cloud returned {response.status_code} checking access.")
        granted = set(response.json().get("permissions", []))
        return [role for role in needed if _ROLE_CHECKS[role][0] not in granted]


class Operator:
    """The server's own identity: creates, deletes and impersonates session accounts."""

    def __init__(self, master_key_json: str, operator_project: str, *, session: Any = None):
        self.operator_project = operator_project
        self._master = service_account.Credentials.from_service_account_info(
            json.loads(master_key_json), scopes=[CLOUD_PLATFORM]
        )
        self._session = session

    def _http(self) -> Any:
        return self._session or AuthorizedSession(self._master)

    def ensure_service_account(self, workspace_id: str) -> str:
        email = service_account_email(self.operator_project, workspace_id)
        response = self._http().post(
            _IAM.format(project=self.operator_project),
            json={
                "accountId": account_id(workspace_id),
                "serviceAccount": {"displayName": f"EasyMigrate session {workspace_id[:8]}"},
            },
        )
        if response.status_code not in (200, 409):
            raise GcpAccessError(
                f"could not create the Google Cloud access account ({response.status_code})"
            )
        return email

    def delete_service_account(self, workspace_id: str) -> None:
        email = service_account_email(self.operator_project, workspace_id)
        response = self._http().delete(f"{_IAM.format(project=self.operator_project)}/{email}")
        if response.status_code not in (200, 204, 404):
            raise GcpAccessError(f"could not delete {email} ({response.status_code})")

    def session(self, workspace_id: str, gcp_project: str) -> GcpSession:
        email = service_account_email(self.operator_project, workspace_id)
        credentials = impersonated_credentials.Credentials(
            source_credentials=self._master,
            target_principal=email,
            target_scopes=[CLOUD_PLATFORM],
            lifetime=TOKEN_LIFETIME_S,
        )
        try:
            credentials.refresh(Request())
        except google.auth.exceptions.GoogleAuthError as exc:
            raise GcpAccessError(
                "could not get access for this session; disconnect and connect Google Cloud again"
            ) from exc
        return GcpSession(
            email,
            gcp_project,
            credentials,
            credentials.token,
            credentials.with_quota_project(gcp_project),
        )
