"""Accounts: finding or creating the person behind a sign-in, and their sessions."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import Response

from easymigrate.web.context import AppContext
from easymigrate.web.models import User
from easymigrate.web.oauth import Profile
from easymigrate.web.settings import WebSettings

SESSION_COOKIE = "em_sess"
ACTIVE_COOKIE = "em_active"  # the signed-in visitor's chosen workspace (authorised by ownership)
OAUTH_COOKIE = "em_oauth"
OAUTH_COOKIE_MAX_AGE = 600


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def sign_in(ctx: AppContext, provider: str, profile: Profile) -> User:
    """The account for this verified profile: found by the provider's own id, else a new one.

    Accounts are never merged by email. Two providers vouching for the same address is not proof
    of one person once an account can administer or move things; someone who wants both
    sign-ins to reach the same work signs in with the one they started with."""
    now = datetime.now(UTC)
    user = ctx.store.user_by_subject(provider, profile.subject)
    if user is None:
        return _create(ctx, provider, profile, now)
    user.last_login_at = now
    user.name = user.name or profile.name
    user.email = profile.email  # the provider's current, verified address
    ctx.store.update_user(user)
    return user


def _create(ctx: AppContext, provider: str, profile: Profile, now: datetime) -> User:
    user = User(
        id=secrets.token_hex(16),
        email=profile.email,
        name=profile.name,
        provider=provider,
        provider_subject=profile.subject,
        created_at=now,
        last_login_at=now,
    )
    try:
        ctx.store.create_user(user)
    except Exception:  # noqa: BLE001 - the store's own unique-violation type depends on the backend
        # Two tabs finishing the same first sign-in at once: the other one won; use its account.
        existing = ctx.store.user_by_subject(provider, profile.subject)
        if existing is None:
            raise
        return existing
    return user


def start_session(ctx: AppContext, user: User) -> str:
    """A new session for `user`; returns the token to put in the cookie (only its hash is kept)."""
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    ctx.store.create_session(
        token_hash(token), user.id, now, now + timedelta(days=ctx.settings.session_days)
    )
    return token


def set_session_cookie(response: Response, token: str, settings: WebSettings) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_days * 24 * 3600,
        httponly=True,
        secure=not settings.dev,
        samesite="lax",
        path="/",
    )


def set_active_cookie(response: Response, workspace_id: str, settings: WebSettings) -> None:
    response.set_cookie(
        ACTIVE_COOKIE,
        workspace_id,
        max_age=settings.session_days * 24 * 3600,
        httponly=True,
        secure=not settings.dev,
        samesite="lax",
        path="/",
    )


def clear_account_cookies(response: Response, settings: WebSettings) -> None:
    for name in (SESSION_COOKIE, ACTIVE_COOKIE):
        response.delete_cookie(
            name, path="/", secure=not settings.dev, httponly=True, samesite="lax"
        )


def is_admin(user: User | None, settings: WebSettings) -> bool:
    return user is not None and f"{user.provider}:{user.provider_subject}" in settings.admin_users
