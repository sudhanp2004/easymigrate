"""FastAPI dependencies shared by every hosted route: the context, the visitor's workspace,
its project, and its job store. Module-level, so route modules can use `from __future__
import annotations` and each handler stays a plain function."""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response

from easymigrate.core.project import Project
from easymigrate.ui.jobs import JobStore
from easymigrate.web.accounts import (
    ACTIVE_COOKIE,
    SESSION_COOKIE,
    is_admin,
    token_hash,
)
from easymigrate.web.context import AppContext
from easymigrate.web.models import User, WorkspaceRecord
from easymigrate.web.settings import WebSettings
from easymigrate.web.workspaces import WorkspaceUnreadable

log = logging.getLogger("easymigrate.web")

COOKIE = "em_ws"
COOKIE_MAX_AGE = 7 * 24 * 3600
SESSION_ENDED = (
    "Your session has ended. Data is deleted after 7 days without activity. Start again."
)
UNREADABLE = "Your saved session can no longer be read. Start again."
OWNED_NEEDS_SIGN_IN = "This migration belongs to an account. Sign in to continue."


def client_ip(request: Request) -> str:
    """The visitor's address for rate limits. Render's edge (Cloudflare) sets
    CF-Connecting-IP itself; X-Forwarded-For is never used, because Render passes through
    whatever the client sends in it."""
    for header in ("cf-connecting-ip", "true-client-ip"):
        value = request.headers.get(header, "").strip()
        if value:
            return _network_of(value)
    return _network_of(request.client.host) if request.client else "unknown"


def _network_of(address: str) -> str:
    """One person on IPv6 has a whole /64 to choose addresses from, so limits are kept per /64."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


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


SIGN_IN_REQUIRED = "Sign in to move things to Google Cloud."


def current_user(request: Request, ctx: Ctx) -> User | None:
    """The signed-in account, from the session cookie; None for an anonymous visitor."""
    token = request.cookies.get(SESSION_COOKIE)
    user = ctx.store.user_for_session(token_hash(token), datetime.now(UTC)) if token else None
    request.state.user_id = user.id if user else None
    return user


OptUser = Annotated[User | None, Depends(current_user)]


def require_user(user: OptUser) -> User:
    """For actions that need an account. 403, not 401: the visitor is not "logged out of a
    session", they simply have to sign in first (a 401 means their workspace ended)."""
    if user is None:
        raise HTTPException(status_code=403, detail=SIGN_IN_REQUIRED)
    return user


SignedIn = Annotated[User, Depends(require_user)]


def require_admin(user: SignedIn, ctx: Ctx) -> User:
    if not is_admin(user, ctx.settings):
        raise HTTPException(status_code=403, detail="Admins only.")
    return user


Admin = Annotated[User, Depends(require_admin)]


def workspace(request: Request, ctx: Ctx, user: OptUser) -> WorkspaceRecord:
    """The visitor's workspace. A signed-in visitor uses the workspace they chose (it must be
    theirs); anyone else uses the one their secret cookie names. A signed-in visitor who
    arrives with an anonymous workspace keeps it: it is attached to their account."""
    if user is not None:
        chosen = request.cookies.get(ACTIVE_COOKIE)
        owned = ctx.manager.authenticate_owned(chosen, user.id) if chosen else None
        if owned is not None:
            request.state.workspace_id = owned.id
            return owned
    rec = ctx.manager.authenticate(request.cookies.get(COOKIE))
    if rec is not None and rec.user_id is not None and rec.user_id != getattr(user, "id", None):
        # Once a migration belongs to an account the anonymous cookie is no longer a key to it.
        if user is None:
            raise HTTPException(status_code=401, detail=OWNED_NEEDS_SIGN_IN)
        rec = None  # a stale cookie from someone else's session: ignore it, use the user's own
    if rec is None and user is not None:
        # A returning visitor on a new browser: continue with their latest migration.
        owned_all = ctx.store.workspaces_for_user(user.id)
        if owned_all:
            request.state.workspace_id = owned_all[0].id
            return owned_all[0]
    if rec is None:
        raise HTTPException(status_code=401, detail=SESSION_ENDED)
    if user is not None and rec.user_id is None:
        rec.user_id = user.id
        ctx.store.update(rec)
    request.state.workspace_id = rec.id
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
