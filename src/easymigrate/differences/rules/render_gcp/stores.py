"""Render Postgres → Cloud SQL, and Render Key Value → Memorystore."""

from __future__ import annotations

import math

from easymigrate.differences.model import Strategy
from easymigrate.differences.rules.render_gcp.base import MANUAL, RenderRule
from easymigrate.ir.apps import AppCache, AppDatabase

# Cloud SQL for PostgreSQL, Enterprise edition.
CLOUD_SQL_MAJORS = tuple(range(13, 19))
_MAX_VCPUS, _MIN_MEMORY, _STEP = 96, 3840, 256


def nearest_major(version: str) -> int:
    major = int(version.split(".")[0])
    return min(max(major, CLOUD_SQL_MAJORS[0]), CLOUD_SQL_MAJORS[-1])


def cloud_sql_tier(vcpus: float | None, memory_mib: int | None) -> tuple[str, bool]:
    """(tier, whether it is as large as the source). Shared-core tiers for the small plans,
    otherwise a custom machine: 1 or an even number of vCPUs, 0.9 to 6.5 GiB each."""
    memory = memory_mib or 1024
    if memory <= 614 and (vcpus or 0) <= 0.5:
        return "db-f1-micro", True
    if memory <= 1741 and (vcpus or 0) <= 0.5:
        return "db-g1-small", True
    want = max(vcpus or 1, memory / 6656)
    cpu = 1 if want <= 1 else math.ceil(want / 2) * 2
    cpu = min(cpu, _MAX_VCPUS)
    fitted = max(memory, _MIN_MEMORY, math.ceil(cpu * 921.6))
    fitted = min(math.ceil(fitted / _STEP) * _STEP, cpu * 6656)
    return f"db-custom-{cpu}-{fitted}", cpu >= (vcpus or 0) and fitted >= memory


class _DbRule(RenderRule):
    id = "APPDB-BASE"

    def subjects(self, ir):
        return list(ir.of_kind(AppDatabase))


class AppDbVersion(_DbRule):
    id = "APPDB-VERSION"
    title = "Cloud SQL does not offer this PostgreSQL version"
    impact = "The database's major version is outside the range Cloud SQL supports."
    strategies = (
        Strategy(
            id="nearest",
            title="Use the nearest supported version",
            effect="the new database runs the closest major version Cloud SQL offers",
            risk="medium",
        ),
        MANUAL,
    )
    default = "nearest"

    def subjects(self, ir):
        return [
            d
            for d in super().subjects(ir)
            if str(nearest_major(d.engine_version)) != d.engine_version.split(".")[0]
        ]

    def context(self, obj):
        return {"version": obj.engine_version, "nearest": nearest_major(obj.engine_version)}


class AppDbTier(_DbRule):
    id = "APPDB-TIER"
    title = "The database gets the nearest Cloud SQL machine"
    impact = (
        "Cloud SQL sizes machines differently and bills for the machine, disk and backups "
        "separately. The smallest tiers share a CPU, as Render's small plans do."
    )
    strategies = (
        Strategy(
            id="nearest",
            title="Nearest tier that is not smaller",
            effect="memory and CPU at least match the Render plan",
            risk="low",
        ),
        MANUAL,
    )
    default = "nearest"

    def context(self, obj):
        tier, enough = cloud_sql_tier(obj.vcpus, obj.memory_mib)
        return {"plan": obj.plan, "tier": tier, "smaller_than_source": not enough}

    def hints(self, obj, diff, strategy_id):
        return {"tier": diff.context["tier"], "major": nearest_major(obj.engine_version)}

    def risk_for(self, diff, strategy_id):
        if strategy_id == "nearest" and diff.context.get("smaller_than_source"):
            return "high"
        return super().risk_for(diff, strategy_id)


class AppDbReplicas(_DbRule):
    id = "APPDB-REPLICAS"
    title = "Read replicas are not created"
    impact = "The database has read replicas on Render. EasyMigrate creates the primary only."
    strategies = (
        Strategy(
            id="note_only",
            title="Understood",
            effect="add replicas in Cloud SQL once the data is in place",
            risk="medium",
        ),
    )
    default = "note_only"

    def subjects(self, ir):
        return [d for d in super().subjects(ir) if d.read_replicas]

    def context(self, obj):
        return {"replicas": obj.read_replicas}


class AppDbData(_DbRule):
    id = "APPDB-DATA"
    title = "The database is created empty"
    impact = (
        "EasyMigrate moves the setup, not the data. Copy the data with pg_dump and pg_restore, "
        "with writes stopped, before you send visitors to the new version."
    )
    strategies = (
        Strategy(
            id="note_only",
            title="Understood",
            effect="the database exists with its name and user, and holds no tables",
            risk="high",
        ),
        MANUAL,
    )
    default = "note_only"


class AppCacheMemorystore(RenderRule):
    id = "APPKV-MEMORYSTORE"
    title = "Key Value becomes Memorystore, which costs more and starts empty"
    impact = (
        "Memorystore starts at 1 GiB and has no free or very small size. It is reached over a "
        "private network, which EasyMigrate creates and connects your services to. Nothing "
        "stored today is copied."
    )
    strategies = (
        Strategy(
            id="memorystore",
            title="Memorystore for Redis",
            effect="a Redis instance of at least the same size, reachable only by your services",
            risk="medium",
        ),
        MANUAL,
    )
    default = "memorystore"

    def subjects(self, ir):
        return list(ir.of_kind(AppCache))

    def context(self, obj):
        return {"plan": obj.plan, "memory_gib": max(1, math.ceil((obj.memory_mib or 1024) / 1024))}

    def hints(self, obj, diff, strategy_id):
        return {"memory_gib": diff.context["memory_gib"]}
