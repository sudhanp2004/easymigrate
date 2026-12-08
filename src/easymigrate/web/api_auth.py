"""Sign in with Google or GitHub, sign out, and "my account": the visitor's migrations."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from easymigrate.web import audit, oauth, transfer
from easymigrate.web.accounts import (
    ACTIVE_COOKIE,
    OAUTH_COOKIE,
    OAUTH_COOKIE_MAX_AGE,
    SESSION_COOKIE,
    clear_account_cookies,
    is_admin,
    set_active_cookie,
    set_session_cookie,
    sign_in,
    start_session,
    token_hash,
)
from easymigrate.web.deps import (
    COOKIE,
    Ctx,
    OptUser,
    SignedIn,
    clear_workspace_cookie,
    client_ip,
)
from easymigrate.web.models import WorkspaceRecord

router = APIRouter()

LOGINS_PER_10_MIN = 30
_OAUTH_PATH = "/api/auth"


def _provider_or_404(ctx: Ctx, provider: str) -> None:
    if provider not in ctx.settings.providers:
        raise HTTPException(status_code=404, detail="That way of signing in is not available.")


def _back_to_site(ctx: Ctx, **query: str) -> RedirectResponse:
    suffix = f"?{urlencode(query)}" if query else ""
    return RedirectResponse(f"{ctx.settings.origin.rstrip('/')}/app{suffix}", status_code=302)


def _workspace_summary(rec: WorkspaceRecord, current_id: str | None) -> dict:
    return {
        "id": rec.id,
        "ws8": rec.ws8,
        "created_at": rec.created_at,
        "last_active_at": rec.last_active_at,
        "aws_account_id": rec.account_id,
        "region": rec.region,
        "gcp_project": rec.gcp_project,
        "current": rec.id == current_id,
    }


@router.get("/api/auth/providers")
def providers(ctx: Ctx) -> dict:
    return {"providers": [{"id": p, "label": oauth.label(p)} for p in ctx.settings.providers]}


@router.get("/api/auth/login/{provider}")
def login(provider: str, request: Request, ctx: Ctx) -> RedirectResponse:
    _provider_or_404(ctx, provider)
    if not ctx.store.hit(f"login:{client_ip(request)}", 600, LOGINS_PER_10_MIN):
        raise HTTPException(
            status_code=429, detail="Too many sign-in attempts. Wait a few minutes."
        )
    nonce, verifier = oauth.new_flow()
    state = oauth.make_state(ctx.settings.data_key, provider, nonce)
    response = RedirectResponse(
        oauth.authorize_url(ctx.settings, provider, state, verifier), status_code=302
    )
    response.set_cookie(
        OAUTH_COOKIE,
        f"{nonce}:{verifier}",
        max_age=OAUTH_COOKIE_MAX_AGE,
        httponly=True,
        secure=not ctx.settings.dev,
        samesite="lax",
        path=_OAUTH_PATH,
    )
    return response


@router.get("/api/auth/callback/{provider}")
def callback(
    provider: str,
    request: Request,
    ctx: Ctx,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    _provider_or_404(ctx, provider)
    nonce, _, verifier = request.cookies.get(OAUTH_COOKIE, "").partition(":")
    valid = bool(
        code
        and state
        and nonce
        and verifier
        and oauth.state_is_valid(ctx.settings.data_key, provider, state, nonce)
    )
    if error or not valid:
        audit.record(ctx, request, "login.failed", provider=provider, reason="state_or_denied")
        failed = _back_to_site(ctx, signin_error="Sign-in was cancelled or expired. Try again.")
        failed.delete_cookie(OAUTH_COOKIE, path=_OAUTH_PATH)
        return failed
    assert code is not None
    try:
        profile = oauth.fetch_profile(ctx.settings, provider, code, verifier, ctx.http)
    except oauth.OAuthError as exc:
        audit.record(ctx, request, "login.failed", provider=provider, reason="provider")
        failed = _back_to_site(ctx, signin_error=str(exc))
        failed.delete_cookie(OAUTH_COOKIE, path=_OAUTH_PATH)
        return failed
    user = sign_in(ctx, provider, profile)
    response = _back_to_site(ctx, signin="ok")
    set_session_cookie(response, start_session(ctx, user), ctx.settings)
    response.delete_cookie(OAUTH_COOKIE, path=_OAUTH_PATH)
    audit.record(ctx, request, "login", user=user, provider=provider)
    return response


@router.post("/api/auth/logout", status_code=204)
def logout(request: Request, ctx: Ctx, user: OptUser) -> Response:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        ctx.store.delete_session(token_hash(token))
    audit.record(ctx, request, "logout", user=user)
    response = Response(status_code=204)
    clear_account_cookies(response, ctx.settings)
    # The anonymous workspace cookie goes too: whoever signs in next on this browser must not
    # inherit the last person's work.
    clear_workspace_cookie(response, ctx.settings)
    return response


@router.get("/api/me")
def me(request: Request, ctx: Ctx, user: OptUser) -> dict:
    listed = [{"id": p, "label": oauth.label(p)} for p in ctx.settings.providers]
    if user is None:
        return {"user": None, "providers": listed, "workspaces": []}
    current = request.cookies.get(ACTIVE_COOKIE)
    if current is None:
        anonymous = ctx.manager.authenticate(request.cookies.get(COOKIE))
        current = anonymous.id if anonymous and anonymous.user_id == user.id else None
    owned = ctx.store.workspaces_for_user(user.id)
    if current is None and owned:
        current = owned[0].id
    return {
        "user": {
            "id": user.id,
            "email": user.email,
            "name": user.name,
            "admin": is_admin(user, ctx.settings),
            # What an operator puts in EASYMIGRATE_ADMIN_USERS to make this account an admin.
            "sign_in_id": f"{user.provider}:{user.provider_subject}",
        },
        "providers": listed,
        "workspaces": [_workspace_summary(rec, current) for rec in owned],
    }


@router.post("/api/me/workspaces/{workspace_id}/open", status_code=204)
def open_workspace(workspace_id: str, request: Request, ctx: Ctx, user: SignedIn) -> Response:
    rec = ctx.store.by_id(workspace_id)
    if rec is None or rec.user_id != user.id:
        raise HTTPException(status_code=404, detail="No such migration.")
    response = Response(status_code=204)
    set_active_cookie(response, rec.id, ctx.settings)
    audit.record(ctx, request, "workspace.open", user=user, rec=rec)
    return response


def _owned_state(ctx: Ctx, user_id: str) -> tuple[list[str], bool]:
    """(owned workspaces in which an apply may have left resources in Google Cloud, whether any
    job is running). Read from the job history: it needs no archive restored, so an unreadable
    archive can never keep someone from deleting their account."""
    risky: list[str] = []
    running = False
    for rec in ctx.store.workspaces_for_user(user_id):
        jobs = ctx.store.list_jobs(limit=500, workspace_id=rec.id)
        if transfer.history_has_resources(jobs):
            risky.append(rec.ws8)
        running = running or transfer.history_has_running(jobs)
    return risky, running


@router.delete("/api/me", status_code=204)
def delete_account(request: Request, ctx: Ctx, user: SignedIn, force: bool = False) -> Response:
    risky, running = _owned_state(ctx, user.id)
    if running:  # even with force: deleting under a running job strands cloud resources
        raise HTTPException(
            status_code=409, detail="A job is still running. Wait for it to finish, then delete."
        )
    if risky and not force:
        raise HTTPException(
            status_code=409,
            detail=(
                "EasyMigrate may have created resources in your Google Cloud project "
                f"(migration {', '.join(risky)}). Delete them with Undo first: once your account "
                "is gone, EasyMigrate can no longer remove them for you."
            ),
        )
    audit.record(ctx, request, "account.delete", user=user, workspaces=len(risky))
    for rec in ctx.store.workspaces_for_user(user.id):
        ctx.manager.delete(rec)
        ctx.forget_jobs(rec.id)
    ctx.store.delete_user(user.id)
    response = Response(status_code=204)
    clear_account_cookies(response, ctx.settings)
    clear_workspace_cookie(response, ctx.settings)
    return response
