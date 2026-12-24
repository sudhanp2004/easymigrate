"""Mounts the hosted API: the routers of each concern, plus the review and job routes the
local UI shares (scoped here to the visitor's workspace)."""

from __future__ import annotations

from fastapi import FastAPI

from easymigrate.ui.routes import jobs as job_routes
from easymigrate.ui.routes import review as review_routes
from easymigrate.ui.routes.deps import RouteDeps
from easymigrate.web import (
    api_admin,
    api_auth,
    api_aws,
    api_download,
    api_render,
    api_scan,
    api_usage,
    api_workspace,
    deps,
    transfer,
)
from easymigrate.web.context import HEAVY_SLOT_TTL, SLOT_TTL, ScanSlots

__all__ = ["HEAVY_SLOT_TTL", "SLOT_TTL", "ScanSlots", "register"]


def register(app: FastAPI) -> None:
    shared = RouteDeps(project=deps.project, jobs=deps.jobs, reads=[], mutating=[])
    review_routes.register(app, shared)
    job_routes.register(app, shared)
    for router in (
        api_workspace.router,
        api_auth.router,
        api_admin.router,
        api_aws.router,
        api_scan.router,
        api_render.router,
        api_usage.router,
        api_download.router,
        transfer.router,
    ):
        app.include_router(router)
