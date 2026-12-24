"""An in-memory Render API: enough of api.render.com for a whole workspace."""

from __future__ import annotations

from typing import Any

KEY = "rnd_" + "k" * 28
DB, KV = "dpg-abc123", "red-xyz789"
SECRET = "sk_live_do_not_store"


def service(id_: str, name: str, type_: str, **details: Any) -> dict[str, Any]:
    top = {
        k: details.pop(k)
        for k in ("repo", "branch", "rootDir", "imagePath", "suspended")
        if k in details
    }
    base = {"runtime": "node", "plan": "starter", "region": "oregon", "numInstances": 1}
    if type_ == "static_site":
        base = {}
    return {
        "id": id_,
        "name": name,
        "type": type_,
        "ownerId": "tea-1",
        "repo": f"https://github.com/acme/{name}",
        "branch": "main",
        "rootDir": "",
        "suspended": "not_suspended",
        **top,
        "serviceDetails": {**base, **details},
    }


def _cmd(build: str = "npm ci", start: str = "npm start", **extra: str) -> dict[str, str]:
    return {"buildCommand": build, "startCommand": start, **extra}


def workspace() -> dict[str, Any]:
    """path -> list of (wrapper, items), as a mutable description tests can change."""
    return {
        "/owners": ("owner", [{"id": "tea-1", "name": "Acme", "email": "a@b.c", "type": "team"}]),
        "/services": (
            "service",
            [
                service(
                    "srv-web",
                    "web",
                    "web_service",
                    envSpecificDetails=_cmd(preDeployCommand="npm run migrate"),
                    healthCheckPath="/healthz",
                    openPorts=[{"port": 3000, "protocol": "TCP"}],
                    disk={"id": "dsk-1", "name": "d", "sizeGB": 10, "mountPath": "/data"},
                    plan="standard",
                    autoscaling={
                        "enabled": True,
                        "min": 2,
                        "max": 5,
                        "criteria": {"cpu": {"enabled": True, "percentage": 70}},
                    },
                ),
                service(
                    "srv-api",
                    "internal-api",
                    "private_service",
                    runtime="docker",
                    envSpecificDetails={
                        "dockerCommand": "",
                        "dockerContext": ".",
                        "dockerfilePath": "./Dockerfile",
                    },
                ),
                service("srv-work", "worker", "background_worker", envSpecificDetails=_cmd()),
                service(
                    "srv-cron",
                    "nightly",
                    "cron_job",
                    runtime="image",
                    imagePath="docker.io/acme/job:1",
                    schedule="0 3 * * *",
                    envSpecificDetails={
                        "dockerCommand": "node job.js",
                        "dockerContext": "",
                        "dockerfilePath": "",
                    },
                ),
                service(
                    "srv-site",
                    "docs",
                    "static_site",
                    buildCommand="npm run build",
                    publishPath="dist",
                ),
                service(
                    "srv-old",
                    "old",
                    "web_service",
                    plan="free",
                    suspended="suspended",
                    envSpecificDetails=_cmd(),
                ),
                service(
                    "srv-pr",
                    "web PR #4",
                    "web_service",
                    envSpecificDetails=_cmd(),
                    parentServer={"id": "srv-web", "name": "web"},
                ),
            ],
        ),
        "/postgres": (
            "postgres",
            [
                {
                    "id": DB,
                    "name": "main-db",
                    "plan": "basic_4gb",
                    "region": "oregon",
                    "version": "16",
                    "databaseName": "app",
                    "databaseUser": "app_user",
                    "diskSizeGB": 15,
                    "highAvailabilityEnabled": False,
                    "role": "primary",
                    "readReplicas": [{"id": "dpg-r", "name": "r"}],
                    "suspended": "not_suspended",
                }
            ],
        ),
        "/key-value": (
            "keyValue",
            [
                {
                    "id": KV,
                    "name": "cache",
                    "plan": "starter",
                    "region": "oregon",
                    "version": "8",
                    "options": {"maxmemoryPolicy": "allkeys_lru", "persistenceMode": "snapshot"},
                }
            ],
        ),
        "/env-groups": (
            "envGroup",
            [{"id": "evg-1", "name": "shared", "serviceLinks": [{"id": "srv-work"}]}],
        ),
        "/services/srv-web/env-vars": (
            "envVar",
            [
                {"key": "DATABASE_URL", "value": f"postgresql://app_user:{SECRET}@{DB}-a/app"},
                {"key": "REDIS_URL", "value": f"redis://{KV}:6379"},
                {"key": "STRIPE_KEY", "value": SECRET},
                {"key": "PORT", "value": "3000"},
            ],
        ),
        "/services/srv-api/env-vars": ("envVar", [{"key": "DB_HOST", "value": f"{DB}-a"}]),
        "/services/srv-web/custom-domains": ("customDomain", [{"name": "www.acme.com"}]),
    }


DETAIL = {
    "/env-groups/evg-1": {
        "id": "evg-1",
        "envVars": [{"key": "SHARED_TOKEN", "value": SECRET}],
        "secretFiles": [{"name": "k.pem", "content": SECRET}],
    }
}


class Response:
    def __init__(self, status: int, body: Any = None, headers: dict[str, str] | None = None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def json(self) -> Any:
        return self._body


class FakeSession:
    """Stands in for requests.Session. `forbidden` paths answer 403."""

    def __init__(self, data: dict[str, Any] | None = None, forbidden: set[str] = frozenset()):
        self.data = workspace() if data is None else data
        self.forbidden = forbidden
        self.calls: list[tuple[str, dict]] = []
        self.first_answers: list[Response] = []

    def get(self, url, params, headers, timeout, allow_redirects):
        assert url.startswith("https://api.render.com/v1/") and allow_redirects is False
        path = url.removeprefix("https://api.render.com/v1")
        self.calls.append((path, dict(params)))
        if self.first_answers:
            return self.first_answers.pop(0)
        if headers["Authorization"] != f"Bearer {KEY}":
            return Response(401, {})
        if path in self.forbidden or f"/{path.rsplit('/', 1)[-1]}" in self.forbidden:
            return Response(403, {})
        if path in DETAIL:
            return Response(200, DETAIL[path])
        wrapper, items = self.data.get(path, ("envVar", []))
        start = int(params.get("cursor", 0))
        page = items[start : start + params["limit"]]
        return Response(
            200, [{wrapper: item, "cursor": str(start + i + 1)} for i, item in enumerate(page)]
        )
