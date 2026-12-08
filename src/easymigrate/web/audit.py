"""The audit trail: who did what, when. One call per meaningful action.

Never put secrets, passwords, tokens or full role ARNs in `detail`: this table is read by
admins and kept longer than the work it describes.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import Request

from easymigrate.web.context import AppContext
from easymigrate.web.models import AuditEvent, User, WorkspaceRecord

log = logging.getLogger("easymigrate.web")


def ip_hash(ip: str, key: str) -> str:
    """A stable, non-reversible tag for an address: enough to see "the same visitor" without
    keeping the address itself."""
    return hashlib.sha256(f"{key}:{ip}".encode()).hexdigest()[:16]


def record(
    ctx: AppContext,
    request: Request,
    event: str,
    *,
    user: User | None = None,
    rec: WorkspaceRecord | None = None,
    **detail: Any,
) -> None:
    """Write one audit event (and a matching log line). Failing to audit never fails the
    request: it is logged and the request goes on."""
    from easymigrate.web.deps import client_ip  # deferred: deps imports this package's context

    user_id = user.id if user else (rec.user_id if rec else None)
    workspace_id = rec.id if rec else None
    request_id = getattr(request.state, "request_id", None)
    try:
        ctx.store.add_audit(
            AuditEvent(
                at=datetime.now(UTC),
                event=event,
                user_id=user_id,
                workspace_id=workspace_id,
                request_id=request_id,
                ip_hash=ip_hash(client_ip(request), ctx.settings.data_key),
                detail=detail,
            )
        )
    except Exception:  # noqa: BLE001 - auditing must not take the request down with it
        log.exception("could not write audit event %s", event)
    log.info(
        event,
        extra={
            "event": event,
            "request_id": request_id,
            "actor": user_id or "anonymous",
            "workspace": workspace_id[:8] if workspace_id else None,
            "detail": detail or None,
        },
    )
