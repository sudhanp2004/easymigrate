"""Work the server does by itself while it runs: hourly clean-up of inactive workspaces, and
(on Render's free tier) pinging its own health URL so it does not sleep."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import urllib.request
from collections.abc import AsyncIterator

from fastapi import FastAPI

from easymigrate.web.context import AppContext

log = logging.getLogger("easymigrate.web")

CLEANUP_EVERY_S = 3600
KEEPALIVE_EVERY_S = 600


def _ping(url: str) -> None:
    with urllib.request.urlopen(url, timeout=20) as response:  # noqa: S310 - our own https URL
        response.read()


async def _cleanup_forever(ctx: AppContext) -> None:
    while True:
        try:
            removed = await asyncio.to_thread(ctx.manager.cleanup)
            if removed:
                log.info("deleted %d inactive workspace(s)", removed)
        except Exception:  # noqa: BLE001 - keep the loop alive; retry next hour
            log.exception("workspace cleanup failed")
        await asyncio.sleep(CLEANUP_EVERY_S)


async def _keep_awake_forever(url: str) -> None:
    """Render's free tier sleeps after 15 minutes without inbound traffic; a request to our own
    public address counts as inbound traffic."""
    while True:
        await asyncio.sleep(KEEPALIVE_EVERY_S)
        try:
            await asyncio.to_thread(_ping, url)
        except Exception:  # noqa: BLE001 - best effort; the next ping retries
            log.warning("keep-awake ping failed")


def lifespan(ctx: AppContext):  # noqa: ANN201 - FastAPI's lifespan factory type is awkward
    @contextlib.asynccontextmanager
    async def run(_app: FastAPI) -> AsyncIterator[None]:
        tasks = [asyncio.create_task(_cleanup_forever(ctx))]
        if ctx.settings.self_url:
            url = f"{ctx.settings.self_url.rstrip('/')}/api/health"
            tasks.append(asyncio.create_task(_keep_awake_forever(url)))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()

    return run
