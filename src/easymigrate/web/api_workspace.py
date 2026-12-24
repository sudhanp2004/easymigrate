"""Health, creating and deleting a visitor's workspace, and the state the wizard shows."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, Response

from easymigrate.core.regions import suggested_gcp_region
from easymigrate.ir.base import StrictModel
from easymigrate.ui.state import ProjectState, project_state
from easymigrate.web import audit, transfer
from easymigrate.web.accounts import ACTIVE_COOKIE, set_active_cookie
from easymigrate.web.deps import (
    COOKIE,
    Ctx,
    Jobs,
    OptUser,
    Proj,
    Ws,
    clear_workspace_cookie,
    client_ip,
    set_workspace_cookie,
)
from easymigrate.web.workspaces import ACCOUNT_RETENTION, RETENTION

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
def create_workspace(request: Request, response: Response, ctx: Ctx, user: OptUser) -> dict:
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
    rec, secret = ctx.manager.create(user_id=user.id if user else None)
    set_workspace_cookie(response, secret, ctx.settings)
    if user is not None:  # the new migration becomes the one they are working on
        set_active_cookie(response, rec.id, ctx.settings)
    audit.record(ctx, request, "workspace.create", user=user, rec=rec)
    return {"ws8": rec.ws8}


@router.delete("/api/workspace", status_code=204)
def delete_workspace(
    request: Request, rec: Ws, store: Jobs, ctx: Ctx, force: bool = False
) -> Response:
    if store.active() is not None:  # even with force: it would strand a running job
        raise HTTPException(
            status_code=409, detail="A job is still running. Wait for it to finish, then delete."
        )
    if transfer.has_resources(store) and not force:
        raise HTTPException(
            status_code=409,
            detail=(
                "EasyMigrate may have created resources in your Google Cloud project. Delete "
                "them with Undo first: once your data is gone here, EasyMigrate can no longer "
                "remove them for you."
            ),
        )
    audit.record(ctx, request, "workspace.delete", rec=rec)
    ctx.manager.delete(rec)
    ctx.forget_jobs(rec.id)
    response = Response(status_code=204)
    clear_workspace_cookie(response, ctx.settings)
    if request.cookies.get(ACTIVE_COOKIE) == rec.id:
        response.delete_cookie(ACTIVE_COOKIE, path="/")
    return response


@router.get("/api/project")
def get_project(request: Request, response: Response, rec: Ws, current: Proj, ctx: Ctx) -> WebState:
    base = project_state(current)
    # Keep the cookies rolling: whichever of them this visitor actually has.
    if COOKIE in request.cookies:
        set_workspace_cookie(response, request.cookies[COOKIE], ctx.settings)
    if rec.user_id and ACTIVE_COOKIE in request.cookies:
        set_active_cookie(response, request.cookies[ACTIVE_COOKIE], ctx.settings)
    aws = (
        AwsInfo(region=rec.region, role_arn=rec.role_arn, account_id=rec.account_id)
        if rec.role_arn
        else None
    )
    region = (base.source or {}).get("region") or rec.region
    return WebState(
        root="workspace",
        stages=[s for s in base.stages if s.name in _WEB_STAGES],
        source=base.source,
        target=None,
        blocked=base.blocked,
        active_job=base.active_job,
        aws=aws,
        suggested_gcp_region=suggested_gcp_region(region) if region else None,
        expires_at=rec.last_active_at + (ACCOUNT_RETENTION if rec.user_id else RETENTION),
    )
