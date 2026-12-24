"""Render services → Cloud Run (and Cloud Storage for static sites)."""

from __future__ import annotations

from easymigrate.differences.model import Strategy
from easymigrate.differences.rules.render_gcp.base import MANUAL, RenderRule
from easymigrate.ir.apps import AppService
from easymigrate.ir.base import IRDocument

# Languages Google Cloud's buildpacks build from source without a Dockerfile.
BUILDPACK_RUNTIMES = frozenset({"node", "python", "go", "ruby"})
# Cloud Run: vCPUs → the most memory (MiB) an instance of that size may have, and the least.
CLOUD_RUN_SIZES: tuple[tuple[int, int, int], ...] = (
    (1, 512, 4096),
    (2, 512, 8192),
    (4, 2048, 16384),
    (8, 4096, 32768),
)


def _services(ir: IRDocument) -> list[AppService]:
    return ir.of_kind(AppService)


def _containers(ir: IRDocument) -> list[AppService]:
    return [s for s in _services(ir) if s.app_type != "static"]


def cloud_run_size(vcpus: float | None, memory_mib: int | None) -> tuple[int, int, bool]:
    """(vCPUs, memory MiB, whether it is as large as the source) for the nearest Cloud Run size
    that is no smaller than the source."""
    want_cpu, want_memory = vcpus or 1, memory_mib or 512
    for cpu, least, most in CLOUD_RUN_SIZES:
        if cpu >= want_cpu and most >= want_memory:
            return cpu, max(want_memory, least), True
    cpu, _least, most = CLOUD_RUN_SIZES[-1]
    return cpu, most, False


class AppSuspended(RenderRule):
    id = "APP-SUSPENDED"
    title = "A suspended service is not running today"
    impact = (
        "The service is suspended on Render. Creating it on Google Cloud would start it, and "
        "start paying for it."
    )
    strategies = (
        Strategy(
            id="skip", title="Leave it out", effect="nothing is generated for it", risk="none"
        ),
        Strategy(
            id="create",
            title="Create it anyway",
            effect="it is generated like a running service and starts when it is applied",
            risk="low",
        ),
    )
    default = "skip"

    def subjects(self, ir):
        return [s for s in _services(ir) if s.suspended]

    def excludes(self, strategy_id):
        return strategy_id == "skip"


class AppStatic(RenderRule):
    id = "APP-STATIC"
    title = "A static site becomes a public bucket, without its CDN or HTTPS domain"
    impact = (
        "Render builds the site, serves it from a CDN and gives it HTTPS on your domain. Cloud "
        "Storage serves the files, but you build and upload them, and your own domain with HTTPS "
        "needs a load balancer or Firebase Hosting in front. Redirect and rewrite rules (often "
        "used by single-page apps) and custom headers are not carried over."
    )
    strategies = (
        Strategy(
            id="bucket",
            title="Public storage bucket",
            effect="an empty bucket set up to serve the site; anyone can read what you upload",
            risk="medium",
        ),
        MANUAL,
    )
    default = "bucket"

    def subjects(self, ir):
        return [s for s in _services(ir) if s.app_type == "static"]


class AppBuild(RenderRule):
    id = "APP-BUILD"
    title = "Google Cloud does not build your repository on every push"
    impact = (
        "Render builds and deploys from your Git repository. Cloud Run only runs a finished "
        "container image, so the image has to be built and pushed before the service can be "
        "created, and again for each release."
    )
    strategies = (
        Strategy(
            id="buildpack",
            title="Build without a Dockerfile",
            effect=(
                "Google's buildpacks build the image from source; the start command goes in a "
                "Procfile. The README lists the exact commands"
            ),
            risk="medium",
        ),
        Strategy(
            id="dockerfile",
            title="Build from a Dockerfile",
            effect="Cloud Build builds the image from a Dockerfile in the repository",
            risk="low",
        ),
        MANUAL,
    )
    default = "buildpack"

    def subjects(self, ir):
        return [s for s in _containers(ir) if s.runtime != "image"]

    def context(self, obj):
        return {"runtime": obj.runtime, "repo": obj.repo}

    def allowed_strategies(self, diff):
        if diff.context.get("runtime") in BUILDPACK_RUNTIMES:
            return self.strategies
        return tuple(s for s in self.strategies if s.id != "buildpack")

    def default_strategy(self, diff):
        return "buildpack" if diff.context.get("runtime") in BUILDPACK_RUNTIMES else "dockerfile"

    def hints(self, obj, diff, strategy_id):
        return {"build": strategy_id}


class AppSize(RenderRule):
    id = "APP-SIZE"
    title = "Cloud Run has its own instance sizes"
    impact = (
        "Render plans combine CPU and memory differently from Cloud Run. EasyMigrate picks the "
        "smallest Cloud Run size that is no smaller than the plan, up to Cloud Run's maximum."
    )
    strategies = (
        Strategy(
            id="nearest",
            title="Nearest size that is not smaller",
            effect="CPU and memory at least match the Render plan, up to 8 vCPUs and 32 GiB",
            risk="low",
        ),
        MANUAL,
    )
    default = "nearest"

    def subjects(self, ir):
        return [
            s
            for s in _containers(ir)
            if cloud_run_size(s.vcpus, s.memory_mib)[:2] != (s.vcpus, s.memory_mib)
        ]

    def context(self, obj):
        cpu, memory, enough = cloud_run_size(obj.vcpus, obj.memory_mib)
        return {
            "plan": obj.plan,
            "source_vcpus": obj.vcpus,
            "source_memory_mib": obj.memory_mib,
            "vcpus": cpu,
            "memory_mib": memory,
            "smaller_than_source": not enough,
        }

    def hints(self, obj, diff, strategy_id):
        return {"vcpus": diff.context["vcpus"], "memory_mib": diff.context["memory_mib"]}

    def risk_for(self, diff, strategy_id):
        if strategy_id == "nearest" and diff.context.get("smaller_than_source"):
            return "high"
        return super().risk_for(diff, strategy_id)


class AppScaling(RenderRule):
    id = "APP-SCALING"
    title = "Cloud Run can stop when nobody is visiting"
    impact = (
        "A paid Render service always runs. Cloud Run can keep instances running too, or drop to "
        "zero between requests: cheaper, but the first visitor waits while it starts, and "
        "background work between requests stops."
    )
    strategies = (
        Strategy(
            id="always_on",
            title="Keep it running",
            effect="as many instances stay up as on Render, with CPU always available",
            risk="none",
        ),
        Strategy(
            id="scale_to_zero",
            title="Stop when idle",
            effect="no instance runs without traffic; you pay only while requests are handled",
            risk="medium",
        ),
    )
    default = "always_on"

    def subjects(self, ir):
        return [s for s in _services(ir) if s.app_type in ("web", "private")]

    def context(self, obj):
        return {"plan": obj.plan, "instances": obj.instances}

    def default_strategy(self, diff):
        # Free Render services already sleep when idle.
        return "scale_to_zero" if diff.context.get("plan") == "free" else "always_on"

    def hints(self, obj, diff, strategy_id):
        return {"always_on": strategy_id == "always_on"}


class AppDisk(RenderRule):
    id = "APP-DISK"
    title = "Cloud Run has no persistent disk"
    impact = (
        "The service keeps files on a Render disk. Cloud Run's own file system is lost on every "
        "restart. A storage bucket can be mounted in its place, but it has no file locking and "
        "is slower, so a database file such as SQLite must not live there. Files already on the "
        "disk are not copied."
    )
    strategies = (
        Strategy(
            id="bucket_mount",
            title="Mount a storage bucket",
            effect="files written to the same path are kept in a Cloud Storage bucket",
            risk="high",
            risk_note="no file locking; not safe for SQLite or other database files",
        ),
        Strategy(
            id="ephemeral",
            title="No persistent files",
            effect="anything written to the path is lost when an instance restarts",
            risk="high",
        ),
        MANUAL,
    )
    default = "bucket_mount"

    def subjects(self, ir):
        # A disk on a scheduled job does not exist on Render.
        return [s for s in _containers(ir) if s.disk_gib and s.disk_mount]

    def context(self, obj):
        return {"disk_gib": obj.disk_gib, "mount_path": obj.disk_mount}

    def hints(self, obj, diff, strategy_id):
        return {"disk_bucket": strategy_id == "bucket_mount"}


class AppPrivate(RenderRule):
    id = "APP-PRIVATE"
    title = "Private services are reached differently"
    impact = (
        "On Render, services in one workspace call a private service by its short name. Cloud Run "
        "gives every service an https address instead, so whatever calls this one needs the new "
        "address, and permission to use it. Only HTTP traffic is supported; a service speaking "
        "another protocol will not work on Cloud Run."
    )
    strategies = (
        Strategy(
            id="signed_calls",
            title="Only signed calls from your services",
            effect=(
                "the address is on the internet but answers only callers that send a Google "
                "identity token; the other migrated services are allowed to"
            ),
            risk="medium",
        ),
        Strategy(
            id="internal_only",
            title="Only from inside your network",
            effect=(
                "the address answers only inside your Google Cloud network; you must route the "
                "callers' traffic through that network"
            ),
            risk="medium",
        ),
        MANUAL,
    )
    default = "signed_calls"

    def subjects(self, ir):
        return [s for s in _services(ir) if s.app_type == "private"]

    def hints(self, obj, diff, strategy_id):
        return {"private": strategy_id}


class AppIpAllowList(RenderRule):
    id = "APP-IP-ALLOWLIST"
    title = "Only certain addresses may reach it today"
    impact = (
        "On Render this is limited to a list of IP addresses. Cloud Run and Cloud Storage cannot "
        "do that by themselves; it takes a load balancer with Cloud Armor in front, which "
        "EasyMigrate does not create yet."
    )
    strategies = (
        Strategy(
            id="closed",
            title="Keep it closed to the public",
            effect="it is created, but nobody outside your project can open it until you allow it",
            risk="low",
        ),
        Strategy(
            id="open",
            title="Open it to everyone",
            effect="the address list is dropped and anyone on the internet can reach it",
            risk="high",
        ),
        MANUAL,
    )
    default = "closed"

    def subjects(self, ir):
        return [
            s
            for s in _services(ir)
            if s.app_type in ("web", "static") and s.ip_allow_list is not None
        ]

    def context(self, obj):
        return {"allowed": obj.ip_allow_list}

    def hints(self, obj, diff, strategy_id):
        return {"closed": strategy_id == "closed"}


class AppPreDeploy(RenderRule):
    id = "APP-PRE-DEPLOY"
    title = "The pre-deploy command does not run by itself"
    impact = (
        "Render runs this command before each release, usually for database migrations. Cloud Run "
        "has no such step; run it yourself, or in your deploy pipeline, before the new version "
        "takes traffic."
    )
    strategies = (
        Strategy(
            id="note_only",
            title="Understood",
            effect="the command is listed in the report and not run",
            risk="medium",
        ),
    )
    default = "note_only"

    def subjects(self, ir):
        return [s for s in _containers(ir) if s.pre_deploy_command]

    def context(self, obj):
        return {"command": obj.pre_deploy_command}


class AppVariables(RenderRule):
    id = "APP-VARIABLES"
    title = "Environment variable values are left for you to fill in"
    impact = (
        "EasyMigrate keeps the names of environment variables, never their values. The ones that "
        "pointed at a migrated database or cache are connected to the new one; you supply the "
        "rest before applying, otherwise they are empty."
    )
    strategies = (
        Strategy(
            id="terraform_variables",
            title="Fill them in as Terraform variables",
            effect="every name is set on the service, with its value read from a variable",
            risk="medium",
            risk_note="Terraform state holds the values; keep it private",
        ),
        Strategy(
            id="omit",
            title="Leave them out",
            effect="only connections to migrated databases and caches are set",
            risk="high",
        ),
    )
    default = "terraform_variables"

    def subjects(self, ir):
        return [s for s in _containers(ir) if any(v.link is None for v in s.env_vars)]

    def context(self, obj):
        return {"names": [v.key for v in obj.env_vars if v.link is None]}

    def hints(self, obj, diff, strategy_id):
        return {"omit_variables": strategy_id == "omit"}


class AppDomain(RenderRule):
    id = "APP-DOMAIN"
    title = "Your domains keep pointing at Render until you move them"
    impact = (
        "The new service gets its own run.app address. Nothing changes for your visitors until "
        "you add the domain in Google Cloud and change its DNS record, so you can test first."
    )
    strategies = (
        Strategy(
            id="note_only",
            title="Understood",
            effect="the domains are listed in the report; you switch them when you are ready",
            risk="low",
        ),
    )
    default = "note_only"

    def subjects(self, ir):
        return [s for s in _services(ir) if s.custom_domains]

    def context(self, obj):
        return {"domains": obj.custom_domains}
