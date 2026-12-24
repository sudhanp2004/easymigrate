"""Reads one Render workspace into a snapshot.

Environment variable values are secrets. They are looked at once, in memory, to see whether they
point at a database or cache in the same workspace, and dropped: the snapshot holds names only.
Everything else is copied field by field, so a new secret field in Render's API never lands on
disk by accident."""

from __future__ import annotations

from typing import Any

from easymigrate.core.plugin import CollectContext
from easymigrate.ir.base import Finding
from easymigrate.providers.render.source import RenderConnection, RenderForbidden

_DETAIL_FIELDS = (
    "runtime",
    "env",
    "plan",
    "region",
    "numInstances",
    "healthCheckPath",
    "schedule",
    "buildCommand",
    "publishPath",
)
_COMMAND_FIELDS = (
    "buildCommand",
    "startCommand",
    "preDeployCommand",
    "dockerCommand",
    "dockerContext",
    "dockerfilePath",
)


def _pick(raw: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {name: raw[name] for name in fields if raw.get(name) not in (None, "")}


def _service(raw: dict[str, Any]) -> dict[str, Any]:
    details = raw.get("serviceDetails") or {}
    out = _pick(raw, ("id", "name", "type", "repo", "branch", "rootDir", "imagePath", "suspended"))
    out |= {"details": _pick(details, _DETAIL_FIELDS)}
    out["commands"] = _pick(details.get("envSpecificDetails") or {}, _COMMAND_FIELDS)
    out["ports"] = [_pick(port, ("port", "protocol")) for port in details.get("openPorts") or []]
    if details.get("ipAllowList") is not None:  # absent and empty mean different things
        out["allowed_ips"] = [str(rule.get("cidrBlock")) for rule in details["ipAllowList"]]
    out["disk"] = _pick(details.get("disk") or {}, ("sizeGB", "mountPath"))
    scaling = details.get("autoscaling") or {}
    if scaling.get("enabled"):
        cpu = (scaling.get("criteria") or {}).get("cpu") or {}
        out["autoscaling"] = {
            "min": scaling.get("min"),
            "max": scaling.get("max"),
            "cpu": cpu.get("percentage") if cpu.get("enabled") else None,
        }
    return out


def _env(pairs: list[dict[str, Any]], store_ids: list[str]) -> list[dict[str, Any]]:
    """Names, plus the store a value addressed. The values stop here."""
    out = []
    for pair in pairs:
        value = str(pair.get("value") or "")
        entry: dict[str, Any] = {"key": pair["key"]}
        for store_id in store_ids:
            if store_id in value:
                entry["link"] = store_id
                entry["form"] = "url" if "://" in value else "host"
                break
        out.append(entry)
    return out


def _gap(ctx: CollectContext, what: str, permission: str) -> None:
    ctx.findings.append(
        Finding(
            level="scan_gap",
            code="SCAN-ACCESS-DENIED",
            message=f"The API key may not read {what}, so the scan is missing them.",
            suggestion=f"Give the key Read permission for {permission} and scan again.",
        )
    )


def collect(connection: RenderConnection, ctx: CollectContext) -> dict[str, Any]:
    owner = {"ownerId": connection.owner_id}

    def listed(path: str, wrapper: str, what: str, permission: str) -> list[dict[str, Any]]:
        try:
            return connection.pages(path, wrapper, owner)
        except RenderForbidden:
            _gap(ctx, what, permission)
            return []

    raw_services = listed("/services", "service", "services", "Services")
    # Pull-request previews are copies of a service, not something to migrate.
    raw_services = [
        s for s in raw_services if not (s.get("serviceDetails") or {}).get("parentServer")
    ]
    databases = [
        _pick(
            db,
            (
                "id",
                "name",
                "plan",
                "region",
                "version",
                "databaseName",
                "databaseUser",
                "diskSizeGB",
                "highAvailabilityEnabled",
                "role",
                "suspended",
            ),
        )
        | {"replicas": len(db.get("readReplicas") or [])}
        for db in listed("/postgres", "postgres", "databases", "Postgres")
    ]
    caches = [
        _pick(kv, ("id", "name", "plan", "region", "version"))
        | {"options": _pick(kv.get("options") or {}, ("maxmemoryPolicy", "persistenceMode"))}
        for kv in listed("/key-value", "keyValue", "Key Value instances", "Key Value")
    ]
    store_ids = sorted((item["id"] for item in (*databases, *caches)), key=len, reverse=True)
    groups = _env_groups(connection, ctx, owner, store_ids)

    services = []
    env_denied = False
    for raw in raw_services:
        service = _service(raw)
        path = f"/services/{raw['id']}"
        try:
            env = _env(connection.pages(f"{path}/env-vars", "envVar"), store_ids)
        except RenderForbidden:
            env, env_denied = [], True
        own = {entry["key"] for entry in env}
        for entry in groups.get(raw["id"], []):  # a service's own variable wins over a group's
            if entry["key"] not in own:
                own.add(entry["key"])
                env.append(entry)
        service["env"] = sorted(env, key=lambda e: e["key"])
        if raw["type"] in ("web_service", "static_site"):
            try:
                domains = connection.pages(f"{path}/custom-domains", "customDomain")
                service["domains"] = sorted(d["name"] for d in domains)
            except RenderForbidden:
                service["domains"] = []
        services.append(service)
    if env_denied:
        _gap(ctx, "environment variable names", "Environment variables")
    return {
        "render_services": sorted(services, key=lambda s: s["id"]),
        "render_postgres": sorted(databases, key=lambda d: d["id"]),
        "render_key_value": sorted(caches, key=lambda k: k["id"]),
    }


def _env_groups(
    connection: RenderConnection,
    ctx: CollectContext,
    owner: dict[str, Any],
    store_ids: list[str],
) -> dict[str, list[dict[str, Any]]]:
    """service id -> variables it gets from linked environment groups."""
    by_service: dict[str, list[dict[str, Any]]] = {}
    try:
        for group in connection.pages("/env-groups", "envGroup", owner):
            links = group.get("serviceLinks") or []
            if not links:
                continue
            full = connection.get(f"/env-groups/{group['id']}")
            env = _env(full.get("envVars") or [], store_ids)
            for link in links:
                by_service.setdefault(link["id"], []).extend(env)
    except RenderForbidden:
        _gap(ctx, "environment groups", "Environment groups")
    return by_service
