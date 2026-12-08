"""Health, creating and deleting a visitor's workspace, and the state the wizard shows."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, Response

from easymigrate.core.regions import REGION_MAP
from easymigrate.ir.base import StrictModel
from easymigrate.ui.state import ProjectState, project_state
from easymigrate.web import transfer
from easymigrate.web.deps import (
    COOKIE,
    Ctx,
    Jobs,
    Proj,
    Ws,
    clear_workspace_cookie,
    client_ip,
    set_workspace_cookie,
)
from easymigrate.web.workspaces import RETENTION

router = APIRouter()

SITE_SESSIONS_PER_HOUR = 300
_WEB_STAGES = ("scan", "analyze", "resolve")


class AwsInfo(StrictModel):
    region: str | None
    role_arn: str | None
    account_id: str | None


class WebState(ProjectState):
    aws: AwsInfo | None = None
    suggested_gcp_region: str | None = None
    expires_at: datetime


@router.get("/api/health")
def health() -> dict:
    return {"ok": True}


@router.post("/api/workspaces", status_code=201)
def create_workspace(request: Request, response: Response, ctx: Ctx) -> dict:
    if not ctx.store.hit(f"ws-create:{client_ip(request)}", 3600, 10):
        raise HTTPException(
            status_code=429,
            detail="Too many new sessions from your network. Try again in an hour.",
        )
    if not ctx.store.hit("ws-create:site", 3600, SITE_SESSIONS_PER_HOUR):
        raise HTTPException(
            status_code=429,
            detail="EasyMigrate is very busy right now. Please try again in a little while.",
        )
    rec, secret = ctx.manager.create()
    set_workspace_cookie(response, secret, ctx.settings)
    return {"ws8": rec.ws8}


@router.delete("/api/workspace", status_code=204)
def delete_workspace(rec: Ws, store: Jobs, ctx: Ctx, force: bool = False) -> Response:
    if transfer.has_resources(store) and not force:
        raise HTTPException(
            status_code=409,
            detail=(
                "EasyMigrate may have created resources in your Google Cloud project. Delete "
                "them with Undo first: once your data is gone here, EasyMigrate can no longer "
                "remove them for you."
            ),
        )
    ctx.manager.delete(rec)
    ctx.forget_jobs(rec.id)
    response = Response(status_code=204)
    clear_workspace_cookie(response, ctx.settings)
    return response


@router.get("/api/project")
def get_project(request: Request, response: Response, rec: Ws, current: Proj, ctx: Ctx) -> WebState:
    base = project_state(current)
    set_workspace_cookie(response, request.cookies[COOKIE], ctx.settings)  # rolling 7 days
    aws = (
        AwsInfo(region=rec.region, role_arn=rec.role_arn, account_id=rec.account_id)
        if rec.role_arn
        else None
    )
    region = rec.region or (base.source or {}).get("region")
    return WebState(
        root="workspace",
        stages=[s for s in base.stages if s.name in _WEB_STAGES],
        source=base.source,
        target=None,
        blocked=base.blocked,
        active_job=base.active_job,
        aws=aws,
        suggested_gcp_region=REGION_MAP.get(region) if region else None,
        expires_at=rec.last_active_at + RETENTION,
    )
