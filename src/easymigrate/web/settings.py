"""Hosted app configuration, read from environment variables (see render.yaml) and checked once
at startup, so a mistake shows as one clear list instead of a failure on the first request."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ORIGIN = "https://easymigrate-api.onrender.com"
DEFAULT_API_ORIGIN = "https://easymigrate-api.onrender.com"


class SettingsError(RuntimeError):
    """One or more settings are missing or wrong; the message lists every one."""


@dataclass(frozen=True)
class OAuthCredentials:
    client_id: str
    client_secret: str


@dataclass(frozen=True)
class WebSettings:
    database_url: str | None
    data_key: str
    origin: str
    cfn_template_url: str
    dev: bool
    data_dir: Path
    max_concurrent_scans: int = 2
    # Hosted transfer: unset means the Transfer step is switched off.
    gcp_operator_project: str | None = None
    gcp_master_key: str | None = None
    # Public URL of this API; when set the app pings its own /api/health to stay awake.
    self_url: str | None = None
    # Accounts: where the API is reachable (OAuth callback host) and which providers are on.
    api_origin: str = DEFAULT_API_ORIGIN
    google: OAuthCredentials | None = None
    github: OAuthCredentials | None = None
    # `provider:subject` of the accounts that may read the audit trail, e.g. google:1234.
    # Pinned to the provider's own id, not an email: an address can pass to another person.
    admin_users: frozenset[str] = field(default_factory=frozenset)
    session_days: int = 30
    # The built web app (frontend/dist) to serve from this same address; None = API only.
    static_dir: Path | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> WebSettings:
        env = os.environ if env is None else env
        dev = env.get("EASYMIGRATE_WEB_DEV") == "1"
        data_key = env.get("EASYMIGRATE_DATA_KEY", "")
        if not data_key and dev:
            from cryptography.fernet import Fernet

            data_key = Fernet.generate_key().decode()
        settings = cls(
            database_url=env.get("DATABASE_URL") or None,
            data_key=data_key,
            origin=env.get("EASYMIGRATE_WEB_ORIGIN", DEFAULT_ORIGIN),
            cfn_template_url=env.get("EASYMIGRATE_CFN_TEMPLATE_URL", ""),
            gcp_operator_project=env.get("EASYMIGRATE_GCP_OPERATOR_PROJECT") or None,
            gcp_master_key=env.get("EASYMIGRATE_GCP_MASTER_KEY") or None,
            self_url=env.get("EASYMIGRATE_SELF_URL") or None,
            api_origin=env.get("EASYMIGRATE_API_ORIGIN", DEFAULT_API_ORIGIN),
            google=_credentials(env, "GOOGLE"),
            github=_credentials(env, "GITHUB"),
            admin_users=frozenset(
                u.strip() for u in env.get("EASYMIGRATE_ADMIN_USERS", "").split(",") if u.strip()
            ),
            static_dir=Path(env["EASYMIGRATE_STATIC_DIR"])
            if env.get("EASYMIGRATE_STATIC_DIR")
            else None,
            dev=dev,
            data_dir=Path(
                env.get("EASYMIGRATE_DATA_DIR") or Path(tempfile.gettempdir()) / "easymigrate-web"
            ),
        )
        settings.validate(env)
        return settings

    def validate(self, env: Mapping[str, str] | None = None) -> None:
        """Raise `SettingsError` listing everything wrong. Development (`EASYMIGRATE_WEB_DEV=1`)
        is lenient about what only a real deployment needs."""
        env = os.environ if env is None else env
        problems: list[str] = []
        if not self.data_key:
            problems.append("EASYMIGRATE_DATA_KEY is not set")
        else:
            try:
                from cryptography.fernet import Fernet

                Fernet(self.data_key.encode())
            except ValueError:
                problems.append("EASYMIGRATE_DATA_KEY is not a valid Fernet key")
        if not self.dev:
            if not self.database_url:
                problems.append("DATABASE_URL is not set (workspaces would be lost on restart)")
            if not self.cfn_template_url.startswith("https://"):
                problems.append("EASYMIGRATE_CFN_TEMPLATE_URL must be an https URL")
            for name, value in (
                ("EASYMIGRATE_WEB_ORIGIN", self.origin),
                ("EASYMIGRATE_API_ORIGIN", self.api_origin),
            ):
                if not value.startswith("https://"):
                    problems.append(f"{name} must be an https URL")
        if self.static_dir is not None and not (self.static_dir / "index.html").is_file():
            problems.append(f"EASYMIGRATE_STATIC_DIR has no index.html: {self.static_dir}")
        if bool(self.gcp_master_key) != bool(self.gcp_operator_project):
            problems.append(
                "set both EASYMIGRATE_GCP_OPERATOR_PROJECT and EASYMIGRATE_GCP_MASTER_KEY, "
                "or neither"
            )
        if self.gcp_master_key:
            try:
                if "private_key" not in json.loads(self.gcp_master_key):
                    problems.append("EASYMIGRATE_GCP_MASTER_KEY is not a service account key")
            except ValueError:
                problems.append("EASYMIGRATE_GCP_MASTER_KEY is not valid JSON")
        for provider in ("GOOGLE", "GITHUB"):
            has_id = bool(env.get(f"EASYMIGRATE_{provider}_CLIENT_ID"))
            has_secret = bool(env.get(f"EASYMIGRATE_{provider}_CLIENT_SECRET"))
            if has_id != has_secret:
                problems.append(
                    f"set both EASYMIGRATE_{provider}_CLIENT_ID and _CLIENT_SECRET, or neither"
                )
        if problems:
            raise SettingsError("invalid settings:\n  - " + "\n  - ".join(problems))

    @property
    def providers(self) -> dict[str, OAuthCredentials]:
        return {
            name: creds
            for name, creds in (("google", self.google), ("github", self.github))
            if creds is not None
        }


def _credentials(env: Mapping[str, str], provider: str) -> OAuthCredentials | None:
    client_id = env.get(f"EASYMIGRATE_{provider}_CLIENT_ID", "")
    client_secret = env.get(f"EASYMIGRATE_{provider}_CLIENT_SECRET", "")
    return OAuthCredentials(client_id, client_secret) if client_id and client_secret else None
