"""Composition root: the only core module allowed to import plugins, providers and the
OpenTofu engine."""

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from easymigrate.core.errors import SourceConnectionError
from easymigrate.core.plugin import CollectContext, Plugin
from easymigrate.engine import tofu as tofu_engine
from easymigrate.ir.base import IRDocument
from easymigrate.plugins.apps import AppsPlugin
from easymigrate.plugins.apps.generate_gcp import (
    database_password_variables as _app_password_variables,
)
from easymigrate.plugins.compute import ComputePlugin
from easymigrate.plugins.database import DatabasePlugin
from easymigrate.plugins.database.generate_gcp import (
    database_password_variables as _database_password_variables,
)
from easymigrate.plugins.iam import IamPlugin
from easymigrate.plugins.kubernetes import KubernetesPlugin
from easymigrate.plugins.loadbalancing import LoadBalancingPlugin
from easymigrate.plugins.network import NetworkPlugin
from easymigrate.plugins.storage import StoragePlugin
from easymigrate.providers.aws import source as aws_source
from easymigrate.providers.gcp import access as gcp_access
from easymigrate.providers.gcp import boilerplate, state_bucket
from easymigrate.providers.gcp import services as gcp_services
from easymigrate.providers.render import source as render_source

PLUGINS: tuple[Plugin, ...] = (
    NetworkPlugin(),
    ComputePlugin(),
    LoadBalancingPlugin(),
    KubernetesPlugin(),
    StoragePlugin(),
    DatabasePlugin(),
    IamPlugin(),
)

RENDER_PLUGINS: tuple[Plugin, ...] = (AppsPlugin(),)


def plugins_for(cloud: str) -> tuple[Plugin, ...]:
    """The plugins that read, model and generate what `cloud` holds."""
    return RENDER_PLUGINS if cloud == "render" else PLUGINS


class RenderSource:
    """Adapts the Render API client to what `core.pipeline.scan_render` needs."""

    def connect(self, *, api_key: str, workspace: str | None = None) -> Any:
        try:
            return render_source.connect(api_key, workspace)
        except render_source.RenderError as exc:
            raise SourceConnectionError(str(exc)) from None

    def collect(self, connection: Any, ctx: CollectContext) -> dict[str, Any]:
        try:
            return AppsPlugin().collect_render(connection, ctx)
        except render_source.RenderError as exc:
            raise SourceConnectionError(str(exc)) from None


class AwsSource:
    """Adapts the AWS provider to the plain types the pipeline uses."""

    def connect(
        self,
        *,
        region: str,
        profile: str | None = None,
        role_arn: str | None = None,
        external_id: str | None = None,
        session_name: str = "easymigrate-scan",
    ) -> Any:
        try:
            return aws_source.connect(
                region=region,
                profile=profile,
                role_arn=role_arn,
                external_id=external_id,
                session_name=session_name,
            )
        except aws_source.AwsConnectionError as exc:
            raise SourceConnectionError(str(exc)) from None

    def account_id(self, connection: Any) -> str:
        return connection.account_id

    def inventory(self, connection: Any) -> tuple[dict[str, list[str]], bool]:
        result = aws_source.inventory(connection)
        return result.arns_by_type, result.access_denied


def source_for(cloud: str) -> AwsSource:
    if cloud != "aws":
        raise ValueError(f"unsupported source cloud {cloud!r}")
    return AwsSource()


class GcpTarget(Protocol):
    """What `core.pipeline.plan()` needs from the GCP target: credentials and the state
    bucket (spec §5.4 steps 2-3). Core never imports `google` directly; it goes through
    this seam, which tests fake by monkeypatching `registry.gcp_target`."""

    def credentials_ok(self) -> bool: ...

    def ensure_bucket(
        self, gcp_project: str, name: str, region: str, confirm: Callable[[str], bool]
    ) -> bool: ...

    def services_enabled(self, gcp_project: str, required: set[str]) -> set[str] | None:
        """Members of `required` not enabled on `gcp_project`, or `None` if the check
        itself could not be performed (spec §6.4: a missing permission to *check* must
        not block a user whose APIs are already on)."""
        ...

    def quota_headroom(self, gcp_project: str, metric: str) -> int | None:
        """How many more of a Compute Engine quota `gcp_project` can use, or None if unknown."""
        ...

    def remove_peering(self, gcp_project: str, network: str, peering: str) -> None:
        """Delete a VPC peering from `network` (used by `destroy`; see services.remove_peering)."""
        ...

    def delete_bucket(self, gcp_project: str, name: str) -> bool:
        """Delete a bucket and all its object versions; False if it did not exist."""
        ...


class _GcpTarget:
    """`credentials` None means Application Default Credentials (the CLI); the hosted app
    passes its per-session account's credentials."""

    def __init__(self, credentials: Any = None) -> None:
        self.credentials = credentials
        # Passed on only when set, so the CLI path calls the providers exactly as before.
        self._kw: dict[str, Any] = {} if credentials is None else {"credentials": credentials}

    def credentials_ok(self) -> bool:
        if self.credentials is not None:
            return True
        return state_bucket.credentials_ok()

    def ensure_bucket(
        self, gcp_project: str, name: str, region: str, confirm: Callable[[str], bool]
    ) -> bool:
        return state_bucket.ensure_bucket(gcp_project, name, region, confirm, **self._kw)

    def services_enabled(self, gcp_project: str, required: set[str]) -> set[str] | None:
        try:
            enabled = gcp_services.enabled_services(gcp_project, **self._kw)
        except gcp_services.ServiceUsageCheckFailed:
            return None
        return required - enabled

    def quota_headroom(self, gcp_project: str, metric: str) -> int | None:
        return gcp_services.quota_headroom(gcp_project, metric, **self._kw)

    def remove_peering(self, gcp_project: str, network: str, peering: str) -> None:
        gcp_services.remove_peering(gcp_project, network, peering, **self._kw)

    def delete_bucket(self, gcp_project: str, name: str) -> bool:
        return state_bucket.delete_bucket(gcp_project, name, **self._kw)


def gcp_target(credentials: Any = None) -> GcpTarget:
    return _GcpTarget(credentials)


# --- hosted access (see providers/gcp/access.py) -----------------------------------------

GcpAccessError = gcp_access.GcpAccessError


class HostedGcpSession:
    """What the hosted app needs for one workspace's job against one GCP project."""

    def __init__(self, session: gcp_access.GcpSession) -> None:
        self._session = session
        self.email = session.email
        self.target: GcpTarget = _GcpTarget(session.target_credentials)

    def tofu_env(self, plugin_dir: Path) -> dict[str, str]:
        return self._session.tofu_env(plugin_dir)

    def missing_roles(self, services: set[str]) -> list[str]:
        return self._session.missing_roles(services)


class GcpOperator:
    def __init__(self, operator: gcp_access.Operator) -> None:
        self._operator = operator

    def ensure_service_account(self, workspace_id: str) -> str:
        return self._operator.ensure_service_account(workspace_id)

    def delete_service_account(self, workspace_id: str) -> None:
        self._operator.delete_service_account(workspace_id)

    def session(self, workspace_id: str, gcp_project: str) -> HostedGcpSession:
        return HostedGcpSession(self._operator.session(workspace_id, gcp_project))


def gcp_operator(master_key_json: str, operator_project: str) -> GcpOperator:
    return GcpOperator(gcp_access.Operator(master_key_json, operator_project))


def roles_for(services: set[str]) -> list[str]:
    return gcp_access.roles_for(services)


def services_to_enable(services: set[str]) -> list[str]:
    return gcp_access.services_to_enable(services)


def ensure_tofu(cache_dir: Path | None = None) -> Path:
    """Resolve the `tofu` binary through `easymigrate.engine.tofu`, so tests can fake
    downloads by monkeypatching `easymigrate.engine.tofu.ensure_tofu`."""
    return tofu_engine.ensure_tofu(cache_dir)


def new_tofu(
    binary: Path,
    workdir: Path,
    extra_env: dict[str, str] | None = None,
    timeout_s: float | None = None,
) -> tofu_engine.Tofu:
    """`extra_env`, when given, is the tofu subprocess's whole environment (nothing else is
    inherited); the CLI passes none and keeps the user's own."""
    if extra_env is None:
        return tofu_engine.Tofu(binary, workdir)
    return tofu_engine.Tofu(binary, workdir, env=extra_env, timeout_s=timeout_s)


def stale_lock_id(error: str) -> str | None:
    return tofu_engine.stale_lock_id(error)


def generate_boilerplate_tf(gcp_project: str, gcp_region: str, version: str) -> dict[str, str]:
    """The static terraform/*.tf files `plan` writes alongside plugin output (spec §5.2)."""
    return {
        "providers.tf": boilerplate.render_providers_tf(version),
        "backend.tf": boilerplate.render_backend_tf(version),
        "variables.tf": boilerplate.render_variables_tf(version),
        "terraform.tfvars": boilerplate.render_tfvars(gcp_project, gcp_region, version),
    }


def database_password_variables(resolved: IRDocument) -> dict[str, str]:
    """IR id -> Terraform variable name for every non-excluded primary
    `database_instance`, so `pipeline.plan()` can key `secrets.auto.tfvars.json` with
    exactly the names the database generator gave its `variable` blocks (plan 4:
    avoids recomputing those names, which is exactly the drift this seam prevents)."""
    return {**_database_password_variables(resolved), **_app_password_variables(resolved)}
