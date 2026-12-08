"""Starting the read-only scan of the visitor's AWS account."""

from __future__ import annotations

import logging
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request

from easymigrate.core import pipeline
from easymigrate.ui.jobs import JobAlreadyRunning, JobRecord
from easymigrate.web import audit
from easymigrate.web.deps import Ctx, Jobs, Proj, Ws

router = APIRouter()
log = logging.getLogger("easymigrate.web")

SCANS_PER_DAY = 10


@router.post("/api/scan", status_code=202)
def start_scan(request: Request, rec: Ws, current: Proj, store: Jobs, ctx: Ctx) -> JobRecord:
    if not rec.role_arn or not rec.region:
        raise HTTPException(status_code=400, detail="Connect AWS first.")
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
    region, role_arn = rec.region, rec.role_arn

    def work(_stream: Callable[[str], None]) -> None:
        pipeline.scan(
            current,
            region=region,
            role_arn=role_arn,
            external_id=rec.external_id,
            session_name=f"easymigrate-{rec.ws8}",
            source=ctx.source,
        )

    def finished(record: JobRecord) -> None:
        ctx.slots.release(rec.id)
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
    audit.record(ctx, request, "scan.start", rec=rec, region=region, job=job.id)
    return job
