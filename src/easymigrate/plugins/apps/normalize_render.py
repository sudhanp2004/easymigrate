"""Render snapshot → app-platform IR."""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from easymigrate.core.plugin import NormalizeContext, Snapshot
from easymigrate.ir.apps import (
    AppAutoscaling,
    AppCache,
    AppDatabase,
    AppService,
    AppType,
    EnvVar,
)
from easymigrate.ir.base import IntentObject, SourceRef
from easymigrate.ir.naming import allocate_ids

_TYPES: dict[str, AppType] = {
    "web_service": "web",
    "private_service": "private",
    "background_worker": "worker",
    "cron_job": "cron",
    "static_site": "static",
}
# Named plans whose size is not in the name. Current plans spell it out (`2c-8g`).
_SERVICE_PLANS: dict[str, tuple[float, int]] = {
    "free": (0.1, 512),
    "starter": (0.5, 512),
    "standard": (1, 2048),
    "pro": (2, 4096),
    "pro_plus": (4, 8192),
    "pro_max": (4, 16384),
    "pro_ultra": (8, 32768),
}
_SIZED = re.compile(r"^(?P<cpu>[\d.]+)c-(?P<mem>\d+)(?P<unit>mb|g)$")
_MEMORY = re.compile(r"(?P<mem>\d+)(?P<unit>mb|gb|g)$")


def _memory(match: re.Match[str]) -> int:
    return int(match["mem"]) * (1 if match["unit"] == "mb" else 1024)


def _size(plan: str | None, named: dict[str, tuple[float, int]]) -> tuple[float | None, int | None]:
    if plan is None:
        return None, None
    if plan in named:
        return named[plan]
    match = _SIZED.match(plan)
    if match:
        return float(match["cpu"]), _memory(match)
    match = _MEMORY.search(plan)
    return (None, _memory(match)) if match else (None, None)


def _source(kind: str, raw: dict[str, Any], region: str | None) -> SourceRef:
    return SourceRef(cloud="render", type=kind, id=raw["id"], region=region or "global")


def normalize(snapshot: Snapshot, ctx: NormalizeContext) -> list[IntentObject]:
    databases = [
        d for d in snapshot.get("render_postgres") or [] if d.get("role", "primary") == "primary"
    ]
    caches = snapshot.get("render_key_value") or []
    services = snapshot.get("render_services") or []
    db_ids = allocate_ids("app_database", [(d["name"], d["id"]) for d in databases])
    cache_ids = allocate_ids("app_cache", [(c["name"], c["id"]) for c in caches])
    service_ids = allocate_ids("app_service", [(s["name"], s["id"]) for s in services])
    stores = {**db_ids, **cache_ids}

    objects: list[IntentObject] = []
    for raw in databases:
        vcpus, memory = _size(raw.get("plan"), {"free": (0.1, 256)})
        objects.append(
            AppDatabase(
                id=db_ids[raw["id"]],
                name=raw["name"],
                source=_source("postgres", raw, raw.get("region")),
                engine_version=str(raw["version"]),
                region=raw.get("region"),
                plan=raw.get("plan"),
                vcpus=vcpus,
                memory_mib=memory,
                disk_gib=raw.get("diskSizeGB"),
                high_availability=bool(raw.get("highAvailabilityEnabled")),
                database_name=raw["databaseName"],
                username=raw["databaseUser"],
                read_replicas=raw.get("replicas", 0),
                suspended=raw.get("suspended") == "suspended",
            )
        )
    for raw in caches:
        _, memory = _size(raw.get("plan"), {"free": (0.1, 25), "starter": (0.1, 256)})
        options = raw.get("options") or {}
        objects.append(
            AppCache(
                id=cache_ids[raw["id"]],
                name=raw["name"],
                source=_source("key_value", raw, raw.get("region")),
                engine_version=raw.get("version"),
                region=raw.get("region"),
                plan=raw.get("plan"),
                memory_mib=memory,
                eviction_policy=options.get("maxmemoryPolicy"),
                persistence=options.get("persistenceMode"),
            )
        )
    for raw in services:
        app_type = _TYPES.get(raw["type"])
        if app_type is None:
            ctx.unmodelled(f"Render service type {raw['type']!r}", subject=raw["id"])
            continue
        objects.append(_service(raw, app_type, service_ids[raw["id"]], stores))
    _unknown_access(services, ctx)
    _other_regions(objects, ctx)
    return objects


def _service(
    raw: dict[str, Any], app_type: AppType, object_id: str, stores: dict[str, str]
) -> AppService:
    details, commands = raw.get("details") or {}, raw.get("commands") or {}
    vcpus, memory = _size(details.get("plan"), _SERVICE_PLANS)
    tcp = [p["port"] for p in raw.get("ports") or [] if p.get("protocol", "TCP") == "TCP"]
    scaling = raw.get("autoscaling")
    disk = raw.get("disk") or {}
    return AppService(
        id=object_id,
        name=raw["name"],
        source=_source(raw["type"], raw, details.get("region")),
        app_type=app_type,
        runtime=details.get("runtime") or details.get("env"),
        repo=raw.get("repo"),
        branch=raw.get("branch"),
        root_dir=raw.get("rootDir"),
        image=raw.get("imagePath"),
        build_command=commands.get("buildCommand") or details.get("buildCommand"),
        start_command=commands.get("startCommand") or commands.get("dockerCommand"),
        pre_deploy_command=commands.get("preDeployCommand"),
        dockerfile_path=commands.get("dockerfilePath"),
        docker_context=commands.get("dockerContext"),
        publish_path=details.get("publishPath"),
        region=details.get("region"),
        plan=details.get("plan"),
        vcpus=vcpus,
        memory_mib=memory,
        instances=max(int(details.get("numInstances") or 1), 1),
        autoscaling=(
            AppAutoscaling(
                min=scaling.get("min") or 1,
                max=scaling.get("max") or 1,
                cpu_percent=scaling.get("cpu"),
            )
            if scaling
            else None
        ),
        health_check_path=details.get("healthCheckPath"),
        port=tcp[0] if tcp else None,
        disk_gib=disk.get("sizeGB"),
        disk_mount=disk.get("mountPath"),
        schedule=details.get("schedule"),
        env_vars=[
            EnvVar(key=e["key"], link=link, link_form=e.get("form") if link else None)
            for e in raw.get("env") or []
            for link in [stores.get(e.get("link", ""))]
            if e["key"] != "PORT"  # Cloud Run sets it to the container port itself
        ],
        custom_domains=raw.get("domains") or [],
        ip_allow_list=_restricted_to(raw.get("allowed_ips")),
        suspended=raw.get("suspended") == "suspended",
    )


def _restricted_to(cidrs: list[str] | None) -> list[str] | None:
    """The allow-list, or None when it lets in every IPv4 address. Anything unclear (IPv6 only,
    an entry that cannot be read) counts as a restriction, so it is asked about, not dropped."""
    if cidrs is None:
        return None
    networks = []
    for cidr in cidrs:
        try:
            network = ipaddress.ip_network(cidr.strip(), strict=False)
        except ValueError:
            continue
        if isinstance(network, ipaddress.IPv4Network):
            networks.append(network)
    if any(network.prefixlen == 0 for network in ipaddress.collapse_addresses(networks)):
        return None
    return sorted(cidrs)


def _unknown_access(services: list[dict[str, Any]], ctx: NormalizeContext) -> None:
    unknown = sorted(
        s["name"]
        for s in services
        if s["type"] in ("web_service", "static_site") and "allowed_ips" not in s
    )
    if unknown:
        ctx.info(
            "RENDER-ACCESS-UNKNOWN",
            "Render did not say whether these are limited to certain IP addresses, so they are "
            f"created open to everyone: {', '.join(unknown)}.",
            suggestion="If one of them is limited in Render, remove its allUsers access first.",
        )


def _other_regions(objects: list[IntentObject], ctx: NormalizeContext) -> None:
    elsewhere = sorted(
        obj.name for obj in objects if getattr(obj, "region", None) not in (None, ctx.region)
    )
    if elsewhere:
        ctx.info(
            "RENDER-REGIONS-MERGED",
            f"Most of this workspace runs in {ctx.region}; these run in another Render region and "
            f"will be created in the same Google Cloud region as the rest: {', '.join(elsewhere)}.",
        )
