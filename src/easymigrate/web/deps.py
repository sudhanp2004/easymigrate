"""FastAPI dependencies shared by every hosted route: the context, the visitor's workspace,
its project, and its job store. Module-level, so route modules can use `from __future__
import annotations` and each handler stays a plain function."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response

from easymigrate.core.project import Project
from easymigrate.ui.jobs import JobStore
from easymigrate.web.context import AppContext
from easymigrate.web.settings import WebSettings
from easymigrate.web.store import WorkspaceRecord
from easymigrate.web.workspaces import WorkspaceUnreadable

log = logging.getLogger("easymigrate.web")

COOKIE = "em_ws"
COOKIE_MAX_AGE = 7 * 24 * 3600
SESSION_ENDED = (
    "Your session has ended. Data is deleted after 7 days without activity. Start again."
)
UNREADABLE = "Your saved session can no longer be read. Start again."


def client_ip(request: Request) -> str:
    """The visitor's address for rate limits. Render's edge (Cloudflare) sets
    CF-Connecting-IP itself; X-Forwarded-For is never used, because Render passes through
    whatever the client sends in it."""
    for header in ("cf-connecting-ip", "true-client-ip"):
        value = request.headers.get(header, "").strip()
        if value:
            return value
    return request.client.host if request.client else "unknown"


def set_workspace_cookie(response: Response, secret: str, settings: WebSettings) -> None:
    response.set_cookie(
        COOKIE,
        secret,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=not settings.dev,
        samesite="lax",
        path="/",
    )


def clear_workspace_cookie(response: Response, settings: WebSettings) -> None:
    response.delete_cookie(COOKIE, path="/", secure=not settings.dev, httponly=True, samesite="lax")


def get_ctx(request: Request) -> AppContext:
    ctx: AppContext = request.app.state.ctx
    return ctx


Ctx = Annotated[AppContext, Depends(get_ctx)]


def workspace(request: Request, ctx: Ctx) -> WorkspaceRecord:
    rec = ctx.manager.authenticate(request.cookies.get(COOKIE))
    if rec is None:
        raise HTTPException(status_code=401, detail=SESSION_ENDED)
    return rec


Ws = Annotated[WorkspaceRecord, Depends(workspace)]


def project(request: Request, rec: Ws, ctx: Ctx) -> Iterator[Project]:
    try:
        current = ctx.manager.project_for(rec)
    except WorkspaceUnreadable as exc:
        log.warning("workspace %s unreadable: %s", rec.ws8, exc)
        raise HTTPException(status_code=401, detail=UNREADABLE) from None
    yield current
    if request.method not in ("GET", "HEAD"):
        ctx.manager.commit(rec)


Proj = Annotated[Project, Depends(project)]


def jobs(rec: Ws, current: Proj, ctx: Ctx) -> JobStore:
    return ctx.job_store_for(rec.id, current)


Jobs = Annotated[JobStore, Depends(jobs)]
