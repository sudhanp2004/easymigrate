"""Shared state of one running server: settings, workspace manager, slots, operator.

Everything a route needs lives on one `AppContext` (`app.state.ctx`). Routes get it through
`deps.get_ctx`, so handlers are plain module-level functions instead of closures.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from easymigrate.core import registry
from easymigrate.core.project import Project
from easymigrate.ui.jobs import JobRecord, JobStore
from easymigrate.web.models import JobHistory
from easymigrate.web.settings import WebSettings
from easymigrate.web.store import Store
from easymigrate.web.workspaces import WorkspaceManager

SLOT_TTL = timedelta(minutes=20)
HEAVY_SLOT_TTL = timedelta(minutes=90)


class ScanSlots:
    """At most `limit` jobs at once on this instance. A slot older than its lifetime counts
    as free: a thread stuck in a network call cannot be killed, but it must not block
    everyone."""

    def __init__(self, limit: int, ttl: timedelta = SLOT_TTL) -> None:
        self.limit = limit
        self.ttl = ttl
        self._held: dict[str, datetime] = {}
        self._lock = threading.Lock()

    def acquire(self, key: str, now: datetime | None = None) -> bool:
        now = now or datetime.now(UTC)
        with self._lock:
            self._held = {k: t for k, t in self._held.items() if now - t < self.ttl}
            if key not in self._held and len(self._held) >= self.limit:
                return False
            self._held[key] = now
            return True

    def release(self, key: str) -> None:
        with self._lock:
            self._held.pop(key, None)

    def active(self) -> int:
        with self._lock:
            return len(self._held)


@dataclass
class AppContext:
    settings: WebSettings
    manager: WorkspaceManager
    source: Any  # the AWS source seam (registry.source_for("aws"))
    slots: ScanSlots
    heavy: ScanSlots
    operator: Any = None  # registry.GcpOperator, or None when transfer is switched off
    render: Any = field(default_factory=registry.RenderSource)  # the Render source seam
    http: Any = None  # an httpx.Client for sign-in calls; None builds one per call
    _job_stores: dict[str, JobStore] = field(default_factory=dict)
    _job_stores_lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def store(self) -> Store:
        return self.manager.store

    def job_store_for(self, workspace_id: str, project: Project) -> JobStore:
        with self._job_stores_lock:
            store = self._job_stores.get(workspace_id)
            if store is None or store.project.root != project.root:
                store = self._job_stores[workspace_id] = JobStore(
                    project, listener=lambda record: self._record_job(workspace_id, record)
                )
            return store

    def _record_job(self, workspace_id: str, record: JobRecord) -> None:
        owner = self.store.by_id(workspace_id)
        self.store.upsert_job(
            JobHistory(
                job_id=record.id,
                workspace_id=workspace_id,
                user_id=owner.user_id if owner else None,
                stage=record.stage,
                status=record.status,
                started_at=record.started_at,
                finished_at=record.finished_at,
                error=(record.error or None) and record.error[:2000],
            )
        )

    def forget_jobs(self, workspace_id: str) -> None:
        with self._job_stores_lock:
            self._job_stores.pop(workspace_id, None)
