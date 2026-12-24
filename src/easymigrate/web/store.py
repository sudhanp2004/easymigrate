"""Where hosted data lives: workspaces and their encrypted archives, accounts and sessions, the
audit trail, job history, and the rate-limit counters.

`PostgresStore` (store_postgres.py) in production, `MemoryStore` in tests and local runs. Both
satisfy the `Store` protocol and run against the same contract tests.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Protocol

from easymigrate.web.models import AuditEvent, JobHistory, User, WorkspaceRecord
from easymigrate.web.store_postgres import PostgresStore

__all__ = [
    "AuditEvent",
    "JobHistory",
    "MemoryStore",
    "PostgresStore",
    "Store",
    "User",
    "WorkspaceRecord",
]


class Store(Protocol):
    # workspaces
    def create(self, rec: WorkspaceRecord) -> None: ...
    def by_secret_hash(self, secret_hash: str) -> WorkspaceRecord | None: ...
    def by_id(self, workspace_id: str) -> WorkspaceRecord | None: ...
    def workspaces_for_user(self, user_id: str) -> list[WorkspaceRecord]: ...
    def update(self, rec: WorkspaceRecord) -> None: ...
    def delete(self, workspace_id: str) -> None: ...
    def save_archive(self, workspace_id: str, data: bytes) -> None: ...
    def load_archive(self, workspace_id: str) -> bytes | None: ...
    def idle_connected(self, cutoff: datetime) -> list[WorkspaceRecord]:
        """Workspaces with no account that hold a Google access account and have been idle since
        before `cutoff`."""
        ...

    def release_access(self, workspace_id: str, cutoff: datetime) -> bool:
        """Clear the Google fields of an account-less workspace idle since before `cutoff`, and
        nothing else. False when it no longer qualifies (the visitor came back)."""
        ...

    def inactive_since(self, cutoff: datetime, user_cutoff: datetime | None = None) -> list[str]:
        """Workspaces idle since before `cutoff` (anonymous) or `user_cutoff` (owned by an
        account; defaults to `cutoff`)."""
        ...

    # accounts
    def create_user(self, user: User) -> None: ...
    def user_by_id(self, user_id: str) -> User | None: ...
    def user_by_subject(self, provider: str, subject: str) -> User | None: ...
    def user_by_email(self, email: str) -> User | None: ...
    def update_user(self, user: User) -> None: ...
    def list_users(self, limit: int = 200) -> list[User]:
        """Newest accounts first."""
        ...

    def delete_user(self, user_id: str) -> None: ...
    def create_session(
        self, token_hash: str, user_id: str, created_at: datetime, expires_at: datetime
    ) -> None: ...
    def user_for_session(self, token_hash: str, now: datetime) -> User | None: ...
    def delete_session(self, token_hash: str) -> None: ...
    def prune_sessions(self, now: datetime) -> None: ...

    # traceability
    def add_audit(self, event: AuditEvent) -> None: ...
    def list_audit(
        self,
        limit: int = 100,
        user_id: str | None = None,
        workspace_id: str | None = None,
        since: datetime | None = None,
    ) -> list[AuditEvent]: ...
    def upsert_job(self, job: JobHistory) -> None: ...
    def list_jobs(
        self,
        limit: int = 100,
        user_id: str | None = None,
        workspace_id: str | None = None,
        since: datetime | None = None,
    ) -> list[JobHistory]: ...

    # rate limits
    def hit(self, key: str, window_s: int, limit: int, now: datetime | None = None) -> bool: ...
    def prune_rate_hits(self, cutoff: datetime) -> None: ...


def _now() -> datetime:
    return datetime.now(UTC)


class MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: dict[str, WorkspaceRecord] = {}
        self._archives: dict[str, bytes] = {}
        self._hits: dict[str, list[datetime]] = {}
        self._users: dict[str, User] = {}
        self._sessions: dict[str, tuple[str, datetime]] = {}
        self._audit: list[AuditEvent] = []
        self._jobs: dict[str, JobHistory] = {}

    # workspaces ---------------------------------------------------------------------------
    def create(self, rec: WorkspaceRecord) -> None:
        with self._lock:
            self._records[rec.id] = replace(rec)

    def by_secret_hash(self, secret_hash: str) -> WorkspaceRecord | None:
        with self._lock:
            for rec in self._records.values():
                if rec.secret_hash == secret_hash:
                    return replace(rec)
        return None

    def by_id(self, workspace_id: str) -> WorkspaceRecord | None:
        with self._lock:
            rec = self._records.get(workspace_id)
            return replace(rec) if rec else None

    def workspaces_for_user(self, user_id: str) -> list[WorkspaceRecord]:
        with self._lock:
            owned = [replace(r) for r in self._records.values() if r.user_id == user_id]
        return sorted(owned, key=lambda r: r.last_active_at, reverse=True)

    def update(self, rec: WorkspaceRecord) -> None:
        with self._lock:
            if rec.id in self._records:
                self._records[rec.id] = replace(rec)

    def delete(self, workspace_id: str) -> None:
        with self._lock:
            self._records.pop(workspace_id, None)
            self._archives.pop(workspace_id, None)

    def save_archive(self, workspace_id: str, data: bytes) -> None:
        with self._lock:
            if workspace_id in self._records:
                self._archives[workspace_id] = data

    def load_archive(self, workspace_id: str) -> bytes | None:
        with self._lock:
            return self._archives.get(workspace_id)

    def idle_connected(self, cutoff: datetime) -> list[WorkspaceRecord]:
        with self._lock:
            return [
                replace(r)
                for r in self._records.values()
                if r.gcp_sa and r.user_id is None and r.last_active_at < cutoff
            ]

    def release_access(self, workspace_id: str, cutoff: datetime) -> bool:
        with self._lock:
            rec = self._records.get(workspace_id)
            if rec is None or rec.user_id is not None or rec.last_active_at >= cutoff:
                return False
            rec.gcp_sa = rec.gcp_project = rec.gcp_region = None
            return True

    def inactive_since(self, cutoff: datetime, user_cutoff: datetime | None = None) -> list[str]:
        user_cutoff = user_cutoff or cutoff
        with self._lock:
            return sorted(
                r.id
                for r in self._records.values()
                if r.last_active_at < (user_cutoff if r.user_id else cutoff)
            )

    # accounts -----------------------------------------------------------------------------
    def create_user(self, user: User) -> None:
        with self._lock:
            self._users[user.id] = replace(user)

    def user_by_id(self, user_id: str) -> User | None:
        with self._lock:
            user = self._users.get(user_id)
            return replace(user) if user else None

    def user_by_subject(self, provider: str, subject: str) -> User | None:
        with self._lock:
            for user in self._users.values():
                if user.provider == provider and user.provider_subject == subject:
                    return replace(user)
        return None

    def user_by_email(self, email: str) -> User | None:
        with self._lock:
            for user in self._users.values():
                if user.email.lower() == email.lower():
                    return replace(user)
        return None

    def update_user(self, user: User) -> None:
        with self._lock:
            if user.id in self._users:
                self._users[user.id] = replace(user)

    def list_users(self, limit: int = 200) -> list[User]:
        with self._lock:
            users = [replace(u) for u in self._users.values()]
        return sorted(users, key=lambda u: u.created_at, reverse=True)[:limit]

    def delete_user(self, user_id: str) -> None:
        with self._lock:
            self._users.pop(user_id, None)
            self._sessions = {h: v for h, v in self._sessions.items() if v[0] != user_id}
            for event in self._audit:
                if event.user_id == user_id:
                    event.user_id = None
            for job in self._jobs.values():
                if job.user_id == user_id:
                    job.user_id = None
            for rec in self._records.values():
                if rec.user_id == user_id:
                    rec.user_id = None

    def create_session(
        self, token_hash: str, user_id: str, created_at: datetime, expires_at: datetime
    ) -> None:
        with self._lock:
            self._sessions[token_hash] = (user_id, expires_at)

    def user_for_session(self, token_hash: str, now: datetime) -> User | None:
        with self._lock:
            entry = self._sessions.get(token_hash)
            if entry is None or entry[1] <= now:
                return None
            user = self._users.get(entry[0])
            return replace(user) if user else None

    def delete_session(self, token_hash: str) -> None:
        with self._lock:
            self._sessions.pop(token_hash, None)

    def prune_sessions(self, now: datetime) -> None:
        with self._lock:
            self._sessions = {h: v for h, v in self._sessions.items() if v[1] > now}

    # traceability -------------------------------------------------------------------------
    def add_audit(self, event: AuditEvent) -> None:
        with self._lock:
            self._audit.append(replace(event))

    def list_audit(
        self,
        limit: int = 100,
        user_id: str | None = None,
        workspace_id: str | None = None,
        since: datetime | None = None,
    ) -> list[AuditEvent]:
        with self._lock:
            events = [
                replace(e)
                for e in self._audit
                if (user_id is None or e.user_id == user_id)
                and (workspace_id is None or e.workspace_id == workspace_id)
                and (since is None or e.at >= since)
            ]
        return sorted(events, key=lambda e: e.at, reverse=True)[:limit]

    def upsert_job(self, job: JobHistory) -> None:
        with self._lock:
            self._jobs[job.job_id] = replace(job)

    def list_jobs(
        self,
        limit: int = 100,
        user_id: str | None = None,
        workspace_id: str | None = None,
        since: datetime | None = None,
    ) -> list[JobHistory]:
        with self._lock:
            jobs = [
                replace(j)
                for j in self._jobs.values()
                if (user_id is None or j.user_id == user_id)
                and (workspace_id is None or j.workspace_id == workspace_id)
                and (since is None or j.started_at >= since)
            ]
        return sorted(jobs, key=lambda j: j.started_at, reverse=True)[:limit]

    # rate limits --------------------------------------------------------------------------
    def hit(self, key: str, window_s: int, limit: int, now: datetime | None = None) -> bool:
        now = now or _now()
        cutoff = now - timedelta(seconds=window_s)
        with self._lock:
            hits = [at for at in self._hits.get(key, []) if at > cutoff]
            allowed = len(hits) < limit
            if allowed:
                hits.append(now)
            self._hits[key] = hits
            return allowed

    def prune_rate_hits(self, cutoff: datetime) -> None:
        with self._lock:
            self._hits = {k: [at for at in v if at > cutoff] for k, v in self._hits.items() if v}
