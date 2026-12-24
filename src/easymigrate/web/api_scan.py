"""Starting the read-only scan of the visitor's AWS account."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from easymigrate.core import pipeline
from easymigrate.ui.jobs import JobAlreadyRunning, JobRecord, JobStore
from easymigrate.web import audit
from easymigrate.web.context import AppContext
from easymigrate.web.deps import Ctx, Jobs, Proj, Ws
from easymigrate.web.models import WorkspaceRecord

router = APIRouter()
log = logging.getLogger("easymigrate.web")

SCANS_PER_DAY = 10


def begin(
    request: Request,
    rec: WorkspaceRecord,
    store: JobStore,
    ctx: AppContext,
    region: str | None,
    read: Callable[[], Any],
) -> JobRecord:
    """Run `read` (which returns a ScanSummary) as this workspace's scan job, within the limits
    every kind of scan shares."""
    if store.active() is not None:
        raise HTTPException(status_code=409, detail="A scan is already running.")
    if not ctx.slots.acquire(rec.id):
        raise HTTPException(
            status_code=503,
            detail="EasyMigrate is busy with other scans. Try again in a minute.",
        )
    if not ctx.store.hit(f"scan:{rec.id}", 86400, SCANS_PER_DAY):
        ctx.slots.release(rec.id)
        raise HTTPException(
            status_code=429,
            detail=f"You've reached today's limit of {SCANS_PER_DAY} scans. Try again tomorrow.",
        )
    found: dict[str, Any] = {"region": region}

    def work(_stream: Callable[[str], None]) -> None:
        summary = read()
        # Only for the usage record: a summary that is not what we expect must never fail a scan.
        found["region"] = getattr(summary, "region", None) or region
        found["services"] = [str(n) for n in getattr(summary, "files", None) or []]
        found["findings"] = len(getattr(summary, "findings", None) or [])

    def finished(record: JobRecord) -> None:
        ctx.slots.release(rec.id)
        # What kinds of things people have in their accounts: names of services, never contents.
        audit.record(ctx, request, "scan.finish", rec=rec, status=record.status, **found)
        try:
            ctx.manager.commit(rec)
        except Exception as exc:  # noqa: BLE001 - shown to the visitor instead
            log.warning("could not keep scan for workspace %s: %s", rec.ws8, exc)
            store.mark_failed(record.id, str(exc))

    try:
        job = store.start("scan", work, on_finish=finished)
    except JobAlreadyRunning:
        ctx.slots.release(rec.id)
        raise HTTPException(status_code=409, detail="A scan is already running.") from None
    return job


@router.post("/api/scan", status_code=202)
def start_scan(request: Request, rec: Ws, current: Proj, store: Jobs, ctx: Ctx) -> JobRecord:
    if not rec.role_arn or not rec.region:
        raise HTTPException(status_code=400, detail="Connect AWS first.")
    region, role_arn = rec.region, rec.role_arn

    def read() -> Any:
        return pipeline.scan(
            current,
            region=region,
            role_arn=role_arn,
            external_id=rec.external_id,
            session_name=f"easymigrate-{rec.ws8}",
            source=ctx.source,
        )

    job = begin(request, rec, store, ctx, region, read)
    audit.record(ctx, request, "scan.start", rec=rec, region=region, job=job.id, source="aws")
    return job
