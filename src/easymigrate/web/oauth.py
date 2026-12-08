"""Sign in with Google or GitHub: the OAuth 2.0 authorisation-code flow with PKCE, written
directly against the two providers (no auth framework).

Safety rules kept here: the `state` is signed and must match a cookie only this browser holds;
the profile must carry a *verified* email; nothing from the provider is trusted beyond that.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from easymigrate.web.settings import WebSettings

TIMEOUT_S = 10.0


class OAuthError(Exception):
    """Sign-in failed. `code` is what the visitor's browser is sent back with ("provider" or
    "unverified"); the site turns it into a fixed message, so no text from here (or from a
    crafted link) is ever shown as if it were ours."""

    def __init__(self, message: str, code: str = "provider") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Profile:
    subject: str  # the provider's own stable id for this person
    email: str  # always verified by the provider
    name: str | None


@dataclass(frozen=True)
class _Spec:
    label: str
    authorize_url: str
    token_url: str
    scope: str


SPECS: dict[str, _Spec] = {
    "google": _Spec(
        "Google",
        "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token",
        "openid email profile",
    ),
    "github": _Spec(
        "GitHub",
        "https://github.com/login/oauth/authorize",
        "https://github.com/login/oauth/access_token",
        "user:email",
    ),
}

_GOOGLE_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
_GITHUB_USER = "https://api.github.com/user"
_GITHUB_EMAILS = "https://api.github.com/user/emails"


def label(provider: str) -> str:
    return SPECS[provider].label


def callback_url(settings: WebSettings, provider: str) -> str:
    return f"{settings.api_origin.rstrip('/')}/api/auth/callback/{provider}"


# --- the signed state ------------------------------------------------------------------------


def _key(data_key: str) -> bytes:
    return hashlib.sha256(b"easymigrate-oauth-state:" + data_key.encode()).digest()


def _sign(data_key: str, provider: str, nonce: str) -> str:
    mac = hmac.new(_key(data_key), f"{provider}:{nonce}".encode(), hashlib.sha256)
    return mac.hexdigest()[:32]


def new_flow() -> tuple[str, str]:
    """(nonce, PKCE verifier) for one sign-in attempt."""
    return secrets.token_hex(16), secrets.token_urlsafe(48)


def make_state(data_key: str, provider: str, nonce: str) -> str:
    return f"{nonce}.{_sign(data_key, provider, nonce)}"


def state_is_valid(data_key: str, provider: str, state: str, cookie_nonce: str) -> bool:
    """The state must be ours, for this provider, and match the nonce this browser holds."""
    nonce, _, signature = state.partition(".")
    if not nonce or not signature or not hmac.compare_digest(nonce, cookie_nonce):
        return False
    return hmac.compare_digest(signature, _sign(data_key, provider, nonce))


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorize_url(settings: WebSettings, provider: str, state: str, verifier: str) -> str:
    creds = settings.providers[provider]
    spec = SPECS[provider]
    query = {
        "client_id": creds.client_id,
        "redirect_uri": callback_url(settings, provider),
        "response_type": "code",
        "scope": spec.scope,
        "state": state,
        "code_challenge": _challenge(verifier),
        "code_challenge_method": "S256",
    }
    if provider == "google":
        query["prompt"] = "select_account"
    return f"{spec.authorize_url}?{urlencode(query)}"


# --- the exchange ----------------------------------------------------------------------------


def _json(response: httpx.Response, what: str) -> Any:
    if response.status_code != 200:
        raise OAuthError(f"{what} failed ({response.status_code}). Try signing in again.")
    try:
        return response.json()
    except ValueError:
        raise OAuthError(f"{what} returned something unexpected. Try again.") from None


def fetch_profile(
    settings: WebSettings,
    provider: str,
    code: str,
    verifier: str,
    http: httpx.Client | None = None,
) -> Profile:
    """Trade the one-time `code` for the person's verified profile."""
    creds = settings.providers[provider]
    client = http or httpx.Client(timeout=TIMEOUT_S)
    try:
        token_response = client.post(
            SPECS[provider].token_url,
            data={
                "client_id": creds.client_id,
                "client_secret": creds.client_secret,
                "code": code,
                "redirect_uri": callback_url(settings, provider),
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
            headers={"Accept": "application/json"},
        )
        token = _json(token_response, "Getting your sign-in").get("access_token")
        if not token:
            raise OAuthError("The provider did not complete the sign-in. Try again.")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if provider == "google":
            return _google_profile(client, headers)
        return _github_profile(client, headers)
    except httpx.HTTPError:
        raise OAuthError("Could not reach the sign-in provider. Try again.") from None
    finally:
        if http is None:
            client.close()


def _google_profile(client: httpx.Client, headers: dict[str, str]) -> Profile:
    info = _json(client.get(_GOOGLE_USERINFO, headers=headers), "Reading your Google profile")
    email = info.get("email")
    if not (info.get("sub") and email and info.get("email_verified") is True):
        raise OAuthError("Your Google account has no verified email address.", "unverified")
    return Profile(subject=str(info["sub"]), email=email, name=info.get("name"))


def _github_profile(client: httpx.Client, headers: dict[str, str]) -> Profile:
    user = _json(client.get(_GITHUB_USER, headers=headers), "Reading your GitHub profile")
    emails = _json(client.get(_GITHUB_EMAILS, headers=headers), "Reading your GitHub emails")
    verified = [e for e in emails if isinstance(e, dict) and e.get("verified") and e.get("email")]
    primary = next((e for e in verified if e.get("primary")), verified[0] if verified else None)
    if not user.get("id") or primary is None:
        raise OAuthError("Your GitHub account has no verified email address.", "unverified")
    return Profile(
        subject=str(user["id"]), email=primary["email"], name=user.get("name") or user.get("login")
    )
