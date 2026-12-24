"""Scanning a Render workspace with an API key the visitor pastes.

The key is a password, so it is handled like one: used for this one scan, held only in the
running job's memory, never saved, logged, audited or sent back. Scanning again means pasting it
again."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, SecretStr

from easymigrate.core import pipeline
from easymigrate.core.errors import SourceConnectionError
from easymigrate.ir.base import StrictModel
from easymigrate.ui.jobs import JobRecord
from easymigrate.web import api_scan, audit, transfer
from easymigrate.web.deps import Ctx, Jobs, Proj, Ws

router = APIRouter()

ATTEMPTS_PER_HOUR = 20


class RenderScanRequest(StrictModel):
    api_key: SecretStr = Field(max_length=200)
    workspace: str = Field(default="", max_length=100)


class _Connected:
    """The already-checked connection, in the shape `pipeline.scan_render` asks for."""

    def __init__(self, source: Any, connection: Any) -> None:
        self._source, self._connection = source, connection

    def connect(self, *, api_key: str, workspace: str | None = None) -> Any:
        return self._connection

    def collect(self, connection: Any, ctx: Any) -> dict[str, Any]:
        return self._source.collect(connection, ctx)


@router.post("/api/render/scan", status_code=202)
def start_render_scan(
    body: RenderScanRequest, request: Request, rec: Ws, current: Proj, store: Jobs, ctx: Ctx
) -> JobRecord:
    key = body.api_key.get_secret_value().strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise HTTPException(status_code=400, detail="That doesn't look like a Render API key.")
    if transfer.has_resources(store):
        raise HTTPException(
            status_code=409,
            detail=(
                "This session already created things in Google Cloud from an AWS scan. Delete "
                "them, or start a new migration, before scanning Render."
            ),
        )
    if not ctx.store.hit(f"render-connect:{rec.id}", 3600, ATTEMPTS_PER_HOUR):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again in an hour.")
    try:  # a wrong key is worth knowing at once, not after a job has started
        connection = ctx.render.connect(api_key=key, workspace=body.workspace.strip() or None)
    except SourceConnectionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    def read() -> Any:
        return pipeline.scan_render(current, api_key="", source=_Connected(ctx.render, connection))

    job = api_scan.begin(request, rec, store, ctx, None, read)
    audit.record(ctx, request, "render.connect", rec=rec)
    audit.record(ctx, request, "scan.start", rec=rec, job=job.id, source="render")
    return job
