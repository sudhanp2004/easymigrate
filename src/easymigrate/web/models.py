"""Plain records the hosted app stores: workspaces, accounts, audit events, job history."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class WorkspaceRecord:
    id: str
    secret_hash: str
    external_id: str
    region: str | None
    role_arn: str | None
    account_id: str | None
    created_at: datetime
    last_active_at: datetime
    gcp_project: str | None = None
    gcp_sa: str | None = None
    gcp_region: str | None = None
    user_id: str | None = None  # the owning account; None for an anonymous workspace

    @property
    def ws8(self) -> str:
        return self.id[:8]


@dataclass
class User:
    id: str
    email: str
    name: str | None
    provider: str  # "google" or "github"
    provider_subject: str  # the provider's own stable id for this person
    created_at: datetime
    last_login_at: datetime


@dataclass
class AuditEvent:
    """Who did what, when. `detail` never holds secrets or full role ARNs."""

    at: datetime
    event: str
    user_id: str | None = None
    workspace_id: str | None = None
    request_id: str | None = None
    ip_hash: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class JobHistory:
    job_id: str
    workspace_id: str
    user_id: str | None
    stage: str
    status: str
    started_at: datetime
    finished_at: datetime | None = None
    error: str | None = None
