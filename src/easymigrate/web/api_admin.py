"""What an administrator can see: the audit trail and every job. Read-only."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter

from easymigrate.web.deps import Admin, Ctx

router = APIRouter()

MAX_ROWS = 500


@router.get("/api/admin/audit")
def audit_trail(
    ctx: Ctx,
    admin: Admin,
    limit: int = 100,
    user_id: str | None = None,
    workspace_id: str | None = None,
) -> dict:
    events = ctx.store.list_audit(min(max(limit, 1), MAX_ROWS), user_id, workspace_id)
    return {"events": [asdict(e) for e in events]}


@router.get("/api/admin/jobs")
def jobs(
    ctx: Ctx,
    admin: Admin,
    limit: int = 100,
    user_id: str | None = None,
    workspace_id: str | None = None,
) -> dict:
    rows = ctx.store.list_jobs(min(max(limit, 1), MAX_ROWS), user_id, workspace_id)
    return {"jobs": [asdict(j) for j in rows]}
