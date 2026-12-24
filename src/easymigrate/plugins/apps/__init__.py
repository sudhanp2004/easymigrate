"""Apps plugin: services, databases and caches of an app platform (Render) → Cloud Run,
Cloud SQL and Memorystore."""

from typing import Any

from easymigrate.core.plugin import CollectContext, GenerateContext, NormalizeContext, Snapshot
from easymigrate.ir.base import IntentObject, IRDocument
from easymigrate.plugins.apps.collect_render import collect
from easymigrate.plugins.apps.generate_gcp import generate
from easymigrate.plugins.apps.normalize_render import normalize
from easymigrate.providers.gcp.hcl import HclFile


class AppsPlugin:
    name = "apps"
    requires: frozenset[str] = frozenset()
    aws_resource_types: frozenset[str] = frozenset()

    def collect_aws(self, connection: Any, ctx: CollectContext) -> dict[str, Any]:
        return {}

    def collect_render(self, connection: Any, ctx: CollectContext) -> dict[str, Any]:
        return collect(connection, ctx)

    def normalize(self, snapshot: Snapshot, ctx: NormalizeContext) -> list[IntentObject]:
        return normalize(snapshot, ctx)

    def generate_gcp(self, resolved: IRDocument, ctx: GenerateContext) -> HclFile:
        return generate(resolved, ctx)
