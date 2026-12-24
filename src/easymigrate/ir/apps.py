"""App-platform intent objects: services a platform builds and runs for you, and the managed
databases and caches beside them. Faithful capture only; no translatability judgement.

Values of environment variables are never captured: only their names, and which scanned
database or cache a value pointed at."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from easymigrate.ir.base import IntentObject, StrictModel

AppType = Literal["web", "private", "worker", "cron", "static"]


class EnvVar(StrictModel):
    key: str
    # IR id of the scanned database or cache the value addressed, if any.
    link: str | None = None
    # How the value addressed it: a whole connection URL, or just the host name.
    link_form: Literal["url", "host"] | None = None


class AppAutoscaling(StrictModel):
    min: int = Field(ge=0)
    max: int = Field(ge=1)
    cpu_percent: int | None = None


class AppService(IntentObject):
    kind: Literal["app_service"] = "app_service"
    app_type: AppType
    runtime: str | None = None  # node, python, docker, image, ...; None for a static site
    repo: str | None = None
    branch: str | None = None
    root_dir: str | None = None
    image: str | None = None
    build_command: str | None = None
    start_command: str | None = None
    pre_deploy_command: str | None = None
    dockerfile_path: str | None = None
    docker_context: str | None = None
    publish_path: str | None = None
    region: str | None = None
    plan: str | None = None
    vcpus: float | None = None
    memory_mib: int | None = None
    instances: int = 1
    autoscaling: AppAutoscaling | None = None
    health_check_path: str | None = None
    port: int | None = None
    disk_gib: int | None = None
    disk_mount: str | None = None
    schedule: str | None = None
    env_vars: list[EnvVar] = Field(default_factory=list)
    custom_domains: list[str] = Field(default_factory=list)
    # The only addresses allowed in. None: not limited. Empty: nobody is let in.
    ip_allow_list: list[str] | None = None
    suspended: bool = False

    def references(self) -> list[str]:
        return [v.link for v in self.env_vars if v.link is not None]


class AppDatabase(IntentObject):
    kind: Literal["app_database"] = "app_database"
    engine: Literal["postgres"] = "postgres"
    engine_version: str
    region: str | None = None
    plan: str | None = None
    vcpus: float | None = None
    memory_mib: int | None = None
    disk_gib: int | None = None
    high_availability: bool = False
    database_name: str
    username: str
    read_replicas: int = 0
    suspended: bool = False


class AppCache(IntentObject):
    kind: Literal["app_cache"] = "app_cache"
    engine_version: str | None = None
    region: str | None = None
    plan: str | None = None
    memory_mib: int | None = None
    eviction_policy: str | None = None
    persistence: str | None = None
