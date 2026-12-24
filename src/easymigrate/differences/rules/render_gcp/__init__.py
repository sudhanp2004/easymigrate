"""Render→GCP difference rule catalogue, in the fixed order rules apply."""

from easymigrate.differences.model import DifferenceRule
from easymigrate.differences.rules.render_gcp.apps import (
    AppBuild,
    AppDisk,
    AppDomain,
    AppIpAllowList,
    AppPreDeploy,
    AppPrivate,
    AppScaling,
    AppSize,
    AppStatic,
    AppSuspended,
    AppVariables,
)
from easymigrate.differences.rules.render_gcp.stores import (
    AppCacheMemorystore,
    AppDbData,
    AppDbReplicas,
    AppDbTier,
    AppDbVersion,
)

RENDER_GCP_RULES: tuple[DifferenceRule, ...] = (
    AppSuspended(),
    AppStatic(),
    AppBuild(),
    AppSize(),
    AppScaling(),
    AppDisk(),
    AppPrivate(),
    AppIpAllowList(),
    AppPreDeploy(),
    AppVariables(),
    AppDomain(),
    AppDbVersion(),
    AppDbTier(),
    AppDbReplicas(),
    AppDbData(),
    AppCacheMemorystore(),
)
